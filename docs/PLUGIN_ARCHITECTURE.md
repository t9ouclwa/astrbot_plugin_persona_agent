# Persona Agent 完整结构图

本图描述公开仓库中的 AstrBot 插件版，按输入、思考与记忆、行动分为三层。模块按用户配置启用；右侧曲线表示新消息与新经历回流，核心下方单列兴趣、搜索与聊天召回的关系。

![Persona Agent 功能与记忆流程](assets/persona-agent-architecture.png)

[放大查看 PDF](assets/persona-agent-architecture.pdf) · [下载可编辑 SVG](assets/persona-agent-architecture.svg)

[记忆关联、B站兴趣与用量控制的小图、模拟情绪说明及控制台截图](PLUGIN_FLOWS.md)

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
