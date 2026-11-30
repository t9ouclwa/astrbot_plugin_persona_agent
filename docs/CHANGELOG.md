# 更新记录

## 0.4.1

- 按 AstrBot 插件规范，将 11 个运行模块的日志统一改为 `from astrbot.api import logger`，覆盖模块变量、异常分支内联调用和动态日志级别，保留原有日志内容与级别。
- 增加安装包日志规范检查，并用替身验证用量写入失败、上下文超限等日志分支。
- 本次不修改人格、记忆、情绪、B站行为、用量预算或账号数据。

官方规范见 [AstrBot 插件开发文档](https://github.com/AstrBotDevs/AstrBot/blob/master/docs/zh/dev/star/plugin.md)。
