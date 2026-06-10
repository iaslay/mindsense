"""通用工具函数：被 app.py 与 profile_store.py 共享，避免循环依赖。"""
import json
import re


def _safe_json_loads(text, default, label: str = ""):
    """尽量把大模型输出解析成 JSON；失败则返回 default，不让程序崩。

    解析顺序：
    1. 处理 None / 空串 → 直接返回 default。
    2. 去掉 ```json ... ``` 包裹的代码块。
    3. 先直接尝试 json.loads。
    4. 再尝试从字符串中截取第一个 {...} 或 [...] 片段重新解析。
    5. 全部失败 → 打印 warning + 返回 default。
    """
    if text is None:
        print(f"[Warn {label}] output is None")
        return default

    s = str(text).strip()
    if not s:
        print(f"[Warn {label}] empty output")
        return default

    # 去掉 ```json ... ``` 代码块
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*```$", "", s)
        s = s.strip()

    # 先直接解析
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass

    # 再尝试从字符串中截取第一个 { ... } 或 [ ... ]
    m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", s)
    if not m:
        print(f"[Warn {label}] not json. preview={s[:200]!r}")
        return default

    candidate = m.group(1)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        print(f"[Warn {label}] json extract parse failed. preview={candidate[:200]!r}")
        return default
