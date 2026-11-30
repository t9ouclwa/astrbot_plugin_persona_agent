# 功能流程与控制台界面

三张小图分别解释记忆、视频兴趣和用量控制。图中均为现有逻辑，功能按配置启用；截图来自独立模拟实例，不含实际角色、账号、对话或记忆数据。

## 私聊与群聊的记忆关联

![私聊与群聊的身份关联与记忆召回](assets/flow-memory.png)

[可编辑 SVG](assets/flow-memory.svg) · [PDF](assets/flow-memory.pdf)

统一的是人物身份与记忆管理：同一机器人账号下，用户 QQ 是人物键，昵称是观察到的别名。每条记忆保留真实发言者、消息、来源会话、来源群和日期。召回前仍检查人物归属、可见范围及当前话题。

| 来源 | 当前实现的使用范围 |
|---|---|
| 私聊来源的个人记忆 | 默认限定原私聊及原发言者，不自动用于群聊 |
| 群聊来源的个人记忆 | 按同一用户 QQ 归属；在群聊中按当前发送者筛选，私聊召回另检查其来源群是否在核验过的可见群中 |
| 群约定 | 保留在原群范围 |
| 可共享的低风险偏好 | 后续整理需开启独立开关，并通过偏好主题、来源、保密意愿等筛选；原私聊提出保密后，相关共享标记回退为私聊范围 |

新事实按同一主体和字段更新有效记录；检索结合话题、日期、置信度与记忆强度。控制台的长期记忆开关控制整理和召回；有限的当前会话上下文另行处理。

低风险偏好共享开关控制后续整理，关闭它不会批量改写已经保存的条目的可见范围。长期记忆总开关关闭后，暂停长期记忆的整理与召回，已有条目保留。

实现入口：[人物识别](../agent_workbench/runtime_plugin/person_identity.py)、[记忆保存与召回](../agent_workbench/runtime_plugin/memory.py)、[可见范围](../agent_workbench/runtime_plugin/agent_shared/memory.py)、[会话内筛选](../agent_workbench/runtime_plugin/main.py)。

## 视频兴趣、深入搜索与聊天

![视频经历如何形成兴趣，再回到聊天](assets/flow-bilibili.png)

[可编辑 SVG](assets/flow-bilibili.svg) · [PDF](assets/flow-bilibili.pdf)

1. 从推荐、搜索、分享链接、评论通知等入口取得视频。
2. 获取可用的画面、字幕等片段，分段理解作者主张、正例、反例和不确定内容，必要时进一步补看。
3. 保存视频标题、链接、片段证据、理解范围和感想。
4. 允许兴趣发展和对应搜索功能时，围绕兴趣或疑问继续搜索，保存关键词、来源和阅读片段。
5. 当前话题或视频引用匹配时，将相关经历提供给聊天；是否自然提起由上下文和生成结果决定。

这条路径支持来源回溯，不保证每条视频都产生兴趣、每次阅读都形成长期看法，或每次聊天都会提到。主动聊天、B站评论、点赞和管理者通知回复各有独立开关与执行条件；平台提交回执与最终可见、通知送达分别记录。

实现入口：[视频理解](../agent_workbench/runtime_plugin/video_understanding.py)、[视频任务](../agent_workbench/runtime_plugin/bilibili_task.py)、[聊天召回](../agent_workbench/runtime_plugin/bilibili_recall.py)、[话题引入](../agent_workbench/runtime_plugin/bilibili_topics.py)、[深入阅读](../agent_workbench/runtime_plugin/research_depth.py)。

## 每日费用与 token 限制

![费用与 token 的调用前检查和返回后结算](assets/flow-budget.png)

[可编辑 SVG](assets/flow-budget.svg) · [PDF](assets/flow-budget.pdf)

- 费用和 token 限制各自开关；两者都开启时同时检查。
- 发起请求前，按输入与输出边界事务预留，并发调用使用同一份账本。
- 返回有效用量时，按请求开始时的模型价格结算；缓存输入包含在输入中，不重复累加 token。
- 结果或用量未知时保留预留，并显示未确认；确认没有发出请求才释放相应预留。
- 关闭每日上限继续统计；按配置时区归账，跨日结果归请求开始日期。

统计只覆盖本插件管理的模型请求；其他插件和第三方搜索服务的独立费用另计。费用统计依赖用户正确填写模型价格。

实现入口：[事务预算控制](../agent_workbench/budget.py)、[账本与统计](../agent_workbench/store.py)、[运行端用量记录](../agent_workbench/runtime_plugin/usage_meter.py)。

## 控制台截图

下列为真实界面在独立模拟实例中的截图。角色资料、账号和消息均为空；为了展示开关和表单，部分功能已选中，费用 2 元、token 50,000 为演示配置。首次安装仍为空白人格、模拟模式、运行暂停、功能关闭、费用额度为零。

### 人格设置

![性格关键词与可选背景人设](assets/console-persona.jpg)

### 记忆、情绪与兴趣

![长期记忆、模拟情绪和兴趣发展独立开关](assets/console-memory.jpg)

### B站与搜索

![B站功能、抽帧、相关推荐和独立互动开关](assets/console-bilibili.jpg)

### 模型与用量

![模型连接、每日费用和 token 限制](assets/console-budget.jpg)

安装与启用步骤见 [配置说明](PLUGIN_GUIDE.md)，完整模块关系见 [结构图](PLUGIN_ARCHITECTURE.md)。
