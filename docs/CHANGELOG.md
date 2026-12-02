# 更新记录

## 0.4.2

- 记忆、情绪、视频经历、引用、群聊查看提示和当前时间统一使用 AstrBot 的 `extra_user_content_parts` 与 `TextPart.mark_as_temp()`，仅参与本轮请求，不持久化为聊天。
- 不再删除、替换历史助手消息、工具调用或群聊查看记录。发送回执以独立临时资料提供，仍按真实回执判断是否发送成功。
- 系统提示词只追加稳定的部署人格；保留 AstrBot 原始前缀，不反复剥离和重建。费用控制保留已保留消息的原文，仅在发送副本中省略较早的完整轮次。
- 增加安装包静态扫描、AstrBot 真实序列化、完整请求钩子链及跨插件内容隔离等 7 项模拟回归检查。

接入方式见 [AstrBot 官方请求事件文档](https://docs.astrbot.app/dev/star/guides/listen-message-event.html)。

## 0.4.1

- 按 AstrBot 插件规范，将 11 个运行模块的日志统一改为 `from astrbot.api import logger`，覆盖模块变量、异常分支内联调用和动态日志级别，保留原有日志内容与级别。
- 增加安装包日志规范检查，并用替身验证用量写入失败、上下文超限等日志分支。
- 本次不修改人格、记忆、情绪、B站行为、用量预算或账号数据。

官方规范见 [AstrBot 插件开发文档](https://github.com/AstrBotDevs/AstrBot/blob/master/docs/zh/dev/star/plugin.md)。
