import json
from typing import List
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import AnalysisReport, AnalysisSession, User
from app.routers.analysis import _build_llm_client_for_user
from app.schemas.schemas import ReportDetailOut, ReportGenerateRequest, ReportSummaryOut
from app.services.report_service import generate_session_report

router = APIRouter(prefix="/api/reports", tags=["分析报告与历史记录"])


def _to_summary(r: AnalysisReport) -> ReportSummaryOut:
    meta = json.loads(r.metadata_json or "{}")
    charts = json.loads(r.charts_json or "[]")
    return ReportSummaryOut(
        id=r.id,
        session_id=r.session_id,
        dataset_id=r.dataset_id,
        dataset_name=r.dataset.name if r.dataset else "未知数据集",
        title=r.title,
        summary=r.summary or "",
        turn_count=meta.get("turn_count", 0),
        chart_count=len(charts),
        created_at=r.created_at,
    )


@router.get("", response_model=List[ReportSummaryOut])
def list_reports(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    items = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.user_id == current_user.id)
        .order_by(AnalysisReport.created_at.desc(), AnalysisReport.id.desc())
        .all()
    )
    return [_to_summary(r) for r in items]


@router.post("/generate", response_model=ReportDetailOut)
async def create_report(
    req: ReportGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(AnalysisSession)
        .filter(AnalysisSession.id == req.session_id, AnalysisSession.user_id == current_user.id)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="分析会话不存在")
    if not sess.turns:
        raise HTTPException(status_code=400, detail="当前会话暂无分析轮次，无法生成报告")

    llm_client = _build_llm_client_for_user(current_user)
    generated = await generate_session_report(
        session_obj=sess,
        dataset=sess.dataset,
        llm_client=llm_client,
        custom_title=req.title,
    )

    report = AnalysisReport(
        user_id=current_user.id,
        session_id=sess.id,
        dataset_id=sess.dataset_id,
        title=generated["title"],
        summary=generated["summary"],
        content_markdown=generated["content_markdown"],
        charts_json=json.dumps(generated["charts"], ensure_ascii=False),
        metadata_json=json.dumps(generated["metadata"], ensure_ascii=False),
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    summary = _to_summary(report)
    return ReportDetailOut(
        **summary.model_dump(),
        content_markdown=report.content_markdown,
        charts=generated["charts"],
        metadata=generated["metadata"],
    )


@router.get("/{report_id}", response_model=ReportDetailOut)
def get_report_detail(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.id == report_id, AnalysisReport.user_id == current_user.id)
        .first()
    )
    if not report:
        raise HTTPException(status_code=404, detail="分析报告不存在")

    summary = _to_summary(report)
    return ReportDetailOut(
        **summary.model_dump(),
        content_markdown=report.content_markdown,
        charts=json.loads(report.charts_json or "[]"),
        metadata=json.loads(report.metadata_json or "{}"),
    )


@router.get("/{report_id}/export")
def export_report_markdown(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.id == report_id, AnalysisReport.user_id == current_user.id)
        .first()
    )
    if not report:
        raise HTTPException(status_code=404, detail="分析报告不存在")

    filename = quote(f"{report.title}.md")
    return Response(
        content=report.content_markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.delete("/{report_id}")
def delete_report(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.id == report_id, AnalysisReport.user_id == current_user.id)
        .first()
    )
    if not report:
        raise HTTPException(status_code=404, detail="分析报告不存在")

    db.delete(report)
    db.commit()
    return {"message": "报告已删除"}
