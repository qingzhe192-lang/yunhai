from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ---------- Auth & User ----------
class UserRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    email: str = Field(..., min_length=5, max_length=128)
    password: str = Field(..., min_length=6, max_length=64)
    full_name: str = Field("", max_length=100)
    department: str = Field("数据分析部", max_length=100)


class UserLoginRequest(BaseModel):
    username: str
    password: str


class UserProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(None, max_length=100)
    email: Optional[str] = Field(None, min_length=5, max_length=128)
    department: Optional[str] = Field(None, max_length=100)
    bio: Optional[str] = Field(None, max_length=500)
    llm_api_key: Optional[str] = Field(None, max_length=256)
    clear_llm_api_key: bool = False
    llm_base_url: Optional[str] = Field(None, max_length=256)
    llm_model: Optional[str] = Field(None, max_length=100)
    auto_clean_dwd: Optional[bool] = None


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=6, max_length=64)


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    full_name: str
    department: str
    bio: str
    has_llm_key: bool
    llm_base_url: str
    llm_model: str
    auto_clean_dwd: bool = False
    created_at: datetime


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- Dataset ----------
class DatasetSummaryOut(BaseModel):
    id: int
    name: str
    slug: str
    description: str
    category: str
    row_count: int
    table_count: int
    is_builtin: bool
    sample_questions: List[str]
    created_at: datetime


class DatasetDetailOut(DatasetSummaryOut):
    schema_info: List[Dict[str, Any]]
    lineage: Dict[str, Any] | None = None


# ---------- Session & Analysis ----------
class SessionCreateRequest(BaseModel):
    dataset_id: int
    title: Optional[str] = None


class SessionUpdateRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    is_archived: Optional[bool] = None


class SessionSummaryOut(BaseModel):
    id: int
    dataset_id: int
    dataset_name: str
    title: str
    summary: str
    is_archived: bool
    turn_count: int
    created_at: datetime
    updated_at: datetime


class AnalysisRunRequest(BaseModel):
    dataset_id: int
    session_id: Optional[int] = None
    query: str = Field(..., min_length=2, max_length=2000)
    simulate_sql_error: bool = Field(
        False,
        description="可选：测试/演示SQL执行失败自动纠错链路",
    )


class AnalysisTurnOut(BaseModel):
    id: int
    session_id: int
    turn_index: int
    user_query: str
    intent: Dict[str, Any]
    plan: List[Dict[str, Any]]
    steps: List[Dict[str, Any]]
    overall_insight: Dict[str, Any]
    followups: List[str]
    trace: List[Dict[str, Any]]
    status: str
    duration_ms: int
    created_at: datetime


class SessionDetailOut(SessionSummaryOut):
    turns: List[AnalysisTurnOut]


# ---------- Reports ----------
class ReportGenerateRequest(BaseModel):
    session_id: int
    title: Optional[str] = None


class ReportSummaryOut(BaseModel):
    id: int
    session_id: Optional[int]
    dataset_id: int
    dataset_name: str
    title: str
    summary: str
    turn_count: int
    chart_count: int
    created_at: datetime


class ReportDetailOut(ReportSummaryOut):
    content_markdown: str
    charts: List[Dict[str, Any]]
    metadata: Dict[str, Any]
