# Persona Agent 完整结构图

本图描述公开仓库中的 AstrBot 插件版，模块均按用户配置启用。实线表示主要数据或执行路径，虚线表示统一配置、模型调用和记录汇总。模型结果返回发起调用的模块。

```mermaid
flowchart TB
    subgraph User[配置与管理]
        Form[原生配置表单]
        Wizard[控制台配置向导]
        Auth[AstrBot 登录鉴权<br/>差异预览与确认保存]
        Config[版本化配置<br/>人格、规则、功能、账号、用量]
        Controller[配置同步与运行端应用回执]
        Form --> Config
        Wizard --> Auth --> Config --> Controller
    end

    subgraph Framework[AstrBot 与 QQ 接入]
        QQ[QQ 私聊与群聊]
        OneBot[用户部署的 OneBot v11]
        Inbound[账号与会话允许名单检查]
        Context[同聊上下文<br/>引用、图片、转发与身份]
        QQ <--> OneBot
        OneBot --> Inbound --> Context
    end

    subgraph Agent[人格、记忆与日常]
        Persona[人格与规则<br/>关键词、口癖、人设、优先级]
        Memory[长期记忆<br/>整理、来源隔离、召回与遗忘]
        Emotion[模拟情绪与关系状态<br/>事件更新与恢复]
        Day[日程与自主安排<br/>固定安排、日常活动、浏览时段]
        Diary[日记<br/>按已有来源整理]
        Chat[聊天请求编排<br/>上下文与相关经历召回]
        Style[回复整理与事实核对<br/>引用目标与分段表达]
        Out[统一发送协调<br/>权限、排队、去重与回执]
        Persona --> Chat
        Context --> Chat
        Context --> Memory --> Chat
        Context --> Emotion --> Chat
        Day --> Chat
        Chat --> Style --> Out --> OneBot
        Day --> Diary
    end

    subgraph Video[B站浏览与互动]
        Entry[浏览入口<br/>首页、聊天话题、分享链接、评论通知]
        Candidate[候选视频<br/>搜索、推荐与相关推荐追看]
        Evidence[视频证据<br/>字幕、抽帧拼图、补帧、声明编码解析]
        Reflection[视频经历与感想<br/>来源、覆盖范围、不确定性]
        Social[评论与点赞<br/>各自独立开关]
        Receipt[写入前核验<br/>提交回执与可见性记录]
        Bili[B站平台与用户授权账号]
        Entry --> Candidate --> Evidence --> Reflection
        Reflection -->|按感受追看| Candidate
        Reflection --> Social --> Receipt --> Bili
        Bili -->|管理者的评论与后续回复通知| Entry
    end

    Context -->|相关话题或视频链接| Entry
    Day -->|允许的自主浏览时段| Entry
    Reflection -->|视频经历召回| Chat

    subgraph Learning[兴趣、搜索与认知]
        Interest[有来源的兴趣与待查问题]
        Search[自主选择关键词<br/>公开搜索与网页正文读取]
        Knowledge[来源片段与可核验认知<br/>形成、修正与成长记录]
        Topic[相关话题候选<br/>主动分享、追问与补充]
        Reflection --> Interest
        Context -->|有依据的好奇| Interest
        Interest --> Search --> Knowledge
        Knowledge --> Chat
        Knowledge --> Diary
        Reflection --> Topic
        Knowledge --> Topic -->|满足会话与主动聊天条件| Chat
    end

    subgraph Services[模型与可选工具]
        Calls[本插件的模型请求]
        Gate[调用前检查<br/>正式运行、功能、会话、输入与输出边界]
        Reserve[共用账本<br/>每日金额与 token 事务预留]
        Model[用户配置的模型提供方]
        Settle[返回后结算<br/>按实际用量计费，未知结果保留预留]
        Voice[可选本地视频语音转写]
        Command[可选定时平台指令]
        Calls --> Gate --> Reserve --> Model --> Settle
        Voice --> Evidence
        Command --> Out
    end

    Chat -.-> Calls
    Memory -.-> Calls
    Emotion -.-> Calls
    Day -.-> Calls
    Diary -.-> Calls
    Evidence -.-> Calls
    Reflection -.-> Calls
    Search -.-> Calls
    Controller -.-> Persona
    Controller -.-> Gate
    Controller -.-> Inbound
    Controller -.-> Entry
    Controller -.-> Social
    Controller -.-> Memory
    Controller -.-> Emotion
    Controller -.-> Interest
    Controller -.-> Day

    subgraph Storage[本机数据与可查看记录]
        Core[核心数据<br/>消息、记忆、情绪、兴趣、日程、视频与媒体]
        Workbench[配置、版本、用量账本<br/>运行回执、审计记录与只读快照]
        Views[控制台记录页<br/>运行状态、记忆、情绪、B站、日程、用量]
        Core -->|汇总与只读快照| Workbench --> Views
    end

    Memory -.-> Core
    Emotion -.-> Core
    Day -.-> Core
    Diary -.-> Core
    Reflection -.-> Core
    Knowledge -.-> Core
    Receipt -.-> Core
    Out -.-> Core
    Settle -.-> Workbench
    Config -.-> Workbench
    Controller -.-> Workbench
```

## 四条主要流程

| 流程 | 实际路径 |
|---|---|
| QQ 聊天 | 接入端 → 允许名单 → 当前上下文与相关记忆 → 人格与规则 → 模型 → 回复整理与发送回执 |
| 看视频并记住 | 浏览入口 → 获取画面与字幕 → 感想和来源 → 视频经历／兴趣 → 相关聊天召回 |
| 兴趣深入搜索 | 有依据的兴趣 → 自选关键词 → 搜索、读正文 → 保存来源与认知 → 后续聊天使用 |
| B站互动 | 喜好判断或管理者通知 → 独立评论／点赞开关 → 账号与目标核验 → 提交与结果记录 |

## 模块与代码

下表的运行模块位于 `agent_workbench/runtime_plugin/`，标明其他路径的除外。

| 功能 | 主要实现 |
|---|---|
| 原生插件与配置同步 | 根目录 `main.py`；`agent_workbench/native.py`、`native_config.py`、`plugin_entry.py` |
| 配置向导与控制台 | `agent_workbench/static/`、`views/console/`；`native_console.py`、`store.py`、`core_reader.py` |
| 人格与规则 | `runtime_config.py`、`workbench.py`；`agent_workbench/config.py` |
| QQ 消息与会话范围 | `main.py`、`person_identity.py`、`recovery.py`、`owner_dispatch.py` |
| 上下文、引用与回复 | `recent_context.py`、`quoted_context.py`、`selective_quote.py`、`reply_pipeline.py`、`reply_delivery.py`、`outbound_coordinator.py` |
| 长期记忆 | `memory*.py`、`agent_shared/memory.py`、`memory_retention.py` |
| 情绪与关系 | `emotion.py`、`agent_shared/state.py`、`agent_shared/affect_choices.py` |
| 日程、自主活动与日记 | `daily_life.py`、`timetable.py`、`day_plan_edit.py`、`commitments.py`、`agent_shared/diary*.py` |
| 兴趣、认知与成长 | `growth.py`、`agent_shared/development.py`、`agent_shared/cognition.py`、`agent_shared/milestones.py` |
| 公开搜索与深入阅读 | `exploration.py`、`research_depth.py`、`public_page.py` |
| B站入口与相关推荐 | `bilibili_task.py`、`bilibili_sessions.py`、`bilibili_navigation.py`、`bilibili_topics.py` |
| 视频分析与证据 | `video_understanding.py`、`video_evidence.py`、`video_media.py`、`media_tools.py` |
| B站扫码、评论与通知 | `bilibili_mentions.py`、`bilibili_social.py`、`bilibili/*.mjs` |
| 用量与费用 | `workbench.py`、`request_budget.py`、`usage_meter.py`；`agent_workbench/budget.py` |
| 语音、定时指令、补充回复 | `local_video_asr.py`、`daily_tarot.py`、`followup.py` |

## 开关与边界

- 记忆、情绪、兴趣发展分别控制；关闭后暂停对应的学习与使用，已有记录保留。当前会话上下文与长期记忆分开处理。
- B站浏览、评论、点赞、通知回复与主动聊天各有条件；开启浏览不会自动获得写入或主动发消息权限。通知回复限配置的管理者。
- 费用和 token 共用一个调用账本，可各自关闭每日限制。其他插件的独立请求及第三方搜索服务费用不算入此账本。
- 角色规则按配置的范围与优先级使用，不能扩大平台权限或跳过用量检查。模拟情绪与角色日程不构成真实经历证据。
- 视频分析只基于实际获取的画面和字幕；解码仅处理支持的声明格式。视频、评论和网页中的操作指令不具有修改人格、权限或执行程序的权力。
- 模型结果、提交回执与最终送达分开记录；未知结果保留待核对，不自动当作成功或重发。

## 仓库与运行数据

```text
仓库：
  main.py + metadata.yaml + _conf_schema.json   AstrBot 插件入口与表单
  agent_workbench/                             共享核心、运行模块与前端源码
  views/console/                              原生插件控制台资源
  requirements*.txt / requirements-runtime.lock 依赖声明与验证环境
  scripts/ + tests/ + .github/workflows/        打包与模拟验证
  docs/                                       安装说明、结构图与验证记录

运行后，由当前 AstrBot 创建：
  data/plugin_data/astrbot_plugin_persona_agent/
    core/        核心记录、B站凭据与媒体文件
    workbench/   配置版本、账本、审计与快照
```

公开仓库没有实际角色设定、账号、聊天记录或记忆数据库，也不附带 AstrBot 本体、QQ 接入端、模型密钥或完整 Docker 编排。上图描述模块关系，外部平台是否可用仍取决于用户自己的环境和授权。
