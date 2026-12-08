from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.db.database import Base, SessionLocal, engine, ensure_schema_migrations
from app.db.seed_datasets import seed_initial_data
from app.routers import analysis, auth, datasets, modeling, reports, sessions


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations()
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="具备意图识别、分析计划、Text-to-SQL、安全校验、失败自动纠错、摘要压缩、图表推荐、AI解读、推荐追问、多轮会话归档、执行追踪与报告生成能力的 AI 数据分析平台",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(datasets.router)
app.include_router(modeling.router)
app.include_router(sessions.router)
app.include_router(analysis.router)
app.include_router(reports.router)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "app": settings.APP_NAME}
