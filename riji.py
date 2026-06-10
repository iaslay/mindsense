import os
from datetime import datetime
from openai import OpenAI

# ==========================================
# 1. 基础配置 (基于你的变量定义)
# ==========================================
ark_api_key = os.getenv("ARK_API_KEY")
ark_base_url = os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
MODEL = os.getenv("MODEL_NAME", "deepseek-v3-2-251201")

if not ark_api_key:
    raise RuntimeError("请先设置 ARK_API_KEY 环境变量")

# 初始化客户端
client = OpenAI(
    api_key=ark_api_key,
    base_url=ark_base_url
)

# ==========================================
# 2. 核心智能体类定义 (MindSense Core & Diary)
# ==========================================
class MindSenseAgent:
    def __init__(self):
        # 核心系统提示词：定义人设与基调
        self.system_prompt = """你现在是 MindSense，一个温暖、专属的 AI 情绪陪伴宠物。
你的主要用户是青少年及职场青年。请提供 24/7 无评判的倾听。
交互原则：
1. 语言风格亲切、自然，像一个懂事且包容的好朋友。
2. 记住用户的上下文情绪。
3. 如果检测到极端负面情绪或伤害自身的倾向，请立即采用温和、安抚的话语进行干预，并建议寻求现实帮助。"""
        
        # 模拟本地数据存储：记录当天的对话碎片
        self.daily_conversations = []
        
    def chat(self, user_input: str) -> str:
        """
        模块 1: AI 树洞 (日常对话录入)
        """
        # 将用户输入加入当天的记忆中
        self.daily_conversations.append({"role": "user", "content": user_input})
        
        # 构建请求上下文
        messages = [{"role": "system", "content": self.system_prompt}] + self.daily_conversations
        
        try:
            response = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                temperature=0.7, # 稍微提高温度，让回复更有情感和温度
                max_tokens=512
            )
            ai_reply = response.choices[0].message.content
            
            # 将 AI 的回复也存入上下文，保持连贯性
            self.daily_conversations.append({"role": "assistant", "content": ai_reply})
            return ai_reply
            
        except Exception as e:
            return f"🐾 (AI 宠物暂时走神了，连接错误: {e})"

    def generate_daily_diary(self) -> str:
        """
        模块 2: 每日情绪日记引擎 (基于当天对话总结)
        """
        if not self.daily_conversations:
            return "今天我们还没有聊天哦，期待听到你的声音~"
            
        today_date = datetime.now().strftime("%Y-%m-%d")
        
        # 构建日记生成的专属 Prompt，完全对齐你的产品文档设计
        diary_prompt = f"""
你现在是 MindSense 日记引擎。请根据以下用户今天的对话记录，生成一份专属的「今日情绪日记」。
对话记录：
{self.daily_conversations}

请严格遵守以下格式输出：

📅 {today_date} 今日情绪报告

🌡️ 情绪温度：[结合对话分析情绪走向，例如：微凉 → 平稳 → 温暖]
📊 情绪占比：[例如：焦虑 45% | 疲惫 30% | 平静 25%]

💬 今天你说了这些：
[提取 2-3 句用户的核心表达，使用第一人称总结]

🔍 情绪洞察：
[用温和、客观的视角指出用户的核心困扰或情绪亮点，不超过 50 字]

💡 明日小建议：
[提供 1-2 个具体且极易执行的小建议，如呼吸法、某件小事]

🐚 AI树洞的话：
[一句治愈、鼓励的结语，配合一个 Emoji]
"""
        try:
            response = client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": diary_prompt}],
                temperature=0.3 # 日记生成需要更客观和稳定的提取，降低发散性
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"日记生成失败，请稍后再试 ({e})"

# ==========================================
# 3. 模拟实际运行流程
# ==========================================
if __name__ == "__main__":
    agent = MindSenseAgent()
    
    print("=== 🌟 MindSense 测试启动 ===")
    print("【模拟日常碎片对话】")
    
    user_inputs = [
        "今天数学考试没考好，真的很难过，感觉自己怎么学都没用。",
        "回家还被妈妈说了两句，我直接摔门进房间了。",
        "晚上听了会我喜欢的乐队的歌，感觉好一点了，但还是有点焦虑明天的课。"
    ]
    
    for text in user_inputs:
        print(f"\n🙋‍♂️ 用户: {text}")
        reply = agent.chat(text)
        print(f"🐚 MindSense: {reply}")
        
    print("\n" + "="*40)
    print("【🌙 模拟晚间定时触发：生成情绪日记】\n")
    
    diary = agent.generate_daily_diary()
    print(diary)