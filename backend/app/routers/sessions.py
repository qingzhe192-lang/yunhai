import json
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import AnalysisSession, AnalysisTurn, Dataset, User
from app.routers.datasets import _get_accessible_dataset
from app.schemas.schemas import (
    AnalysisTurnOut,
    SessionCreateRequest,
    SessionDetailOut,
    SessionSummaryOut,
    SessionUpdateRequest,
)

router = APIRouter(prefix="/api/sessions", tags=["多轮会话归档"])


def turn_to_out(turn: AnalysisTurn) -> AnalysisTurnOut:
    return AnalysisTurnOut(
        id=turn.id,
        session_id=turn.session_id,
        turn_index=turn.turn_index,
        user_query=turn.user_query,
        intent=json.loads(turn.intent_json or "{}"),
        plan=json.loads(turn.plan_json or "[]"),
        steps=json.loads(turn.steps_json or "[]"),
        overall_insight=json.loads(turn.overall_insight_json or "{}"),
        followups=json.loads(turn.followups_json or "[]"),
        trace=json.loads(turn.trace_json or "[]"),
        status=turn.status,
        duration_ms=turn.duration_ms or 0,
        created_at=turn.created_at,
    )


def session_to_summary(s: AnalysisSession) -> SessionSummaryOut:
    return SessionSummaryOut(
        id=s.id,
        dataset_id=s.dataset_id,
        dataset_name=s.dataset.name if s.dataset else "未知数据集",
        title=s.title,
        summary=s.summary or "",
        is_archived=bool(s.is_archived),
        turn_count=len(s.turns),
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


@router.get("", response_model=List[SessionSummaryOut])
def list_sessions(
    archived: bool = Query(False, description="是否查看已归档会话；不传则返回未归档会话"),
    include_all: bool = Query(False, description="是否返回全部会话（含归档与活跃）"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(AnalysisSession).filter(AnalysisSession.user_id == current_user.id)
    if not include_all:
        q = q.filter(AnalysisSession.is_archived == archived)
    items = q.order_by(AnalysisSession.updated_at.desc(), AnalysisSession.id.desc()).all()
    return [session_to_summary(s) for s in items]


@router.post("", response_model=SessionSummaryOut)
def create_session(
    req: SessionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = _get_accessible_dataset(req.dataset_id, current_user, db)
    sess = AnalysisSession(
        user_id=current_user.id,
        dataset_id=ds.id,
        title=(req.title or f"{ds.name} · 专题分析").strip(),
        summary="",
        is_archived=False,
    )
    db.add(sess)
    db.commit()
    db.refresh(sess)
    return session_to_summary(sess)


@router.get("/{session_id}", response_model=SessionDetailOut)
def get_session_detail(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(AnalysisSession)
        .filter(AnalysisSession.id == session_id, AnalysisSession.user_id == current_user.id)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="分析会话不存在")
    summary = session_to_summary(sess)
    return SessionDetailOut(
        **summary.model_dump(),
        turns=[turn_to_out(t) for t in sess.turns],
    )


@router.patch("/{session_id}", response_model=SessionSummaryOut)
def update_session(
    session_id: int,
    req: SessionUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(AnalysisSession)
        .filter(AnalysisSession.id == session_id, AnalysisSession.user_id == current_user.id)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="分析会话不存在")

    if req.title is not None:
        sess.title = req.title.strip()
    if req.is_archived is not None:
        sess.is_archived = req.is_archived

    db.add(sess)
    db.commit()
    db.refresh(sess)
    return session_to_summary(sess)


@router.delete("/{session_id}")
def delete_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(AnalysisSession)
        .filter(AnalysisSession.id == session_id, AnalysisSession.user_id == current_user.id)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="分析会话不存在")

    db.delete(sess)
    db.commit()
    return {"message": "会话已删除"}
