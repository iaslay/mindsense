"""持续会话存储模块：保存对话历史、PHQ-9 进度与策略状态。"""
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

SESSION_DIR = Path(__file__).parent / "sessions"
SCHEMA_VERSION = 1
PHQ9_KEYS = {"q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9"}
VALID_ROLES = {"user", "assistant"}


def _now_iso() -> str:
    """统一时间戳格式（秒级、本地时间），便于人类阅读。"""
    return datetime.now().isoformat(timespec="seconds")


def empty_session(user_id: str) -> Dict[str, Any]:
    """生成全新的空会话。"""
    now = _now_iso()
    return {
        "user_id": user_id,
        "schema_version": SCHEMA_VERSION,
        "session_version": 0,
        "created_at": now,
        "last_saved_at": "",
        "history": [],
        "phq9": {
            "scores": {},
            "evidence": {},
            "touched_dims": {},
            "last_target": "",
        },
        "strategy": {
            "last_strategy": None,
            "strategy_history": [],
        },
        "counters": {
            "short_reply_streak": 0,
            "turn_counter": 0,
        },
    }


def session_path(user_id: str) -> Path:
    """返回该 user_id 对应的持续会话文件路径。"""
    return SESSION_DIR / f"{user_id}.json"


def _safe_int(value: Any, default: int = 0) -> int:
    """把外部数据尽量转成非负整数。"""
    try:
        return max(0, int(value))
    except Exception:
        return default


def _normalize_history(value: Any) -> List[Dict[str, str]]:
    """过滤并规范化历史消息。"""
    if not isinstance(value, list):
        return []
    messages: List[Dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in VALID_ROLES and isinstance(content, str):
            messages.append({"role": role, "content": content})
    return messages


def _normalize_scores(value: Any) -> Dict[str, int]:
    """只保留 q1-q9 且分值为 0-3 的量表答案。"""
    if not isinstance(value, dict):
        return {}
    scores: Dict[str, int] = {}
    for q, score in value.items():
        if q not in PHQ9_KEYS:
            continue
        try:
            score_int = int(score)
        except Exception:
            continue
        if 0 <= score_int <= 3:
            scores[q] = score_int
    return scores


def _normalize_evidence(value: Any) -> Dict[str, List[str]]:
    """把证据字段统一成字符串列表。"""
    if not isinstance(value, dict):
        return {}
    evidence: Dict[str, List[str]] = {}
    for q, items in value.items():
        if q not in PHQ9_KEYS:
            continue
        if isinstance(items, list):
            evidence[q] = [str(item) for item in items if item is not None]
        elif items is not None:
            evidence[q] = [str(items)]
    return evidence


def _normalize_touched_dims(value: Any) -> Dict[str, int]:
    """规范化已触达维度计数。"""
    if not isinstance(value, dict):
        return {}
    touched: Dict[str, int] = {}
    for q, count in value.items():
        if q in PHQ9_KEYS:
            touched[q] = _safe_int(count)
    return touched


def _normalize_strategy(value: Any) -> Dict[str, Any]:
    """规范化策略状态。"""
    if not isinstance(value, dict):
        value = {}
    history = value.get("strategy_history", [])
    if not isinstance(history, list):
        history = []
    history = [item for item in history if isinstance(item, dict)][-10:]
    last_strategy = value.get("last_strategy")
    if last_strategy is not None and not isinstance(last_strategy, dict):
        last_strategy = None
    if last_strategy is None and history:
        last_strategy = history[-1]
    return {
        "last_strategy": last_strategy,
        "strategy_history": history,
    }


def _normalize_session(user_id: str, data: Any) -> Dict[str, Any]:
    """把旧/坏/缺字段的会话数据补齐为当前 schema。"""
    base = empty_session(user_id)
    if not isinstance(data, dict):
        return base

    phq9 = data.get("phq9", {}) if isinstance(data.get("phq9"), dict) else {}
    counters = data.get("counters", {}) if isinstance(data.get("counters"), dict) else {}

    base["schema_version"] = SCHEMA_VERSION
    base["session_version"] = _safe_int(data.get("session_version", 0))
    base["created_at"] = str(data.get("created_at") or base["created_at"])
    base["last_saved_at"] = str(data.get("last_saved_at") or "")
    base["history"] = _normalize_history(data.get("history", []))
    base["phq9"] = {
        "scores": _normalize_scores(phq9.get("scores", {})),
        "evidence": _normalize_evidence(phq9.get("evidence", {})),
        "touched_dims": _normalize_touched_dims(phq9.get("touched_dims", {})),
        "last_target": phq9.get("last_target", "") if phq9.get("last_target", "") in PHQ9_KEYS else "",
    }
    base["strategy"] = _normalize_strategy(data.get("strategy", {}))
    base["counters"] = {
        "short_reply_streak": _safe_int(counters.get("short_reply_streak", 0)),
        "turn_counter": _safe_int(counters.get("turn_counter", 0)),
    }
    base["user_id"] = user_id
    return base


def load_session(user_id: str) -> Dict[str, Any]:
    """加载持续会话；文件不存在或损坏时返回空会话。"""
    p = session_path(user_id)
    if not p.exists():
        return empty_session(user_id)
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _normalize_session(user_id, data)
    except Exception as e:
        print(f"[Warn session] load failed ({e})，回退为空会话")
        return empty_session(user_id)


def save_session(user_id: str, session: Dict[str, Any]) -> None:
    """原子写持续会话。失败不影响主对话。"""
    SESSION_DIR.mkdir(exist_ok=True)
    p = session_path(user_id)
    normalized = _normalize_session(user_id, session)
    normalized["session_version"] = int(normalized.get("session_version", 0) or 0) + 1
    normalized["last_saved_at"] = _now_iso()

    fd, tmp_path = tempfile.mkstemp(prefix=f".{user_id}_", suffix=".tmp", dir=str(SESSION_DIR))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(normalized, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, p)
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        print(f"[Warn session] save failed: {e}")


def clear_session(user_id: str) -> None:
    """删除该用户的持续会话文件；文件不存在也视为成功。"""
    p = session_path(user_id)
    try:
        if p.exists():
            p.unlink()
    except Exception as e:
        print(f"[Warn session] clear failed: {e}")
