# 第三方来源与许可证

本项目整体以 AGPL-3.0-or-later 发布；下列第三方组件保留各自的版权声明与许可证。项目源码不包含任何角色实例、人设、聊天记录、登录资料或生产镜像。

| 组件 | 实际用途与处理 | 来源 / 版本 | 许可证 |
| --- | --- | --- | --- |
| AstrBot | 作为外部运行框架安装，不将框架源码伪装为自有实现 | [AstrBot 4.29.4](https://github.com/AstrBotDevs/AstrBot/tree/v4.29.4) | [AGPL-3.0](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/LICENSE)；PyPI 标注 AGPL-3.0-or-later |
| dsh-fish | `runtime_plugin/bilibili/reference/lib/bili.js`、`qr.js` 为带本地修改的接口与二维码代码；`local-qr.mjs` 基于其扫码实现改编。修改包括读写隔离、账号确认、完整字幕、通知与媒体接口适配 | [mochi-fish/dsh-fish](https://github.com/mochi-fish/dsh-fish)，基线提交 `dd64302222c2724dbf5c35b3773945b7121fa13d`；实际源码指纹见 PORT_MANIFEST | MIT；原文在 `reference/LICENSE` |
| dsh-bili-whale | 评论请求、签名、通知验证与回执设计参考；本项目另实现统一配置门禁、收发校验、未知结果处理和预算 | [Alterssss/dsh-bili-whale](https://github.com/Alterssss/dsh-bili-whale/tree/f1847ff9e1eca4fc27edadd41847fb3d9e6ec668) | MIT；原文在 `reference/WHALE_LICENSE` |
| remove_blank_lines | `output_sanitizer.py` 文字清理函数，由原插件代码改编 | ahuai，原插件附带 MIT 声明 | 原文在 `runtime_plugin/OUTPUT_SANITIZER_LICENSE` |
| Node.js、FFmpeg、Pillow、OpenAI SDK 等 | 部署依赖；版本见 pyproject、依赖锁和镜像摘要。FFmpeg 由可选 `imageio-ffmpeg` wheel 提供，分发时同时遵守该二进制自身许可证 | 对应官方发行包 | 保留各包附带声明，不改为本项目自有代码 |

SurfCore 只作为导航流程的参考，没有将其整个项目作为内置插件打包。NapCat 等 QQ 接入端需要部署者自行安装、登录并连接；项目不包含其程序包、账号、登录态或现成连接配置。

`docs/PORT_MANIFEST.json` 记录迁入前后源码摘要和新增文件摘要，便于追溯改编范围。源码本身包括此前逐步开发的主插件逻辑，已移除原实例标识、固定人设、日常安排、主题种子和模型绑定。公开第三方代码里的作者署名和许可证不会被去除。

## 文档结构图

结构图为本项目绘制，布局与检查流程使用 [FigGenie](https://github.com/Sleepy-Avacado/FigGenie-paper-diagram-skill)；未复制示例论文中的图形内容。SVG 和 PDF 内嵌字体子集：Noto Sans SC 使用 SIL OFL 1.1；本次实际嵌入的 Arimo 字体文件元数据标注 Apache-2.0。相应版权与许可证全文保存在 [字体说明](docs/assets/FONT-LICENSE.md)。
