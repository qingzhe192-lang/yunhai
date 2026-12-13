"""Evaluate the analysis API in an isolated database with the built-in engine."""

import argparse
import json
from math import isclose
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient


def _match_value(actual, expected, tolerance=0.005):
    if isinstance(expected, (int, float)):
        return type(actual) in (int, float) and isclose(actual, expected, abs_tol=tolerance, rel_tol=1e-9)
    return actual == expected


def _match_rows(step, case):
    # Accept localized aliases and equivalent SQL, while comparing the requested column order.
    columns = step["columns"]
    if len(columns) != len(case["gold_columns"]) or len(step["rows"]) != len(case["gold_rows"]):
        return False
    if len(set(columns)) != len(columns) or any(set(row) != set(columns) for row in step["rows"]):
        return False
    unmatched = [[row[column] for column in columns] for row in step["rows"]]
    tolerances = [0.00005 if "discount" in name else 0.005 for name in case["gold_columns"]]
    for expected in case["gold_rows"]:
        candidates = enumerate(unmatched[:1] if case.get("ordered") else unmatched)
        for index, row in candidates:
            if all(_match_value(value, target, tol) for value, target, tol in zip(row, expected, tolerances, strict=True)):
                unmatched.pop(index)
                break
        else:
            return False
    return True


def _score(payload, case, elapsed):
    expected_status = case.get("status", "completed")
    steps = payload["steps"]
    status_pass = payload["status"] == expected_status
    result = {"id": case["id"], "status": payload["status"], "status_pass": status_pass,
              "latency_ms": round(elapsed * 1000, 1)}
    checks = [status_pass]
    if case.get("intent") is not None:
        actual_intent = payload.get("intent", {}).get("intent_type")
        result.update(expected_intent=case["intent"], actual_intent=actual_intent,
                      intent_pass=actual_intent == case["intent"])
        checks.append(result["intent_pass"])
    if expected_status != "completed":
        result["passed"] = all(checks) and not steps
        return result

    successful = [step for step in steps if step["execution_success"]]
    matching = [step for step in successful if _match_rows(step, case)]
    result["sql_pass"] = bool(steps) and len(successful) == len(steps)
    result["result_pass"] = bool(matching)
    checks.extend((result["sql_pass"], result["result_pass"]))
    if case.get("charts"):
        result["chart_pass"] = any(
            step["chart"]["recommended_type"] in case["charts"]
            and (not case.get("dual_axis") or step["chart"].get("dual_axis"))
            for step in matching
        )
        checks.append(result["chart_pass"])
    if case.get("repair"):
        result["repair_pass"] = any(step["auto_repaired"] for step in matching)
        checks.append(result["repair_pass"])
    result["passed"] = all(checks)
    return result


def evaluate(directory: Path, split: str) -> dict:
    from app.core import config

    directory = directory.resolve()
    dataset_path = directory / ("retail_training.sqlite3" if split == "training" else "retail_holdout.sqlite3")
    if not dataset_path.is_file():
        raise FileNotFoundError(dataset_path)
    cases = [json.loads(line) for line in (directory / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()]
    if not cases:
        raise ValueError("评测集为空")

    with TemporaryDirectory(prefix="datamind-benchmark-") as directory:
        root = Path(directory)
        config.DATASETS_DIR = root
        config.settings.PLATFORM_DB_URL = f"sqlite:///{(root / 'platform.db').as_posix()}"
        config.settings.LLM_API_KEY = ""
        from app.db.database import SessionLocal, engine
        from app.db.models import Dataset
        from app.db.seed_datasets import inspect_sqlite_schema
        from app.main import app

        results = []
        try:
            with TestClient(app) as client:
                schema, count = inspect_sqlite_schema(dataset_path)
                with SessionLocal() as db:
                    dataset = Dataset(name="合成订单评测", slug="retail_benchmark", is_builtin=True,
                                      db_path=str(dataset_path), schema_json=json.dumps(schema, ensure_ascii=False),
                                      row_count=count, table_count=len(schema))
                    db.add(dataset)
                    db.flush()
                    dataset_id = dataset.id
                    db.commit()
                login = client.post("/api/auth/login", json={"username": "demo", "password": "demo123456"})
                login.raise_for_status()
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                for case in cases:
                    body = {"query": case["prompt"], "dataset_id": dataset_id,
                            "simulate_sql_error": case.get("repair", False)}
                    if prior := case.get("prior_query"):
                        initial = client.post("/api/analysis/run", headers=headers, json={**body, "query": prior})
                        initial.raise_for_status()
                        body["session_id"] = initial.json()["session_id"]
                    started = perf_counter()
                    response = client.post("/api/analysis/run", headers=headers, json=body)
                    response.raise_for_status()
                    results.append(_score(response.json(), case, perf_counter() - started))
        finally:
            engine.dispose()
    metrics = {}
    for name in ("passed", "status_pass", "intent_pass", "sql_pass", "result_pass", "chart_pass", "repair_pass"):
        eligible = [case[name] for case in results if name in case]
        if eligible:
            metrics[name] = {"passed": sum(eligible), "total": len(eligible)}
    return {"split": split, "engine": "builtin", "metrics": metrics,
            "median_latency_ms": round(median(case["latency_ms"] for case in results), 1), "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--split", choices=("training", "validation", "test"), default="test")
    parser.add_argument("--report", type=Path, help="Write the report as UTF-8 JSON.")
    args = parser.parse_args()
    report = evaluate(args.directory, args.split)
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    metric = report["metrics"]["passed"]
    return 0 if metric["passed"] == metric["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
