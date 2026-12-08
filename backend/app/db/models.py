from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.orm import relationship

from app.db.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, index=True, nullable=False)
    email = Column(String(128), unique=True, index=True, nullable=False)
    password_hash = Column(String(256), nullable=False)
    full_name = Column(String(100), default="")
    department = Column(String(100), default="数据分析部")
    bio = Column(Text, default="")
    llm_api_key = Column(String(256), default="")
    llm_base_url = Column(String(256), default="")
    llm_model = Column(String(100), default="")
    auto_clean_dwd = Column(Boolean, nullable=False, server_default=text("0"))
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    sessions = relationship("AnalysisSession", back_populates="user", cascade="all, delete-orphan")
    reports = relationship("AnalysisReport", back_populates="user", cascade="all, delete-orphan")


class Dataset(Base):
    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    slug = Column(String(120), unique=True, index=True, nullable=False)
    description = Column(Text, default="")
    category = Column(String(64), default="业务分析")
    db_path = Column(String(512), nullable=False)
    schema_json = Column(Text, nullable=False, default="[]")
    lineage_json = Column(Text, nullable=False, server_default=text("'{}'"))
    sample_questions_json = Column(Text, nullable=False, default="[]")
    row_count = Column(Integer, default=0)
    table_count = Column(Integer, default=0)
    is_builtin = Column(Boolean, default=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=utc_now)


class AnalysisSession(Base):
    __tablename__ = "analysis_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="新分析会话")
    summary = Column(Text, default="")
    is_archived = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    user = relationship("User", back_populates="sessions")
    dataset = relationship("Dataset")
    turns = relationship(
        "AnalysisTurn",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="AnalysisTurn.turn_index",
    )


class AnalysisTurn(Base):
    __tablename__ = "analysis_turns"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("analysis_sessions.id"), nullable=False, index=True)
    turn_index = Column(Integer, nullable=False, default=1)
    user_query = Column(Text, nullable=False)
    intent_json = Column(Text, default="{}")
    plan_json = Column(Text, default="[]")
    steps_json = Column(Text, default="[]")
    overall_insight_json = Column(Text, default="{}")
    followups_json = Column(Text, default="[]")
    trace_json = Column(Text, default="[]")
    status = Column(String(32), default="completed")
    duration_ms = Column(Integer, default=0)
    created_at = Column(DateTime, default=utc_now)

    session = relationship("AnalysisSession", back_populates="turns")


class AnalysisReport(Base):
    __tablename__ = "analysis_reports"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("analysis_sessions.id"), nullable=True, index=True)
    dataset_id = Column(Integer, ForeignKey("datasets.id"), nullable=False)
    title = Column(String(240), nullable=False)
    summary = Column(Text, default="")
    content_markdown = Column(Text, nullable=False)
    charts_json = Column(Text, default="[]")
    metadata_json = Column(Text, default="{}")
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User", back_populates="reports")
    dataset = relationship("Dataset")
