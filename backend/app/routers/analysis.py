import asyncio
import json
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.database import SessionLocal, get_db
from app.db.models import AnalysisSession, AnalysisTurn, Dataset, User, utc_now
from app.routers.datasets import _get_accessible_dataset
from app.routers.sessions import turn_to_out
from app.schemas.schemas import AnalysisRunRequest, AnalysisTurnOut
from app.services.agent_pipeline import run_agent_analysis
from app.services.llm_client import LLMClient

router = APIRouter(prefix="/api/analysis", tags=["AI 智能分析引擎"])


def _build_llm_client_for_user(user: User) -> LLMClient:
    return LLMClient(
        api_key=user.llm_api_key or None,
        base_url=user.llm_base_url or None,
        model=user.llm_model or None,
    )


def _prepare_session_and_history(
    req: AnalysisRunRequest,
    user: User,
    db: Session,
) -> tuple[Dataset, AnalysisSession, List[Dict[str, Any]]]:
    dataset = _get_accessible_dataset(req.dataset_id, user, db)
    session_obj = None

    if req.session_id:
        session_obj = (
            db.query(AnalysisSession)
            .filter(AnalysisSession.id == req.session_id, AnalysisSession.user_id == user.id)
            .first()
        )
        if not session_obj:
            raise HTTPException(status_code=404, detail="指定的分析会话不存在")
    else:
        short_title = req.query.strip()[:36] + ("..." if len(req.query.strip()) > 36 else "")
        session_obj = AnalysisSession(
            user_id=user.id,
            dataset_id=dataset.id,
            title=short_title,
            summary="",
            is_archived=False,
        )
        db.add(session_obj)
        db.commit()
        db.refresh(session_obj)

    history = []
    for t in session_obj.turns:
        insight = json.loads(t.overall_insight_json or "{}")
        steps_list = json.loads(t.steps_json or "[]")
        sql_briefs = [
            f"步骤{s.get('step_id')}({s.get('title')}): {(s.get('final_sql') or '').replace(chr(10), ' ')[:240]}"
            for s in steps_list[:2]
            if s.get("execution_success")
        ]
        history.append(
            {
                "turn_index": t.turn_index,
                "user_query": t.user_query,
                "status": t.status,
                "headline": insight.get("headline", ""),
                "key_findings": insight.get("key_findings", [])[:4],
                "sql_briefs": sql_briefs,
            }
        )
    return dataset, session_obj, history


def _persist_turn(
    db: Session,
    session_obj: AnalysisSession,
    query: str,
    result: Dict[str, Any],
) -> AnalysisTurn:
    next_index = len(session_obj.turns) + 1
    turn = AnalysisTurn(
        session_id=session_obj.id,
        turn_index=next_index,
        user_query=query,
        intent_json=json.dumps(result["intent"], ensure_ascii=False),
        plan_json=json.dumps(result["plan"], ensure_ascii=False),
        steps_json=json.dumps(result["steps"], ensure_ascii=False),
        overall_insight_json=json.dumps(result["overall_insight"], ensure_ascii=False),
        followups_json=json.dumps(result["followups"], ensure_ascii=False),
        trace_json=json.dumps(result["trace"], ensure_ascii=False),
        status=result["status"],
        duration_ms=result["duration_ms"],
    )
    db.add(turn)

    headline = result["overall_insight"].get("headline", "")
    session_obj.summary = headline[:300]
    session_obj.updated_at = utc_now()
    db.add(session_obj)
    db.commit()
    db.refresh(turn)
    return turn


@router.post("/run", response_model=AnalysisTurnOut)
async def run_analysis_sync(
    req: AnalysisRunRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    dataset, session_obj, history = _prepare_session_and_history(req, current_user, db)
    llm_client = _build_llm_client_for_user(current_user)

    result = await run_agent_analysis(
        dataset=dataset,
        query=req.query,
        llm_client=llm_client,
        history_turns=history,
        simulate_sql_error=req.simulate_sql_error,
    )
    turn = _persist_turn(db, session_obj, req.query, result)
    return turn_to_out(turn)


@router.post("/stream")
async def run_analysis_stream(
    req: AnalysisRunRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    dataset, session_obj, history = _prepare_session_and_history(req, current_user, db)
    session_id = session_obj.id
    session_title = session_obj.title
    dataset_id = dataset.id
    llm_client = _build_llm_client_for_user(current_user)
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event_type: str, payload: Dict[str, Any]):
        await queue.put({"event": event_type, "data": payload})

    async def worker():
        worker_db = SessionLocal()
        try:
            await emit("session", {"session_id": session_id, "title": session_title})
            worker_dataset = worker_db.query(Dataset).filter(Dataset.id == dataset_id).first()
            worker_session = worker_db.query(AnalysisSession).filter(AnalysisSession.id == session_id).first()
            if not worker_dataset or not worker_session:
                raise RuntimeError("分析会话或数据集状态已失效")

            result = await run_agent_analysis(
                dataset=worker_dataset,
                query=req.query,
                llm_client=llm_client,
                history_turns=history,
                simulate_sql_error=req.simulate_sql_error,
                emit=emit,
            )
            turn = _persist_turn(worker_db, worker_session, req.query, result)
            turn_out = turn_to_out(turn).model_dump(mode="json")
            await emit("done", {"turn": turn_out})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            worker_db.rollback()
            await emit("error", {"message": f"Agent 分析执行失败: {exc}"})
        finally:
            worker_db.close()
            await queue.put(None)

    async def event_generator():
        task = asyncio.create_task(worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev = item["event"]
                data_str = json.dumps(item["data"], ensure_ascii=False, default=str)
                yield f"event: {ev}\ndata: {data_str}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
