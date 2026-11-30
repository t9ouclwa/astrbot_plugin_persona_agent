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

![Persona Agent 功能与记忆流程](docs/assets/persona-agent-architecture.png)

[查看 PDF](docs/assets/persona-agent-architecture.pdf) · [可编辑 SVG](docs/assets/persona-agent-architecture.svg)

图中功能按开关启用；相关经历可召回，主动分享还需开启主动聊天。详细模块与执行边界见下方说明。

**[完整结构图与模块说明](docs/PLUGIN_ARCHITECTURE.md)** · **[安装与配置详解](docs/PLUGIN_GUIDE.md)** · [模拟验证记录](docs/PLUGIN_VERIFICATION.json)

## 功能逻辑

**私聊与群聊如何记住同一个人**

同一个 QQ 用户使用统一身份关联记忆，每条记忆仍保留人物归属、来源会话、来源群和日期。私聊来源默认只在原私聊召回；群聊中的个人记忆按 QQ 归属，群约定限定原群。低风险偏好共享有单独开关与筛选。

![私聊与群聊的身份关联、来源保存与相关召回](docs/assets/flow-memory.png)

<details>
<summary>B站兴趣怎样变成搜索，再用于聊天</summary>

视频的画面与字幕片段形成有来源的经历。开启兴趣发展后，可以围绕问题继续搜索和阅读；在聊天话题或视频引用匹配时召回。主动分享还需开启主动聊天，并满足触发条件。

![视频经历、兴趣、后续搜索与聊天召回](docs/assets/flow-bilibili.png)

</details>

<details>
<summary>费用与 token 限制怎样共同生效</summary>

两种每日上限可以分别关闭；同时开启时，两个条件都满足才放行。模型调用前预留，返回后按报告用量结算；未知结果保留预留并标记未确认。

![每日费用和 token 的检查、预留与结算](docs/assets/flow-budget.png)

</details>

[查看三张完整流程图、可编辑 SVG / PDF 和实现说明](docs/PLUGIN_FLOWS.md)

## 控制台预览

截图来自独立模拟实例：人格、账号和聊天记录为空，部分功能和额度仅用于展示，并非首次安装默认值。金额和 token 数字是演示配置；未调用真实模型或发送平台消息。点击图片查看原图。

| 人格设置：关键词与可选背景 | 记忆、情绪、兴趣：独立开关 |
|---|---|
| ![控制台人格配置向导](docs/assets/console-persona.jpg) | ![控制台长期记忆、模拟情绪与兴趣设置](docs/assets/console-memory.jpg) |

<details>
<summary>查看 B站设置与费用 / token 限制</summary>

**B站与搜索**：浏览开关、抽帧密度、相关推荐；评论和点赞分别控制。

![控制台 B站与视频理解设置](docs/assets/console-bilibili.jpg)

**模型与用量**：选择本机模型，分别设置每日费用、每日 token 上限和重置时区。

![控制台模型连接与每日用量限制](docs/assets/console-budget.jpg)

</details>

公开仓库包含插件源码、配置向导、控制台、依赖声明、打包脚本和模拟测试。不附带 AstrBot 本体、QQ 接入端、模型服务或账号凭据。运行数据保存在当前 AstrBot 的 `data/plugin_data/astrbot_plugin_persona_agent/`。

视频分析使用可获取的画面与字幕片段；评论提交成功不等于通知必然送达。费用按填写的模型价格统计，仅覆盖本插件管理的调用。其他边界见详细说明。

AGPL-3.0-or-later；保留 B站底层 MIT 组件及其他[第三方署名](THIRD_PARTY_NOTICES.md)。
