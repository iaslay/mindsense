"""MindSense Web 服务入口：提供聊天 API 并托管静态前端。"""
import re
import threading
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import (
    MODEL,
    create_state,
    generate_diary_for_state,
    get_profile_snapshot,
    get_report_data,
    get_session_snapshot,
    main_dialogue,
    reset_state_runtime,
)
from session_store import clear_session

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
USER_ID_RE = re.compile(r"^[\w\-\[\].一-鿿]{1,64}$")

app = FastAPI(title="MindSense Web", version="1.0.0")

sessions: Dict[str, Any] = {}
session_locks: Dict[str, threading.Lock] = {}
sessions_guard = threading.Lock()


class SessionRequest(BaseModel):
    user_id: str = Field(default="default", min_length=1, max_length=64)


class ChatRequest(BaseModel):
    user_id: str = Field(default="default", min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=4000)


class DiaryRequest(BaseModel):
    user_id: str = Field(default="default", min_length=1, max_length=64)


class ResetRequest(BaseModel):
    user_id: str = Field(default="default", min_length=1, max_length=64)


def _normalize_user_id(user_id: str) -> str:
    """限制 user_id 只能作为本地文件名使用，避免路径穿越。"""
    user_id = (user_id or "default").strip()
    if not USER_ID_RE.fullmatch(user_id):
        raise HTTPException(status_code=400, detail="用户 ID 只能包含中文、字母、数字、下划线、中划线、点和方括号，长度不超过 64")
    return user_id


def _get_or_create_state(user_id: str):
    """获取或创建用户会话，并保证会话锁同步创建。"""
    user_id = _normalize_user_id(user_id)
    with sessions_guard:
        if user_id not in sessions:
            sessions[user_id] = create_state(user_id)
            session_locks[user_id] = threading.Lock()
        return sessions[user_id], session_locks[user_id]


def _public_profile_summary(profile: Dict[str, Any]) -> Dict[str, Any]:
    """提取前端卡片常用字段，完整画像仍通过 profile 原样返回。"""
    return {
        "profile_version": profile.get("profile_version", 0),
        "last_updated_at": profile.get("last_updated_at", ""),
        "turn_count_at_last_update": profile.get("turn_count_at_last_update", 0),
    }


@app.get("/api/health")
def health():
    return {"ok": True, "app": "MindSense", "model": MODEL}


@app.post("/api/session")
def create_or_load_session(req: SessionRequest):
    state, lock = _get_or_create_state(req.user_id)
    with lock:
        snapshot = get_session_snapshot(state)
        profile = get_profile_snapshot(state)
    snapshot["profile_summary"] = _public_profile_summary(profile)
    return snapshot


@app.post("/api/chat")
def chat(req: ChatRequest):
    state, lock = _get_or_create_state(req.user_id)
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="消息不能为空")

    with lock:
        try:
            reply = main_dialogue(state, message)
        except RuntimeError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"生成回复失败：{e}") from e
        snapshot = get_session_snapshot(state)

    snapshot["reply"] = reply
    snapshot["high_risk"] = reply.startswith("听到你这样说我很担心你")
    return snapshot


@app.get("/api/report")
def report(user_id: str = Query(default="default", min_length=1, max_length=64)):
    state, lock = _get_or_create_state(user_id)
    with lock:
        data = get_report_data(state)
    data["user_id"] = _normalize_user_id(user_id)
    return data


@app.post("/api/diary")
def diary(req: DiaryRequest):
    state, lock = _get_or_create_state(req.user_id)
    with lock:
        try:
            diary_text = generate_diary_for_state(state)
        except RuntimeError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"生成日记失败：{e}") from e
    return {"user_id": state.user_id, "diary": diary_text}


@app.get("/api/profile")
def profile(user_id: str = Query(default="default", min_length=1, max_length=64)):
    state, lock = _get_or_create_state(user_id)
    with lock:
        profile_data = get_profile_snapshot(state)
    return {
        "user_id": state.user_id,
        "profile": profile_data,
        "summary": _public_profile_summary(profile_data),
    }


@app.post("/api/session/reset")
def reset_session(req: ResetRequest):
    state, lock = _get_or_create_state(req.user_id)
    with lock:
        clear_session(state.user_id)
        reset_state_runtime(state)
        snapshot = get_session_snapshot(state)
    return {"ok": True, **snapshot}


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="前端页面尚未创建")
    return FileResponse(index_path)
