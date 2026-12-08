import json
import logging
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.config import DATASETS_DIR
from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import Dataset, User
from app.db.seed_datasets import inspect_sqlite_schema
from app.routers.datasets import _sanitize_identifier, _to_summary, accessible_datasets
from app.schemas.modeling import BuildRequest, CleaningRules, ModelingConfig, TableSelection
from app.schemas.schemas import DatasetDetailOut
from app.services.dwd_builder import ModelingError, SourceTable, run_model, suggest_joins

router = APIRouter(prefix="/api/modeling", tags=["多表建模"])
logger = logging.getLogger(__name__)


def _sources(selection: TableSelection, user: User, db: Session) -> list[SourceTable]:
    ids = {ref.dataset_id for ref in selection.tables}
    datasets = {ds.id: ds for ds in accessible_datasets(db, user).filter(Dataset.id.in_(ids)).all()}
    result = []
    for i, ref in enumerate(selection.tables):
        ds = datasets.get(ref.dataset_id)
        table = next((t for t in json.loads(ds.schema_json) if t["table_name"] == ref.table_name), None) if ds else None
        if table is None:
            raise HTTPException(status_code=404, detail="所选数据表不存在或无访问权限")
        result.append(SourceTable(ds.id, ds.name, Path(ds.db_path), table, i))
    return result


def _run(config: ModelingConfig, user: User, db: Session, table_name: str = "", output: Path | None = None) -> dict:
    sources = _sources(config, user, db)
    cleaning = CleaningRules()
    if config.mode == "dwd":
        cleaning = config.cleaning or CleaningRules(trim=bool(user.auto_clean_dwd))
    try:
        with closing(sqlite3.connect("", uri=True)) as conn, conn:
            return run_model(conn, sources, config, cleaning, table_name, output)
    except ModelingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        logger.warning("Modeling query failed", exc_info=True)
        raise HTTPException(status_code=400, detail="无法处理所选表，请检查源数据是否可用及输出字段是否过多") from exc


@router.get("/tables")
def list_tables(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [
        {**table, "dataset_id": ds.id, "dataset_name": ds.name}
        for ds in accessible_datasets(db, user).order_by(Dataset.id).all()
        for table in json.loads(ds.schema_json)
    ]


@router.post("/suggest")
def recommend(selection: TableSelection, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    sources = _sources(selection, user, db)
    try:
        with closing(sqlite3.connect("", uri=True)) as conn:
            return {"joins": suggest_joins(conn, sources, selection.primary)}
    except sqlite3.Error as exc:
        logger.warning("Could not read modeling source", exc_info=True)
        raise HTTPException(status_code=400, detail="无法读取所选数据表") from exc


@router.post("/inspect")
def inspect(config: ModelingConfig, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _run(config, user, db)["lineage"]


@router.post("/preview")
def preview(config: ModelingConfig, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    result = _run(config, user, db)
    return {"lineage": result["lineage"], "output_columns": result["output_columns"], **result["preview"]}


@router.post("/build", response_model=DatasetDetailOut, status_code=201)
def build(req: BuildRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请输入数据集名称")
    if req.mode == "dwd" and not user.auto_clean_dwd and not req.confirmed:
        raise HTTPException(status_code=400, detail="请确认数据清洗和关联处理规则")
    model_id = f"{req.mode}_{uuid.uuid4().hex}"
    path = DATASETS_DIR / f"{model_id}.db"
    table_name = "dwd_" + _sanitize_identifier(name.removeprefix("dwd_"), "model")
    try:
        result = _run(req, user, db, table_name, path)
        schema, row_count = inspect_sqlite_schema(path, result["descriptions"], result["column_descriptions"])
        lineage = result["lineage"]
        sample_questions = [
            f"查看 {lineage['table_name']} 的数据概况",
        ]
        if req.mode == "union":
            edge = lineage["joins"][0]
            sample_questions.insert(0, f"分析 {edge['left_table']} 与 {edge['right_table']} 的关联匹配情况")
        ds = Dataset(
            name=name, slug=model_id, description=lineage["grain"],
            category="DWD 宽表" if req.mode == "dwd" else "多表联合",
            db_path=str(path), row_count=row_count, table_count=len(schema), owner_id=user.id,
            schema_json=json.dumps(schema, ensure_ascii=False),
            lineage_json=json.dumps(lineage, ensure_ascii=False),
            sample_questions_json=json.dumps(sample_questions, ensure_ascii=False),
        )
        db.add(ds)
        db.flush()
        response = DatasetDetailOut(**_to_summary(ds).model_dump(), schema_info=schema, lineage=lineage)
        db.commit()
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return response
