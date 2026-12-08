from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import create_access_token, get_current_user, hash_password, verify_password
from app.db.database import get_db
from app.db.models import User
from app.schemas.schemas import (
    AuthTokenResponse,
    ChangePasswordRequest,
    UserLoginRequest,
    UserOut,
    UserProfileUpdateRequest,
    UserRegisterRequest,
)

router = APIRouter(prefix="/api/auth", tags=["认证与用户中心"])


def _to_user_out(user: User) -> UserOut:
    has_key = bool((user.llm_api_key or "").strip() or (settings.LLM_API_KEY or "").strip())
    return UserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name or user.username,
        department=user.department or "数据分析部",
        bio=user.bio or "",
        has_llm_key=has_key,
        llm_base_url=user.llm_base_url or settings.LLM_BASE_URL,
        llm_model=user.llm_model or settings.LLM_MODEL,
        auto_clean_dwd=bool(user.auto_clean_dwd),
        created_at=user.created_at,
    )


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def register(req: UserRegisterRequest, db: Session = Depends(get_db)):
    username = req.username.strip()
    email = req.email.strip().lower()

    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=400, detail="用户名已被注册")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="邮箱已被注册")

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(req.password),
        full_name=req.full_name.strip() or username,
        department=req.department.strip() or "数据分析部",
        bio="",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.username)
    return AuthTokenResponse(access_token=token, user=_to_user_out(user))


@router.post("/login", response_model=AuthTokenResponse)
def login(req: UserLoginRequest, db: Session = Depends(get_db)):
    identifier = req.username.strip()
    user = (
        db.query(User)
        .filter((User.username == identifier) | (User.email == identifier.lower()))
        .first()
    )
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="用户名/邮箱或密码错误")

    token = create_access_token(user.id, user.username)
    return AuthTokenResponse(access_token=token, user=_to_user_out(user))


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return _to_user_out(current_user)


@router.put("/profile", response_model=UserOut)
def update_profile(
    req: UserProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if req.email is not None:
        new_email = req.email.strip().lower()
        existing = db.query(User).filter(User.email == new_email, User.id != current_user.id).first()
        if existing:
            raise HTTPException(status_code=400, detail="该邮箱已被其他账号使用")
        current_user.email = new_email

    if req.full_name is not None:
        current_user.full_name = req.full_name.strip()
    if req.department is not None:
        current_user.department = req.department.strip()
    if req.bio is not None:
        current_user.bio = req.bio.strip()
    if req.clear_llm_api_key:
        current_user.llm_api_key = ""
    elif req.llm_api_key is not None:
        current_user.llm_api_key = req.llm_api_key.strip()
    if req.llm_base_url is not None:
        current_user.llm_base_url = req.llm_base_url.strip()
    if req.llm_model is not None:
        current_user.llm_model = req.llm_model.strip()
    if req.auto_clean_dwd is not None:
        current_user.auto_clean_dwd = req.auto_clean_dwd

    db.add(current_user)
    db.commit()
    db.refresh(current_user)
    return _to_user_out(current_user)


@router.put("/password")
def change_password(
    req: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(req.old_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    if req.old_password == req.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")

    current_user.password_hash = hash_password(req.new_password)
    db.add(current_user)
    db.commit()
    return {"message": "密码修改成功"}
