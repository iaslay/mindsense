"""用户画像存储模块：定义画像 schema、读写文件、合并新旧画像、渲染为 prompt 注入文本。"""
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

# === 全局配置 ===
PROFILE_DIR = Path(__file__).parent / "profiles"
SCHEMA_VERSION = 1

# === 字段类型分组（与 prompts.PROFILE_EXTRACTOR_SYSTEM 的 schema 严格对齐）===
# 叶子字段：{value, confidence, evidence, updated_at}
_LEAF_FIELDS: Dict[str, List[str]] = {
    "demographics": ["nickname", "age_range", "gender", "occupation"],
    "personality":  ["introversion", "expression_style", "preferred_response"],
    "life_context": ["family", "social"],
    "psychological": ["long_term_mood"],
}

# 列表字段：{items: [{value, confidence}], updated_at}
_LIST_FIELDS: Dict[str, List[str]] = {
    "life_context": ["current_events"],
    "psychological": ["pressure_sources", "coping_styles", "interests"],
}

# 给 prompt 用的字段中文标签（render_profile_for_prompt 用）
_FIELD_LABEL = {
    "nickname": "称呼", "age_range": "年龄段", "gender": "性别", "occupation": "职业",
    "introversion": "性格", "expression_style": "表达风格", "preferred_response": "期望回应",
    "family": "家庭", "social": "社交", "current_events": "近期事件",
    "long_term_mood": "长期情绪倾向", "pressure_sources": "压力源",
    "coping_styles": "应对方式", "interests": "兴趣爱好",
}


def _now_iso() -> str:
    """统一时间戳格式（秒级、本地时间），便于人类阅读。"""
    return datetime.now().isoformat(timespec="seconds")


def _empty_leaf() -> Dict[str, Any]:
    """空的叶子字段结构。"""
    return {"value": None, "confidence": 0, "evidence": "", "updated_at": ""}


def _empty_list_field() -> Dict[str, Any]:
    """空的列表字段结构。"""
    return {"items": [], "updated_at": ""}


def empty_profile(user_id: str) -> Dict[str, Any]:
    """生成全新空画像（所有字段未知）。"""
    profile: Dict[str, Any] = {
        "user_id": user_id,
        "schema_version": SCHEMA_VERSION,
        "profile_version": 0,
        "last_updated_at": "",
        "turn_count_at_last_update": 0,
    }
    # 按 schema 分组填充叶子字段
    for section, fields in _LEAF_FIELDS.items():
        profile.setdefault(section, {})
        for f in fields:
            profile[section][f] = _empty_leaf()
    # 按 schema 分组填充列表字段
    for section, fields in _LIST_FIELDS.items():
        profile.setdefault(section, {})
        for f in fields:
            profile[section][f] = _empty_list_field()
    return profile


def profile_path(user_id: str) -> Path:
    """返回该 user_id 对应的画像文件路径。"""
    return PROFILE_DIR / f"{user_id}.json"


def load_profile(user_id: str) -> Dict[str, Any]:
    """加载画像；文件不存在则创建空画像并落盘。"""
    PROFILE_DIR.mkdir(exist_ok=True)
    p = profile_path(user_id)
    if not p.exists():
        prof = empty_profile(user_id)
        save_profile(user_id, prof)
        return prof
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("profile file is not a dict")
        # 简单字段补齐（兼容旧文件缺字段的情况）
        merged = empty_profile(user_id)
        merged.update({k: v for k, v in data.items() if k in merged or k in ("demographics", "personality", "life_context", "psychological")})
        # 深合并各 section 缺失字段
        for section, fields in _LEAF_FIELDS.items():
            merged.setdefault(section, {})
            for f in fields:
                if f not in merged[section]:
                    merged[section][f] = _empty_leaf()
        for section, fields in _LIST_FIELDS.items():
            merged.setdefault(section, {})
            for f in fields:
                if f not in merged[section]:
                    merged[section][f] = _empty_list_field()
        merged["user_id"] = user_id  # 强制对齐
        return merged
    except Exception as e:
        print(f"[Warn profile] load failed ({e})，回退为空画像")
        return empty_profile(user_id)


def save_profile(user_id: str, profile: Dict[str, Any]) -> None:
    """原子写：先写 .tmp 再 os.replace，避免并发写出半文件。"""
    PROFILE_DIR.mkdir(exist_ok=True)
    p = profile_path(user_id)
    # 同目录下生成临时文件以保证 replace 在同一文件系统
    fd, tmp_path = tempfile.mkstemp(prefix=f".{user_id}_", suffix=".tmp", dir=str(PROFILE_DIR))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(profile, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, p)
    except Exception as e:
        # 清理残留临时文件
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        print(f"[Warn profile] save failed: {e}")


# ====== 合并逻辑 ======

def _merge_leaf(old_leaf: Dict[str, Any], new_leaf: Any) -> Dict[str, Any]:
    """单个叶子字段合并：新值 confidence ≥ 旧值才覆盖；新值为 None 或低置信度则保留旧值。"""
    if not isinstance(old_leaf, dict):
        old_leaf = _empty_leaf()
    if not isinstance(new_leaf, dict):
        return old_leaf

    new_value = new_leaf.get("value", None)
    new_conf = float(new_leaf.get("confidence", 0) or 0)
    old_value = old_leaf.get("value", None)
    old_conf = float(old_leaf.get("confidence", 0) or 0)

    # 新值为空或置信度过低 → 保留旧值
    if new_value is None or new_conf < 0.3:
        return old_leaf
    # 旧值为空 → 直接采纳新值
    if old_value is None:
        return {
            "value": new_value,
            "confidence": new_conf,
            "evidence": str(new_leaf.get("evidence", "") or ""),
            "updated_at": _now_iso(),
        }
    # 新值置信度 ≥ 旧值 → 覆盖
    if new_conf >= old_conf:
        return {
            "value": new_value,
            "confidence": new_conf,
            "evidence": str(new_leaf.get("evidence", "") or ""),
            "updated_at": _now_iso(),
        }
    return old_leaf


def _merge_list(old_field: Dict[str, Any], new_field: Any, max_items: int = 8) -> Dict[str, Any]:
    """列表字段合并：以 value 为 key 去重，confidence<0.4 的新条目丢弃，最多保留 max_items 条按 confidence 降序。"""
    if not isinstance(old_field, dict):
        old_field = _empty_list_field()
    old_items = old_field.get("items", []) or []
    if not isinstance(old_items, list):
        old_items = []

    # 用 dict 以 value 为 key 收集，新旧合并时取较大的 confidence
    bucket: Dict[str, float] = {}
    for it in old_items:
        if isinstance(it, dict) and it.get("value") is not None:
            v = str(it["value"]).strip()
            if not v:
                continue
            c = float(it.get("confidence", 0) or 0)
            bucket[v] = max(bucket.get(v, 0.0), c)

    changed = False
    if isinstance(new_field, dict):
        new_items = new_field.get("items", []) or []
        if isinstance(new_items, list):
            for it in new_items:
                if not isinstance(it, dict):
                    continue
                v = it.get("value")
                if v is None:
                    continue
                v = str(v).strip()
                if not v:
                    continue
                c = float(it.get("confidence", 0) or 0)
                # 已存在 → 取大；不存在且置信度足够 → 追加
                if v in bucket:
                    if c > bucket[v]:
                        bucket[v] = c
                        changed = True
                elif c >= 0.4:
                    bucket[v] = c
                    changed = True

    # 按 confidence 降序裁剪到 max_items
    merged_items = sorted(
        [{"value": v, "confidence": round(c, 3)} for v, c in bucket.items()],
        key=lambda x: x["confidence"],
        reverse=True,
    )[:max_items]

    return {
        "items": merged_items,
        "updated_at": _now_iso() if changed or not old_field.get("updated_at") else old_field.get("updated_at", ""),
    }


def merge_profile(old: Dict[str, Any], new: Any) -> Dict[str, Any]:
    """合并新旧画像；任何异常都返回 old，绝不丢失已有数据。"""
    if not isinstance(new, dict):
        return old
    try:
        result = json.loads(json.dumps(old))  # 深拷贝
        # 合并叶子字段
        for section, fields in _LEAF_FIELDS.items():
            new_section = new.get(section, {})
            if not isinstance(new_section, dict):
                continue
            for f in fields:
                result[section][f] = _merge_leaf(result[section].get(f, _empty_leaf()), new_section.get(f))
        # 合并列表字段
        for section, fields in _LIST_FIELDS.items():
            new_section = new.get(section, {})
            if not isinstance(new_section, dict):
                continue
            for f in fields:
                result[section][f] = _merge_list(result[section].get(f, _empty_list_field()), new_section.get(f))
        return result
    except Exception as e:
        print(f"[Warn profile] merge failed ({e})，保留旧画像")
        return old


# ====== 渲染为 prompt 注入文本 ======

def render_profile_for_prompt(profile: Dict[str, Any], min_conf: float = 0.5) -> str:
    """生成给 system prompt 用的紧凑可读文本（≤ 8 行）。

    只渲染 confidence ≥ min_conf 的字段；空块直接省略；无任何高置信字段时返回提示文本。
    """
    if not isinstance(profile, dict):
        return "（画像暂未建立）"

    lines: List[str] = []

    # 第一行：人口学（合并显示）
    demo = profile.get("demographics", {}) or {}
    demo_parts = []
    for f in ["nickname", "age_range", "gender", "occupation"]:
        leaf = demo.get(f, {})
        if isinstance(leaf, dict) and leaf.get("value") and float(leaf.get("confidence", 0) or 0) >= min_conf:
            demo_parts.append(f"{_FIELD_LABEL[f]}：{leaf['value']}")
    if demo_parts:
        lines.append("- " + " | ".join(demo_parts))

    # 第二行：性格
    pers = profile.get("personality", {}) or {}
    pers_parts = []
    for f in ["introversion", "expression_style", "preferred_response"]:
        leaf = pers.get(f, {})
        if isinstance(leaf, dict) and leaf.get("value") and float(leaf.get("confidence", 0) or 0) >= min_conf:
            pers_parts.append(f"{_FIELD_LABEL[f]}：{leaf['value']}")
    if pers_parts:
        lines.append("- " + " | ".join(pers_parts))

    # 第三行：生活背景
    life = profile.get("life_context", {}) or {}
    life_parts = []
    for f in ["family", "social"]:
        leaf = life.get(f, {})
        if isinstance(leaf, dict) and leaf.get("value") and float(leaf.get("confidence", 0) or 0) >= min_conf:
            life_parts.append(f"{_FIELD_LABEL[f]}：{leaf['value']}")
    events = life.get("current_events", {}) or {}
    ev_items = [it["value"] for it in (events.get("items") or [])
                if isinstance(it, dict) and float(it.get("confidence", 0) or 0) >= min_conf]
    if ev_items:
        life_parts.append(f"近期事件：{ '、'.join(ev_items[:4]) }")
    if life_parts:
        lines.append("- " + " | ".join(life_parts))

    # 第四/五行：心理特征
    psy = profile.get("psychological", {}) or {}
    mood = psy.get("long_term_mood", {})
    psy_parts = []
    if isinstance(mood, dict) and mood.get("value") and float(mood.get("confidence", 0) or 0) >= min_conf:
        psy_parts.append(f"{_FIELD_LABEL['long_term_mood']}：{mood['value']}")
    for f in ["pressure_sources", "coping_styles", "interests"]:
        field = psy.get(f, {})
        items = [it["value"] for it in (field.get("items") or [])
                 if isinstance(it, dict) and float(it.get("confidence", 0) or 0) >= min_conf]
        if items:
            psy_parts.append(f"{_FIELD_LABEL[f]}：{ '、'.join(items[:4]) }")
    if psy_parts:
        lines.append("- " + " | ".join(psy_parts))

    if not lines:
        return "（画像暂未建立，按通用风格回应即可）"
    return "\n".join(lines)


def render_profile_for_friend(profile: Dict[str, Any], min_conf: float = 0.5) -> str:
    """给朋友模型用的轻量画像——只包含性格和基础信息，不包含具体事件/压力源。

    避免朋友模型直接引用"近期事件""压力源"等具体内容导致聊天割裂。
    """
    if not isinstance(profile, dict):
        return ""

    parts: List[str] = []

    # 人口学基础信息
    demo = profile.get("demographics", {}) or {}
    demo_parts = []
    for f in ["nickname", "age_range", "occupation"]:
        leaf = demo.get(f, {})
        if isinstance(leaf, dict) and leaf.get("value") and float(leaf.get("confidence", 0) or 0) >= min_conf:
            demo_parts.append(f"{_FIELD_LABEL[f]}：{leaf['value']}")
    if demo_parts:
        parts.append(" | ".join(demo_parts))

    # 性格特征（不包含期望回应等具体行为偏好）
    pers = profile.get("personality", {}) or {}
    pers_parts = []
    for f in ["introversion", "expression_style"]:
        leaf = pers.get(f, {})
        if isinstance(leaf, dict) and leaf.get("value") and float(leaf.get("confidence", 0) or 0) >= min_conf:
            pers_parts.append(f"{_FIELD_LABEL[f]}：{leaf['value']}")
    if pers_parts:
        parts.append(" | ".join(pers_parts))

    if not parts:
        return ""
    return "用户基础信息：" + "；".join(parts)
