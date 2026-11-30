# Persona Agent · QQ 聊天、B站浏览与长期记忆

一个可自定义人格的 AstrBot Agent 插件：在 QQ 聊天、浏览 B站，将有来源的记忆、兴趣和视频经历用于后续对话。

| 功能 | 重点 |
|---|---|
| **QQ 聊天** | 私聊、群聊、上下文与引用；按允许名单接入，可选主动聊天 |
| **刷 B站** | 首页推荐、关键词搜索、相关推荐、分享链接；抽帧与字幕分析，评论和点赞分别开关 |
| **长期记忆** | 整理与召回聊天信息，保留来源，区分私聊和群聊 |
| **兴趣发展** | 从视频与阅读形成兴趣，再搜索资料；在相关聊天中召回 |
| **自定义人格** | 性格关键词、口癖及情感含义、可选背景人设；记忆、模拟情绪、兴趣发展各自开关 |
| **日程与日记** | 可选日常安排、自选浏览时段、有来源的日记 |
| **用量与控制台** | 每日费用与 token 上限独立设置；配置向导、运行记录、视频记录与用量统计，无需填写 JSON |

## 安装

**已有 AstrBot：** 插件 → 安装插件（+）→ 从链接安装，粘贴：

```text
https://github.com/t9ouclwa/astrbot_plugin_persona_agent
```

安装后打开 **插件详情 → 可视化视图 → 控制台 → 配置向导**。依次设置人格、功能、模型、每日用量与 QQ 允许名单，再确认启用。也支持下载仓库 ZIP，从文件安装。[官方安装说明](https://docs.astrbot.app/use/plugin.html)

**环境要求：** AstrBot `>=4.29.4,<4.30`、Python 3.12；QQ 使用已连接的 OneBot v11；模型使用支持工具调用的 OpenAI Chat Completions 兼容提供方。开启 B站还需在 **AstrBot 所在环境** 安装 Node.js 24，使用图像模型；FFmpeg 可由 Python 依赖提供。

仓库链接可直接安装插件。新机器仍需先部署 AstrBot、QQ 接入端并配置自己的模型和账号；本仓库不提供整套环境的一键部署。首次安装为**空白人格、模拟模式、运行暂停、功能关闭**，不含任何现有角色设定或用户数据。

## 结构与数据流

```mermaid
flowchart LR
    QQ[QQ 私聊与群聊] <--> Chat[聊天与回复编排]
    Config[人格与功能配置] --> Chat
    Memory[长期记忆] <--> Chat
    Chat -->|话题与分享链接| Bili[B站浏览与视频分析]
    Bili -->|视频经历| Recall[经历召回]
    Bili --> Interest[兴趣与待查问题]
    Interest --> Search[搜索与阅读]
    Search --> Recall
    Recall -->|相关时使用| Chat
    Gate[模型调用入口<br/>权限与用量检查] <--> Chat
    Gate <--> Model[用户配置的模型]
```

图中功能按开关启用；相关经历可召回，主动分享还需开启主动聊天。完整图另含情绪、日程、评论、通知回复、存储与控制台连接。

**[完整结构图与模块说明](docs/PLUGIN_ARCHITECTURE.md)** · **[安装与配置详解](docs/PLUGIN_GUIDE.md)** · [模拟验证记录](docs/PLUGIN_VERIFICATION.json)

公开仓库包含插件源码、配置向导、控制台、依赖声明、打包脚本和模拟测试。不附带 AstrBot 本体、QQ 接入端、模型服务或账号凭据。运行数据保存在当前 AstrBot 的 `data/plugin_data/astrbot_plugin_persona_agent/`。

视频分析使用可获取的画面与字幕片段；评论提交成功不等于通知必然送达。费用按填写的模型价格统计，仅覆盖本插件管理的调用。其他边界见详细说明。

AGPL-3.0-or-later；保留 B站底层 MIT 组件及其他[第三方署名](THIRD_PARTY_NOTICES.md)。
