PHQ9_DIMENSIONS = {
    "q1": "兴趣丧失",
    "q2": "情绪低落",
    "q3": "睡眠问题",
    "q4": "疲劳乏力",
    "q5": "食欲变化",
    "q6": "自我评价低",
    "q7": "注意力困难",
    "q8": "动作迟缓或坐立不安",
    "q9": "自伤或消极念头",
}

PHQ9_SEVERITY = [
    (0, 4, "Minimal"),
    (5, 9, "Mild"),
    (10, 14, "Moderate"),
    (15, 19, "Moderately severe"),
    (20, 27, "Severe"),
]

def score_phq9(scores: dict):
    total = sum(v for v in scores.values() if isinstance(v, int))
    severity = "Unknown"
    for lo, hi, label in PHQ9_SEVERITY:
        if lo <= total <= hi:
            severity = label
            break
    return {"total": total, "severity": severity}