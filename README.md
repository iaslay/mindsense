# MindSense — 隐式 PHQ-9 心理陪伴系统

MindSense 是一个基于大语言模型的 AI 心理陪伴系统。它通过自然对话隐式评估用户的心理健康状况（PHQ-9 抑郁量表），同时构建用户画像，以朋友式的温暖语气提供陪伴。

## 核心架构

```
用户输入
  │
  ├─→ 风险检测（SAFETY_CLASSIFIER）
  │      判断是否有自伤/轻生等紧急风险
  │
  ├─→ PHQ-9 隐式抽取（EXTRACTOR_SYSTEM）
  │      从对话中推断 9 个维度的评分与证据
  │
  ├─→ 策略引擎（STRATEGY_AGENT_SYSTEM）← 完整用户画像
  │      │  决定：deepen（深入）| shift（跳转）| free_chat（自由聊天）
  │      │  输出：方向提示（direction）
  │      │
  │      └─→ 朋友模型（FRIEND_SYSTEM）← 轻量用户画像
  │              生成共情回复（带或不带方向提示）
  │
  └─→ 用户画像 Agent（PROFILE_EXTRACTOR_SYSTEM）[后台异步]
          每 N 轮在后台更新用户画像并持久化
```

**核心设计原则**：朋友模型完全不知道 PHQ-9 量表的存在，策略引擎负责幕后把控量表维度，两者职责分离。

## 文件结构

```
.
├── app.py                  # 主入口，多 Agent 编排逻辑
├── web_server.py           # Web 服务入口，提供 API 并托管前端
├── prompts.py              # 所有 System Prompt 集中存放
├── profile_store.py        # 用户画像存储、合并、渲染
├── session_store.py        # 持续会话存储：对话历史、量表进度、策略状态
├── phq9.py                 # PHQ-9 常量与评分计算
├── utils.py                # 通用工具（JSON 安全解析）
├── static/                 # Web 前端页面、样式与交互脚本
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── profiles/               # 用户画像持久化目录（自动生成）
│   └── {user_id}.json
├── sessions/               # 持续会话持久化目录（自动生成）
│   └── {user_id}.json
├── requirements.txt        # Python 依赖
└── README.md               # 本文件
```

## 快速开始

### 环境要求

- Python 3.10+
- 火山引擎 Ark API Key

### 安装依赖

```bash
pip install -r requirements.txt
```

如只运行命令行版本，核心依赖是 `volcengine-python-sdk`；Web 界面还需要 `fastapi` 和 `uvicorn`。

### 配置环境变量

```bash
export ARK_API_KEY="your_api_key_here"
export ARK_BASE_URL="https://ark.cn-beijing.volces.com/api/v3"
export MODEL_NAME="deepseek-v3-2-251201"
```

### 运行命令行版本

```bash
python app.py [user_id]
```

`user_id` 可选，不传则交互式询问，默认为 `default`。

### 运行 Web 版本

```bash
uvicorn web_server:app --reload --host 127.0.0.1 --port 8000
```

启动后访问：

```text
http://127.0.0.1:8000/
```

Web 界面提供：

- 聊天窗口
- PHQ-9 当前估计概览
- 今日情绪日记生成
- 用户画像查看
- 调试信息开关
- 清空当前持续会话（对话历史与量表进度），保留用户画像

### Web API 简介

| 接口 | 功能 |
|---|---|
| `GET /api/health` | 服务健康检查 |
| `POST /api/session` | 创建或加载用户持续会话，返回历史对话和 PHQ-9 当前估计 |
| `POST /api/chat` | 发送聊天消息并返回 AI 回复 |
| `GET /api/report?user_id=...` | 获取 PHQ-9 当前估计 |
| `POST /api/diary` | 生成今日情绪日记 |
| `GET /api/profile?user_id=...` | 获取当前用户画像 |
| `POST /api/session/reset` | 清空当前用户的持续会话文件与内存状态，不删除画像文件 |

### 交互命令

| 命令 | 功能 |
|---|---|
| `quit` | 退出程序 |
| `report` | 显示当前 PHQ-9 总分、严重程度与证据片段 |
| `diary` | 基于对话历史生成今日情绪日记 |
| `profile` | 查看当前用户完整画像 JSON |

## 多 Agent 详解

### 1. 朋友模型（FRIEND_SYSTEM）

`prompts.py` 第 1-10 行

最核心的对话模型。它完全不知道 PHQ-9 量表的存在，只以朋友身份与用户交流。

- **语气**：温暖、具体、真诚，不超过 80 字
- **原则**：不要每轮都提问；可以先回应感受再顺势聊一句
- **方向提示**：如果 system prompt 末尾有 `## Suggested direction`，可参考但要用自己的语气自然表达

朋友模型只接收**轻量画像**（基础信息 + 性格特征），不接收具体事件、压力源等，避免提前"剧透"用户信息造成聊天割裂。

### 2. 策略引擎（STRATEGY_AGENT_SYSTEM）

`prompts.py` 第 12-54 行

幕后的大脑，负责把控 PHQ-9 各维度的信息收集。

**输出格式**：

```json
{
  "action": "deepen|shift|free_chat",
  "target": "qX",
  "reason": "判断理由",
  "direction": "给朋友模型的聊天方向建议"
}
```

**三种行动**：
- **deepen**（深入）：当前维度还能获取更多细节，围绕当前话题继续聊
- **shift**（跳转）：当前维度信息足够，自然转入另一个信息不足的维度
- **free_chat**（自由聊天）：已有足够维度信息，或用户情绪需要共情安抚

策略引擎接收**完整画像**（含近期事件、压力源等），用于判断跳转方向。

### 3. PHQ-9 隐式抽取器（EXTRACTOR_SYSTEM）

`prompts.py` 第 56-83 行

从最近对话中推断 9 个维度的评分（0-3 或 unknown）与证据片段。

**9 个维度**：

| 维度 | 含义 |
|---|---|
| q1 | 兴趣/乐趣丧失 |
| q2 | 情绪低落 |
| q3 | 睡眠问题 |
| q4 | 疲劳乏力 |
| q5 | 食欲/体重变化 |
| q6 | 自我评价低 |
| q7 | 注意力困难 |
| q8 | 动作迟缓或坐立不安 |
| q9 | 自伤或消极念头 |

**评分含义**：0=几乎没有，1=有几天，2=超过一半时间，3=几乎每天

### 4. 用户画像 Agent（PROFILE_EXTRACTOR_SYSTEM）

`prompts.py` 第 129-163 行

在后台异步运行，每 N 轮（默认 2 轮）更新一次用户画像。

**4 大类画像维度**：

| 类别 | 字段 |
|---|---|
| demographics（人口学） | nickname、age_range、gender、occupation |
| personality（性格） | introversion、expression_style、preferred_response |
| life_context（生活背景） | family、social、current_events |
| psychological（心理特征） | long_term_mood、pressure_sources、coping_styles、interests |

**合并规则**：
- **叶子字段**（value + confidence + evidence）：新值 confidence ≥ 旧值才覆盖，否则保留旧值
- **列表字段**（items）：按 value 去重，confidence < 0.4 丢弃，最多保留 8 条按 confidence 降序

### 5. 安全分类器（SAFETY_CLASSIFIER）

`prompts.py` 第 85-88 行

判断用户是否有明确自伤/轻生意图。输出 `high / medium / low` 三级风险。高风险时直接返回安抚话术，跳过后续所有 Agent。

### 6. 日记引擎（DIARY_SYSTEM）

`prompts.py` 第 96-127 行

根据对话历史生成格式化的"今日情绪日记"，包含情绪温度、情绪占比、核心表达、洞察、建议、结语。

## 主流程（main_dialogue）

见 [app.py 第 188-245 行](app.py#L188-L245)

```
1. 用户输入追加到 history
2. 风险检测（SAFETY_CLASSIFIER）
   ├─ high → 返回安抚话术，跳过后续
   └─ medium/low → 继续
3. PHQ-9 隐式抽取（EXTRACTOR_SYSTEM）
   → 合并评分到 state.phq9_scores
4. 读取画像快照
   → 策略引擎用完整画像，朋友模型用轻量画像
5. 策略引擎决策（decide_strategy）
   → 输出 action + direction
6. 朋友模型生成回复（FRIEND_SYSTEM）
   ├─ deepen/shift → 注入 direction 提示
   └─ free_chat → 无 direction，自由发挥
7. 追加回复到 history
8. 触发后台画像更新（每 2 轮一次）
```

## 用户画像持久化

画像按 user_id 存储在 `profiles/{user_id}.json` 文件中。

- **启动时**：自动加载已有画像，不存在则创建空画像
- **运行时**：后台线程异步更新，不阻塞主对话
- **写入**：原子写（.tmp + os.replace），避免并发写出半文件
- **合并**：失败时保留旧画像，绝不丢失已有数据

## 持续会话持久化

会话按 user_id 存储在 `sessions/{user_id}.json` 文件中。

会话文件包含：

- 对话历史 `history`
- PHQ-9 已确认评分与证据
- 已触达维度与上次策略目标
- 最近策略历史
- 短答计数与用户轮次计数

行为：

- **启动时**：自动加载已有持续会话；不存在则从空会话开始
- **每轮成功回复后**：原子写入会话文件
- **高风险回复**：用户消息和安全回复都会保存到历史中
- **reset 时**：删除该用户会话文件并清空内存会话，但保留画像文件
- **Web 前端**：只保存 `user_id` 到 localStorage，历史对话从后端会话文件加载

## 配置项

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `ARK_API_KEY` | （需设置） | 火山引擎 API Key |
| `ARK_BASE_URL` | `https://ark.cn-beijing.volces.com/api/v3` | API 端点 |
| `MODEL_NAME` | `deepseek-v3-2-251201` | 模型名称 |

> 注意：程序不会再内置默认 API Key。如果未设置 `ARK_API_KEY`，真正调用模型时会报错，请不要把密钥写入前端或提交到仓库。

## 隐私与免责声明

- MindSense 只用于陪伴与自我觉察，不是医学诊断，不能替代专业心理咨询或医疗服务。
- 如果出现明确自伤、轻生或即时危险，请立即联系身边可信任的人或当地紧急求助渠道。
- `profiles/*.json` 会保存用户画像，`sessions/*.json` 会保存对话历史、PHQ-9 估计和策略状态，均可能包含敏感心理信息；建议仅本地运行，并避免提交到 Git。
- Web 前端只在浏览器 `localStorage` 保存 `user_id`，不保存完整画像和对话内容。
- 后端会在本地持久化会话；如果需要删除当前用户对话历史和量表进度，请使用 Web 页面中的 reset 或删除对应的 `sessions/{user_id}.json`。
- 建议将 `profiles/` 和 `sessions/` 加入 `.gitignore`，避免敏感数据提交到仓库。

## 扩展指南

### 新增 Agent

1. 在 [prompts.py](prompts.py) 中定义 System Prompt 常量
2. 在 [app.py](app.py) 中导入并编写调用函数
3. 在 `main_dialogue` 流程中插入新步骤

### 修改画像字段

1. 更新 [profile_store.py](profile_store.py) 中的 `_LEAF_FIELDS` / `_LIST_FIELDS`
2. 同步更新 `PROFILE_EXTRACTOR_SYSTEM` 的 schema 说明
3. 更新 `render_profile_for_prompt` 和 `render_profile_for_friend` 的渲染逻辑

## 技术栈

- **LLM API**：火山引擎 Ark SDK（兼容 OpenAI 协议）
- **模型**：DeepSeek-v3-2-251201
- **并发**：Python `threading`（标准库）
- **持久化**：本地 JSON 文件
