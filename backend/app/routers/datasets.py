import csv
import io
import json
import re
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import List
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import DATASETS_DIR
from app.core.security import get_current_user
from app.db.database import get_db
from app.db.models import AnalysisReport, AnalysisSession, Dataset, User
from app.db.seed_datasets import inspect_sqlite_schema
from app.schemas.schemas import DatasetDetailOut, DatasetSummaryOut
from app.services.dwd_builder import identifier

router = APIRouter(prefix="/api/datasets", tags=["数据集管理"])
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
ALLOWED_UPLOAD_EXTENSIONS = (".csv", ".xlsx", ".xls")


def _to_summary(ds: Dataset) -> DatasetSummaryOut:
    return DatasetSummaryOut(
        id=ds.id,
        name=ds.name,
        slug=ds.slug,
        description=ds.description or "",
        category=ds.category or "业务分析",
        row_count=ds.row_count or 0,
        table_count=ds.table_count or 0,
        is_builtin=bool(ds.is_builtin),
        sample_questions=json.loads(ds.sample_questions_json or "[]"),
        created_at=ds.created_at,
    )


def accessible_datasets(db: Session, user: User):
    return db.query(Dataset).filter(or_(Dataset.is_builtin.is_(True), Dataset.owner_id == user.id))


def _get_accessible_dataset(dataset_id: int, user: User, db: Session) -> Dataset:
    ds = accessible_datasets(db, user).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="数据集不存在或无访问权限")
    return ds


@router.get("", response_model=List[DatasetSummaryOut])
def list_datasets(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = (
        accessible_datasets(db, current_user)
        .order_by(Dataset.is_builtin.desc(), Dataset.id.asc())
        .all()
    )
    return [_to_summary(ds) for ds in items]


@router.get("/{dataset_id}", response_model=DatasetDetailOut)
def get_dataset_detail(
    dataset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = _get_accessible_dataset(dataset_id, current_user, db)
    summary = _to_summary(ds)
    return DatasetDetailOut(
        **summary.model_dump(),
        schema_info=json.loads(ds.schema_json or "[]"),
        lineage=json.loads(ds.lineage_json or "{}") or None,
    )


@router.get("/{dataset_id}/preview")
def preview_dataset_table(
    dataset_id: int,
    table_name: str = Query(..., description="要预览的数据表名称"),
    limit: int = Query(15, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = _get_accessible_dataset(dataset_id, current_user, db)
    schema_info = json.loads(ds.schema_json or "[]")
    allowed_tables = {t["table_name"] for t in schema_info}
    if table_name not in allowed_tables:
        raise HTTPException(status_code=400, detail=f"表 {table_name} 不在当前数据集中")

    db_uri = Path(ds.db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(f'SELECT * FROM {identifier(table_name)} LIMIT ?', (limit,))
        columns = [col[0] for col in cursor.description]
        rows = cursor.fetchall()
        data = [dict(r) for r in rows]
    finally:
        conn.close()

    return {
        "dataset_id": ds.id,
        "table_name": table_name,
        "columns": columns,
        "rows": data,
        "preview_count": len(data),
    }


@router.get("/{dataset_id}/export")
def export_dwd(
    dataset_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    ds = _get_accessible_dataset(dataset_id, current_user, db)
    lineage = json.loads(ds.lineage_json or "{}")
    if lineage.get("mode") != "dwd":
        raise HTTPException(status_code=400, detail="此导出入口适用于 DWD 宽表")
    path = Path(ds.db_path).resolve()
    if not path.is_file():
        raise HTTPException(status_code=404, detail="数据集文件不存在")
    table = lineage["table_name"]

    def stream_csv():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)) as conn:
            cursor = conn.execute(f"SELECT * FROM {identifier(table)}")
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow([col[0] for col in cursor.description])
            yield "\ufeff" + buffer.getvalue()
            while rows := cursor.fetchmany(1000):
                buffer.seek(0)
                buffer.truncate(0)
                writer.writerows(rows)
                yield buffer.getvalue()

    filename = quote(ds.name + ".csv", safe="")
    return StreamingResponse(stream_csv(), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


def _sanitize_identifier(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_\u4e00-\u9fa5]+", "_", raw.strip()).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"{fallback}_{cleaned}" if cleaned else fallback
    return cleaned[:48]


def _sanitize_df_columns(df: pd.DataFrame) -> pd.DataFrame:
    new_cols = []
    used = set()
    for idx, col in enumerate(df.columns):
        base = _sanitize_identifier(str(col), f"col_{idx + 1}")
        candidate = base
        suffix = 2
        while candidate.lower() in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate.lower())
        new_cols.append(candidate)
    df.columns = new_cols
    return df


@router.post("/upload", response_model=DatasetDetailOut)
async def upload_dataset_file(
    file: UploadFile = File(...),
    name: str = Form(...),
    description: str = Form("用户上传的自定义数据集"),
    category: str = Form("自定义数据"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="目前仅支持上传 .csv、.xlsx 或 .xls 格式文件",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="上传文件过大，单次上传上限为 50 MB")

    tables_to_import: List[tuple[str, pd.DataFrame, str]] = []

    if ext == ".csv":
        df = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
            try:
                df = pd.read_csv(io.BytesIO(raw_bytes), encoding=enc)
                break
            except Exception:
                continue
        if df is None or df.empty:
            raise HTTPException(status_code=400, detail="无法解析 CSV 文件或文件没有数据行")
        tname = _sanitize_identifier(Path(filename).stem, "uploaded_data")
        tables_to_import.append((tname, _sanitize_df_columns(df), f"由 {filename} 导入的数据表"))
    else:
        excel_engine = "openpyxl" if ext == ".xlsx" else "xlrd"
        try:
            sheets_dict = pd.read_excel(io.BytesIO(raw_bytes), sheet_name=None, engine=excel_engine)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"无法解析 Excel 文件: {exc}")

        non_empty_sheets = [
            (str(sheet_name), sheet_df)
            for sheet_name, sheet_df in sheets_dict.items()
            if sheet_df is not None and not sheet_df.empty
        ]
        if not non_empty_sheets:
            raise HTTPException(status_code=400, detail="Excel 文件中没有包含有效数据的工作表")

        used_table_names = set()
        for idx, (sheet_name, sheet_df) in enumerate(non_empty_sheets):
            if len(non_empty_sheets) == 1 and sheet_name.strip().lower() in ("sheet1", "sheet"):
                base_name = _sanitize_identifier(Path(filename).stem, "uploaded_sheet")
            else:
                base_name = _sanitize_identifier(sheet_name, f"sheet_{idx + 1}")
            candidate = base_name
            suffix = 2
            while candidate.lower() in used_table_names:
                candidate = f"{base_name}_{suffix}"
                suffix += 1
            used_table_names.add(candidate.lower())
            tables_to_import.append(
                (
                    candidate,
                    _sanitize_df_columns(sheet_df),
                    f"由 {filename}（工作表：{sheet_name}）导入的数据表",
                )
            )

    slug = f"custom_{current_user.id}_{uuid.uuid4().hex[:8]}"
    db_path = DATASETS_DIR / f"{slug}.db"

    conn = sqlite3.connect(str(db_path))
    table_descriptions = {}
    index_col_pattern = re.compile(
        r"(_id$|^id$|date|month|year|category|status|state|region|channel|type|city|seller|customer|product|sku)",
        re.IGNORECASE,
    )
    try:
        for tname, df_clean, tdesc in tables_to_import:
            df_clean.to_sql(tname, conn, index=False, if_exists="replace")
            table_descriptions[tname] = tdesc
            # 大表（>= 5000 行）自动为高频关联/分组列创建索引，显著加速自连接与聚合
            if len(df_clean) >= 5000:
                indexed = 0
                for col in df_clean.columns:
                    if index_col_pattern.search(col):
                        idx_name = _sanitize_identifier(f"idx_{tname}_{col}", f"idx_{indexed}")
                        conn.execute(f'CREATE INDEX IF NOT EXISTS "{idx_name}" ON "{tname}" ("{col}")')
                        indexed += 1
                        if indexed >= 6:
                            break
        conn.commit()
    finally:
        conn.close()

    schema_list, total_rows = inspect_sqlite_schema(
        db_path,
        table_descriptions=table_descriptions,
    )

    first_table = tables_to_import[0][0]
    sample_questions = [
        f"统计 {first_table} 表的整体数据概况和核心指标汇总",
        f"分析 {first_table} 表中各分类维度的分布与排行情况",
        f"查看 {first_table} 表中前20条明细数据并识别关键特征",
    ]

    ds = Dataset(
        name=name.strip(),
        slug=slug,
        description=description.strip(),
        category=category.strip() or "自定义数据",
        db_path=str(db_path),
        schema_json=json.dumps(schema_list, ensure_ascii=False),
        sample_questions_json=json.dumps(sample_questions, ensure_ascii=False),
        row_count=total_rows,
        table_count=len(schema_list),
        is_builtin=False,
        owner_id=current_user.id,
    )
    db.add(ds)
    db.commit()
    db.refresh(ds)

    summary = _to_summary(ds)
    return DatasetDetailOut(**summary.model_dump(), schema_info=schema_list)


@router.delete("/{dataset_id}")
def delete_custom_dataset(
    dataset_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ds = db.query(Dataset).filter(Dataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="数据集不存在")
    if ds.is_builtin or ds.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="内置数据集或他人数据集不可删除")

    linked_sessions = db.query(AnalysisSession).filter(AnalysisSession.dataset_id == ds.id).count()
    linked_reports = db.query(AnalysisReport).filter(AnalysisReport.dataset_id == ds.id).count()
    if linked_sessions > 0 or linked_reports > 0:
        raise HTTPException(
            status_code=400,
            detail=f"该数据集仍被 {linked_sessions} 个历史会话和 {linked_reports} 份分析报告引用，请先删除关联会话与报告后再删除数据集",
        )

    db_file = Path(ds.db_path)
    if db_file.exists():
        try:
            db_file.unlink()
        except OSError:
            pass
    db.delete(ds)
    db.commit()
    return {"message": "数据集已删除"}
