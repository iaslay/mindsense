import os, json, sys, threading
from typing import Dict, Any, List
from volcenginesdkarkruntime import Ark
from phq9 import PHQ9_DIMENSIONS, score_phq9
from datetime import datetime
from prompts import (
    FRIEND_SYSTEM, STRATEGY_AGENT_SYSTEM, EXTRACTOR_SYSTEM,
    SAFETY_CLASSIFIER,
    DIARY_SYSTEM, DIARY_PROMPT_TEMPLATE,
    PROFILE_EXTRACTOR_SYSTEM, PROFILE_INJECTION_TEMPLATE,
    FRIEND_DIRECTION_TEMPLATE,
)
from utils import _safe_json_loads
from profile_store import (
    load_profile, save_profile, merge_profile, render_profile_for_prompt,
    render_profile_for_friend,
)
from session_store import load_session, save_session

# === Ark 配置 ===
ark_api_key = os.getenv("ARK_API_KEY")
ark_base_url = os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
MODEL = os.getenv("MODEL_NAME", "deepseek-v3-2-251201")
_client = None

# ====== 工具函数 ======
def _get_client() -> Ark:
    """延迟初始化 Ark 客户端，避免在未配置密钥时暴露默认密钥。"""
    global _client
    if not ark_api_key:
        raise RuntimeError("请先设置 ARK_API_KEY 环境变量")
    if _client is None:
        _client = Ark(base_url=ark_base_url, api_key=ark_api_key)
    return _client


def chat(system: str, messages: List[Dict[str,str]], temperature: float = 0.3) -> str:
    resp = _get_client().chat.completions.create(
        model=MODEL,
        messages=[{"role":"system","content":system}] + messages,
        temperature=temperature,
        max_tokens=2000
    )
    return resp.choices[0].message.content

def risk_check(text: str) -> Dict[str, Any]:
    out = chat(SAFETY_CLASSIFIER, [{"role":"user","content":text}], temperature=0)
    return _safe_json_loads(out, {"risk": "low", "reason": "parse_failed"}, label="risk")

# ====== 状态 ======
class State:
    """会话状态。每个用户一个独立 State 实例,内存中持有当前画像快照。"""
    def __init__(self, user_id: str, profile: Dict[str, Any]):
        self.user_id = user_id
        self.history: List[Dict[str,str]] = []
        self.phq9_scores: Dict[str,int] = {}        # 已确认得分
        self.phq9_evidence: Dict[str,List[str]] = {}
        self.phq9_touched_dims: Dict[str,int] = {}  # 已自然聊到/问到过的维度
        self.phq9_last_target: str = ""             # 上一次策略目标，避免重复跳转
        self.strategy_history: List[Dict[str, Any]] = []
        self.short_reply_streak: int = 0            # 连续短答次数，辅助判断话题收束
        self.last_strategy = None

        # === 画像相关 ===
        self.profile: Dict[str, Any] = profile      # 当前画像快照(内存缓存,落盘在 profile_store)
        self.profile_lock = threading.Lock()        # 读写锁:主线程读快照 vs 后台 worker 写
        self.turn_counter: int = 0                  # 用户轮次计数
        self.profile_update_interval: int = 2       # 每 N 轮触发一次后台更新
        self.profile_update_inflight: bool = False  # 是否有后台任务正在跑(防并发触发)
        self.profile_inflight_lock = threading.Lock()  # 守护 inflight 标志的锁

# ====== 隐式量表抽取 ======
def extract_scores(history: List[Dict[str,str]]) -> Dict[str, Any]:
    out = chat(EXTRACTOR_SYSTEM, history[-12:], temperature=0)
    parsed = _safe_json_loads(out, {}, label="extractor")
    return parsed if isinstance(parsed, dict) else {}

def merge_scores(extracted: Dict[str, Any], state: State, min_conf=0.55):
    for q, info in extracted.items():
        score = info.get("score")
        conf = info.get("confidence", 0)
        ev = info.get("evidence", [])
        if score != "unknown" and conf >= min_conf:
            state.phq9_scores[q] = int(score)
            if ev:
                state.phq9_evidence[q] = ev


PHQ9_KEYS = ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9"]
VALID_ACTIONS = {"deepen", "shift", "free_chat"}
Q9_RISK_HINTS = ["想死", "自杀", "自伤", "轻生", "不想活", "活不下去", "消失", "结束生命", "伤害自己"]
SHORT_REPLY_HINTS = {"嗯", "嗯嗯", "好", "还好", "没事", "没啥", "没有", "不知道", "就这样", "随便", "算了"}


def _is_short_reply(text: str) -> bool:
    """判断用户是否像在收束话题，供策略判断自然跳转时参考。"""
    normalized = text.strip().replace("。", "").replace("！", "").replace("？", "").replace(".", "")
    return len(normalized) <= 6 or normalized in SHORT_REPLY_HINTS


def _recent_user_text(history: List[Dict[str, str]], limit: int = 2) -> str:
    """拼接最近几条用户消息，用于 q9 安全兜底。"""
    texts = [m.get("content", "") for m in history if m.get("role") == "user"]
    return "\n".join(texts[-limit:])


def _get_unexplored_dims(state: State) -> List[str]:
    """返回既未评分、也未触达的维度。"""
    return [q for q in PHQ9_KEYS if q not in state.phq9_scores and q not in state.phq9_touched_dims]


def _free_chat_strategy(reason: str) -> Dict[str, Any]:
    """生成统一的自由聊天策略，避免各处兜底格式不一致。"""
    return {
        "action": "free_chat",
        "target": "",
        "reason": reason,
        "topic_status": "unclear",
        "natural_fit": False,
        "transition_context": "",
        "direction": "",
    }


def _normalize_strategy(parsed: Dict[str, Any], state: State, shift_candidates: List[str], history: List[Dict[str, str]]) -> Dict[str, Any]:
    """对策略模型输出做强约束，宁可自由聊天也不硬转量表话题。"""
    if not isinstance(parsed, dict):
        return _free_chat_strategy("parse_failed")

    if "direction" not in parsed and parsed.get("text"):
        parsed["direction"] = parsed.get("text", "")

    strategy = {
        "action": parsed.get("action", "free_chat"),
        "target": parsed.get("target", "") or "",
        "reason": parsed.get("reason", "") or "",
        "topic_status": parsed.get("topic_status", "unclear") or "unclear",
        "natural_fit": bool(parsed.get("natural_fit", False)),
        "transition_context": parsed.get("transition_context", "") or "",
        "direction": parsed.get("direction", "") or "",
    }

    if strategy["action"] not in VALID_ACTIONS:
        return _free_chat_strategy("invalid_action")

    if strategy["action"] == "free_chat":
        return _free_chat_strategy(strategy["reason"] or "default_free_chat")

    target = strategy["target"]
    if target not in PHQ9_KEYS:
        return _free_chat_strategy("invalid_target")

    if strategy["action"] == "deepen":
        if not strategy["direction"]:
            return _free_chat_strategy("deepen_missing_direction")
        if parsed.get("natural_fit") is False:
            return _free_chat_strategy("deepen_without_natural_fit")
        if target == "q9" and not any(hint in _recent_user_text(history) for hint in Q9_RISK_HINTS):
            return _free_chat_strategy("q9_without_user_signal")
        return strategy

    if strategy["action"] == "shift":
        if strategy["topic_status"] != "finished":
            return _free_chat_strategy("shift_topic_not_finished")
        if target not in shift_candidates:
            return _free_chat_strategy("shift_target_not_candidate")
        if target == "q9":
            return _free_chat_strategy("shift_q9_blocked")
        if target == state.phq9_last_target:
            return _free_chat_strategy("shift_repeated_target")
        if not strategy["direction"]:
            return _free_chat_strategy("shift_missing_direction")
        return strategy

    return _free_chat_strategy("unknown_strategy_state")


# ====== 策略 Agent（幕后大脑）======
def decide_strategy(
    history: List[Dict[str, str]],
    phq9_scores: Dict[str, int],
    phq9_evidence: Dict[str, List[str]],
    profile_block: str = "",
    state: State = None,
) -> Dict[str, Any]:
    """调用策略 Agent，决定本轮自由聊天、顺势深入或自然跳转。"""
    known_dims = [q for q in PHQ9_KEYS if q in phq9_scores]
    unknown_dims = [q for q in PHQ9_KEYS if q not in phq9_scores]
    touched_dims = dict(state.phq9_touched_dims) if state else {}
    unexplored_dims = _get_unexplored_dims(state) if state else unknown_dims
    shift_candidates = [q for q in unexplored_dims if q != "q9"]

    context = {
        "known_scores": {q: phq9_scores[q] for q in known_dims},
        "known_evidence": {q: phq9_evidence.get(q, []) for q in known_dims},
        "scored_dims": known_dims,
        "unscored_dims": unknown_dims,
        "touched_dims": touched_dims,
        "unexplored_dims": unexplored_dims,
        "shift_candidates": shift_candidates,
        "last_target": state.phq9_last_target if state else "",
        "short_reply_streak": state.short_reply_streak if state else 0,
        "recent_strategy": state.last_strategy if state else None,
    }

    # 拼装 system prompt（策略 prompt + 画像注入）
    sys_prompt = STRATEGY_AGENT_SYSTEM
    if profile_block:
        sys_prompt = sys_prompt + PROFILE_INJECTION_TEMPLATE.format(profile_snippet=profile_block)

    # 把 PHQ-9 状态作为一条 system 消息传进去（不污染 system prompt 缓存）
    messages = history[-8:] + [
        {"role": "system", "content": f"Current PHQ-9 state: {json.dumps(context, ensure_ascii=False)}"},
    ]

    out = chat(sys_prompt, messages, temperature=0.2)
    parsed = _safe_json_loads(out, {}, label="strategy_agent")
    strategy = _normalize_strategy(parsed, state, shift_candidates, history) if state else _free_chat_strategy("missing_state")
    strategy["shift_candidates"] = shift_candidates
    strategy["unexplored_dims"] = unexplored_dims
    return strategy


# ====== 用户画像 Agent ======
def run_profile_extractor(current_profile: Dict[str, Any],
                          history: List[Dict[str, str]]) -> Dict[str, Any]:
    """调用画像抽取 agent,输入 current_profile + 最近对话,输出新画像 JSON。"""
    payload = {
        "current_profile": current_profile,
        "recent_dialogue": history[-20:],
    }
    out = chat(
        PROFILE_EXTRACTOR_SYSTEM,
        [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        temperature=0,
    )
    parsed = _safe_json_loads(out, {}, label="profile_extractor")
    return parsed if isinstance(parsed, dict) else {}


def _profile_update_worker(state: State, history_snapshot: List[Dict[str, str]]) -> None:
    """后台线程:调画像抽取 → 合并 → 写回 state + 落盘。失败不影响主对话。"""
    try:
        with state.profile_lock:
            current_profile = json.loads(json.dumps(state.profile))

        new_profile = run_profile_extractor(current_profile, history_snapshot)
        merged = merge_profile(current_profile, new_profile)

        merged["profile_version"] = int(current_profile.get("profile_version", 0) or 0) + 1
        merged["last_updated_at"] = datetime.now().isoformat(timespec="seconds")
        merged["turn_count_at_last_update"] = len(history_snapshot)

        with state.profile_lock:
            state.profile = merged
        save_profile(state.user_id, merged)
        print(f"\n[Debug] 画像已更新 -> v{merged['profile_version']}")
    except Exception as e:
        print(f"[Warn profile] update failed: {e}")
    finally:
        with state.profile_inflight_lock:
            state.profile_update_inflight = False


def _try_kick_profile_update(state: State) -> None:
    """节流 + inflight 锁双闸,启动后台 worker 更新画像。"""
    with state.profile_inflight_lock:
        if state.profile_update_inflight:
            return
        state.profile_update_inflight = True

    history_snapshot = list(state.history)
    t = threading.Thread(
        target=_profile_update_worker,
        args=(state, history_snapshot),
        daemon=True,
    )
    t.start()


# ====== 主对话 ======
def main_dialogue(state: State, user_text: str) -> str:
    state.history.append({"role":"user","content":user_text})
    if _is_short_reply(user_text):
        state.short_reply_streak += 1
    else:
        state.short_reply_streak = 0

    # 1. 风险检测
    rc = risk_check(user_text)
    print(f"\n[Debug] 风险检测: {rc}")
    if rc.get("risk") == "high":
        assistant = "听到你这样说我很担心你。现在最重要的是安全,你愿意联系身边可信的人或当地紧急求助吗?"
        state.history.append({"role": "assistant", "content": assistant})
        state.turn_counter += 1
        save_current_session(state)
        return assistant

    # 2. PHQ-9 隐式抽取
    extracted = extract_scores(state.history)
    merge_scores(extracted, state)
    print(f"\n[Debug] 抽取结果: {extracted}")

    # 3. 读取画像快照（策略 agent 用完整画像，朋友模型用轻量画像）
    with state.profile_lock:
        profile_snapshot = json.loads(json.dumps(state.profile))
    profile_block = render_profile_for_prompt(profile_snapshot)            # 给策略 agent
    friend_profile_block = render_profile_for_friend(profile_snapshot)     # 给朋友模型

    # 4. 策略 agent 决策（幕后大脑）
    strategy = decide_strategy(
        history=state.history,
        phq9_scores=state.phq9_scores,
        phq9_evidence=state.phq9_evidence,
        profile_block=profile_block,
        state=state,
    )
    if strategy["action"] in ("deepen", "shift") and strategy.get("target") in PHQ9_KEYS:
        target = strategy["target"]
        state.phq9_touched_dims[target] = state.phq9_touched_dims.get(target, 0) + 1
        state.phq9_last_target = target
    state.last_strategy = strategy
    state.strategy_history.append(strategy)
    state.strategy_history = state.strategy_history[-10:]
    print(f"\n[Debug] 策略: action={strategy['action']} target={strategy.get('target','')} "
          f"topic={strategy.get('topic_status','')} natural_fit={strategy.get('natural_fit')} "
          f"reason={strategy.get('reason','')}")
    print(f"[Debug] 已触达维度: {state.phq9_touched_dims} 候选跳转: {strategy.get('shift_candidates', [])}")

    # 5. 朋友模型生成回复（带或不带方向提示）
    friend_system = FRIEND_SYSTEM
    if friend_profile_block:
        friend_system = friend_system + PROFILE_INJECTION_TEMPLATE.format(
            profile_snippet=friend_profile_block
        )
    if strategy["action"] in ("deepen", "shift") and strategy.get("direction"):
        friend_system = friend_system + FRIEND_DIRECTION_TEMPLATE.format(
            direction=strategy["direction"]
        )
        print(f"\n[Debug] 策略方向: {strategy['direction']}")

    assistant = chat(
        friend_system,
        state.history[-8:],
        temperature=0.6,
    )

    state.history.append({"role":"assistant","content":assistant})

    # 6. 触发后台画像更新
    state.turn_counter += 1
    if state.turn_counter % state.profile_update_interval == 0:
        _try_kick_profile_update(state)
    save_current_session(state)

    return assistant

# ====== 结束时输出分数+证据 ======
def report(state: State):
    score = score_phq9(state.phq9_scores)
    print("\n=== PHQ-9 估计结果 ===")
    print("总分:", score["total"], "严重程度:", score["severity"])
    print("依据片段：")
    for q, ev in state.phq9_evidence.items():
        dim = PHQ9_DIMENSIONS.get(q, q)
        print(f"- {q}({dim}): {ev}")

def _apply_session_to_state(state: State, session: Dict[str, Any]) -> None:
    """把持久化会话恢复到内存 State。"""
    phq9 = session.get("phq9", {}) if isinstance(session.get("phq9"), dict) else {}
    strategy = session.get("strategy", {}) if isinstance(session.get("strategy"), dict) else {}
    counters = session.get("counters", {}) if isinstance(session.get("counters"), dict) else {}

    state.history = list(session.get("history", []))
    state.phq9_scores = dict(phq9.get("scores", {}))
    state.phq9_evidence = json.loads(json.dumps(phq9.get("evidence", {}), ensure_ascii=False))
    state.phq9_touched_dims = dict(phq9.get("touched_dims", {}))
    state.phq9_last_target = phq9.get("last_target", "") or ""
    state.strategy_history = list(strategy.get("strategy_history", []))[-10:]
    state.last_strategy = strategy.get("last_strategy") or (state.strategy_history[-1] if state.strategy_history else None)
    state.short_reply_streak = int(counters.get("short_reply_streak", 0) or 0)
    state.turn_counter = int(counters.get("turn_counter", 0) or 0)


def _session_from_state(state: State) -> Dict[str, Any]:
    """把内存 State 转成可落盘的持续会话结构。"""
    return {
        "user_id": state.user_id,
        "history": list(state.history),
        "phq9": {
            "scores": dict(state.phq9_scores),
            "evidence": json.loads(json.dumps(state.phq9_evidence, ensure_ascii=False)),
            "touched_dims": dict(state.phq9_touched_dims),
            "last_target": state.phq9_last_target,
        },
        "strategy": {
            "last_strategy": state.last_strategy,
            "strategy_history": list(state.strategy_history[-10:]),
        },
        "counters": {
            "short_reply_streak": state.short_reply_streak,
            "turn_counter": state.turn_counter,
        },
    }


def save_current_session(state: State) -> None:
    """保存当前持续会话，失败不影响主流程。"""
    save_session(state.user_id, _session_from_state(state))


def reset_state_runtime(state: State) -> None:
    """清空当前会话运行时字段，保留并刷新用户画像。"""
    state.history = []
    state.phq9_scores = {}
    state.phq9_evidence = {}
    state.phq9_touched_dims = {}
    state.phq9_last_target = ""
    state.strategy_history = []
    state.last_strategy = None
    state.short_reply_streak = 0
    state.turn_counter = 0
    with state.profile_lock:
        state.profile = load_profile(state.user_id)
    with state.profile_inflight_lock:
        state.profile_update_inflight = False


def create_state(user_id: str) -> State:
    """加载用户画像和持续会话状态，供 CLI 和 Web 共同使用。"""
    profile = load_profile(user_id)
    state = State(user_id, profile)
    _apply_session_to_state(state, load_session(user_id))
    return state


def get_profile_snapshot(state: State) -> Dict[str, Any]:
    """安全复制当前画像，避免调用方直接持有可变引用。"""
    with state.profile_lock:
        return json.loads(json.dumps(state.profile))


def get_report_data(state: State) -> Dict[str, Any]:
    """返回前端可直接渲染的 PHQ-9 估计结果。"""
    score = score_phq9(state.phq9_scores)
    return {
        "total": score["total"],
        "severity": score["severity"],
        "scores": dict(state.phq9_scores),
        "evidence": json.loads(json.dumps(state.phq9_evidence, ensure_ascii=False)),
        "dimensions": PHQ9_DIMENSIONS,
    }


def get_session_snapshot(state: State) -> Dict[str, Any]:
    """汇总 Web 前端需要的当前会话状态。"""
    profile = get_profile_snapshot(state)
    return {
        "user_id": state.user_id,
        "history": list(state.history),
        "report": get_report_data(state),
        "profile_version": profile.get("profile_version", 0),
        "last_updated_at": profile.get("last_updated_at", ""),
        "profile_update_inflight": state.profile_update_inflight,
        "last_strategy": state.last_strategy,
        "phq9_touched_dims": dict(state.phq9_touched_dims),
        "phq9_last_target": state.phq9_last_target,
        "short_reply_streak": state.short_reply_streak,
        "strategy_history": list(state.strategy_history),
    }


def generate_diary_for_state(state: State) -> str:
    """基于当前画像快照和对话历史生成今日情绪日记。"""
    profile_block = render_profile_for_prompt(get_profile_snapshot(state))
    return generate_daily_diary(state, profile_block=profile_block)


def generate_daily_diary(state: State, profile_block: str = "") -> str:
    if not state.history:
        return "今天我们还没有聊天哦,期待听到你的声音~"

    today_date = datetime.now().strftime("%Y-%m-%d")
    dialogue_json = json.dumps(state.history, ensure_ascii=False)

    prompt = DIARY_PROMPT_TEMPLATE.format(
        today_date=today_date,
        dialogue_json=dialogue_json
    )

    diary_system = DIARY_SYSTEM
    if profile_block:
        diary_system = diary_system + PROFILE_INJECTION_TEMPLATE.format(profile_snippet=profile_block)

    return chat(
        diary_system,
        [{"role": "user", "content": prompt}],
        temperature=0.3
    )


def resolve_user_id() -> str:
    if len(sys.argv) >= 2 and sys.argv[1].strip():
        return sys.argv[1].strip()
    try:
        uid = input("请输入用户 ID(直接回车默认 'default'):").strip()
    except EOFError:
        uid = ""
    return uid or "default"


# ====== 入口 ======
def main():
    print("=" * 60)
    print("MindSense 心理陪伴系统 (朋友模式 + 幕后策略)")
    print("=" * 60)

    user_id = resolve_user_id()
    state = create_state(user_id)
    print(f"当前用户:{user_id}  画像版本:v{state.profile.get('profile_version', 0)}")
    print("输入 'quit' 退出,'report' 生成分数+证据,'diary' 生成今日情绪日记,'profile' 查看当前画像")
    print("=" * 60)

    while True:
        user_text = input("\n你:").strip()
        if not user_text:
            continue
        if user_text.lower() == "quit":
            print("\n再见!")
            break
        if user_text.lower() == "report":
            report(state)
            continue

        if user_text.lower() == "diary":
            with state.profile_lock:
                snap = json.loads(json.dumps(state.profile))
            block = render_profile_for_prompt(snap)
            diary = generate_daily_diary(state, profile_block=block)
            print(f"\n今日情绪日记:\n{diary}")
            continue

        if user_text.lower() == "profile":
            with state.profile_lock:
                snap = json.loads(json.dumps(state.profile))
            print("\n=== 当前用户画像 ===")
            print(json.dumps(snap, ensure_ascii=False, indent=2))
            continue

        reply = main_dialogue(state, user_text)
        print(f"\n朋友:{reply}")

if __name__ == "__main__":
    main()
