<p align="center">
  <img src="static/flow.svg" width="104" alt="个人知识库标志">
</p>

<h1 align="center">个人知识库 · Personal Knowledge Base</h1>

<p align="center"><strong>忘了笔记标题，只记得大意？用自己的话提问，让 AI 帮你找回原文。</strong></p>

<p align="center">可本地部署的开源 AI 知识库，支持中文语义检索、知识问答、来源追溯和长期记忆。</p>

<p align="center">
  <a href="LICENSE"><img src="docs/images/license.svg" height="24" alt="MIT 许可证"></a>
  <img src="docs/images/python.svg" height="24" alt="Python 3.12 或 3.13">
  <img src="docs/images/plugins.svg" height="24" alt="四个内置插件">
</p>

<p align="center">
  <a href="#start">快速启动</a> · <a href="#example">试一条笔记</a> · <a href="#tools">插件中心</a> · <a href="#models">模型与 MCP</a> · <a href="#privacy">隐私与备份</a><br>
  <a href="#sponsor">赞助支持</a> · <a href="#community">加入交流群</a> · <a href="#services">定制需求与技术服务</a>
</p>

![电脑端智能对话与手机端笔记列表](docs/images/cover.png)

> “上次读书会为什么要缩短开场？帮我找出当时的反馈，列出下次要改的三件事。”

你可能记得有人提过「开场太长」，笔记里写的却是「讨论时间不足」。开启[语义检索](#models)后，**个人知识库** 可以按意思查找相关片段。接入模型后，AI 能结合几次活动的记录整理建议，并标出用到的笔记。你可以回到原文核对，再把下次的准备工作排进日程。

- **先用起来，再决定是否接入 AI**　不填模型密钥也能录入和搜索笔记、管理日程、记录收支。知识库、财务、日程和新媒体运营四个插件都随源码提供。
- **让 AI 读懂已有资料**　接入自己的本地模型或云端 API，结合笔记、长期记忆和对话历史提问。也可以通过 MCP 授权其他 AI 工具检索知识库。
- **资料保存在自己的电脑或服务器上**　通过浏览器从电脑和手机访问同一套服务。需要追溯内容时，可以查看历史版本、删除记录和操作审计。

<a id="start"></a>
## 快速启动

准备 Python 3.12 或 3.13，下载仓库源码，解压后在项目根目录打开终端。首次安装依赖需要网络。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 start.py
```

以后也可以双击 `run.bat` 启动。

**Linux / macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python start.py
```

按提示输入两次至少 12 位的密码。打开 [本机个人知识库](http://127.0.0.1:8000)，使用账号 `admin` 和刚输入的密码登录。输入密码时终端不会显示字符。按 `Ctrl+C` 停止服务。

启动器默认只监听本机，交互输入的密码只用于本次进程。需要长期运行时，可通过服务管理器配置以下环境变量。不要把密码写入仓库。

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `DA_LOGIN_USER` | 管理员账号，建议保持不变 | `admin` |
| `DA_LOGIN_PASSWORD` | 管理员密码 | 启动时交互输入 |
| `DA_DATA_DIR` | 独立、可写的私有数据目录 | 项目下的 `data/` |
| `DA_PORT` | 本机监听端口 | `8000` |

<a id="example"></a>
## 试一条笔记

1. 进入 **知识库 → 新建**，标题填写「春季读书会 · 试讲回顾」。
2. 输入「试讲时讨论时间不足。下次把开场缩短五分钟，多留时间给读者提问。」并保存。
3. 搜索「讨论时间」，打开结果核对原文。再试试按主题筛选，或打开「记忆星图」浏览笔记之间的联系。
4. 配好模型后，在智能对话里问「上次读书会试讲遇到了什么问题？请根据笔记回答，并列出来源。」检查回答引用的笔记，再把要做的事记入日程。

![按主题分组的个人笔记，含搜索、筛选和历史版本入口](static/guide/knowledge.png)

<a id="tools"></a>
## 插件中心

四个插件随源码提供。在「插件中心」按名称或功能搜索，点击开关即可启用或停用。关闭插件会保留已有数据。

| 插件 | 可以做什么 |
| --- | --- |
| 知识库 | 保存原文、分类检索、追溯来源、浏览记忆星图 |
| 财务 | 记录收入和支出、整理资产负债、查看还款安排 |
| 日程 | 按优先级安排任务、计时、记录每日总结和周月计划 |
| 新媒体运营 | 管理视频素材、辅助分发、查看账号和作品表现 |

![四个随源码提供的插件](static/guide/plugins.png)

新媒体运营默认关闭。浏览器扩展源码在 [app/media_bridge](app/media_bridge) 中。使用分发和数据同步时，需要登录相应平台并授权。上传和发布前请核对目标账号、内容及平台规则。第三方页面变化可能影响兼容性。

### 在手机上继续使用

通过可信私有网络或配置了 HTTPS 的反向代理，让手机浏览器访问同一台主机。手机上的 `127.0.0.1` 指向手机自身。请勿将未加保护的服务直接暴露到公网。

![移动网页中的对话、知识库和日程](docs/images/mobile.png)

这里展示的是响应式网页，示例数据为演示用途。手机访问需要运行服务的主机在线。当前开源版不包含原生手机应用或离线多端同步。

<a id="models"></a>
## 模型与 MCP

**在知识库里使用 AI**　打开「设置 → 推理模型」，选择本地模型或商业 API，填入兼容 OpenAI Chat Completions 的服务地址、模型名和所需密钥。保存后测试连通性。外部模型可能按用量计费。

**让其他 AI 工具检索知识库**　打开「设置 → 知识库共用 → 连接 AI」，按页面指引为每个可信客户端单独授权。配对信息应视为敏感凭据。全库授权可能包含个人资料、长期记忆和项目内容，请先核对范围。可在管理页查看记录并撤销授权。MCP 连接本身不提供模型订阅额度。

**可选的本地语义检索**　基础安装提供关键词搜索和哈希向量降级检索。需要语义检索时，在同一虚拟环境安装 `requirements-semantic.txt`，并在启动前准备好 `BAAI/bge-small-zh-v1.5` 的本机 Sentence Transformers 缓存。启动后在系统状态中核实嵌入后端。模型权重未随仓库分发。

<a id="privacy"></a>
## 隐私与备份

- 业务数据保存在部署主机的数据目录中。插件中心和赞助页均使用本地资源，无需连接商城或运营后台。
- 使用外部模型、联网搜索、语音识别、外部 AI 客户端和媒体平台时，相关内容可能发送给所选服务。请根据资料敏感程度选择功能。
- 数据目录可能包含知识原文、图片、财务数据库、模型密钥和登录会话。对目录和备份设置访问限制，不要将其上传到 GitHub 或放入公开静态目录。
- 迁移前停止服务，完整备份数据目录并验证可读性。在新的空目录恢复副本，使用相同账号和对应版本启动，逐项核对资料。网页导出仅覆盖部分内容。
- 在共用设备上用完后退出登录。更换管理员密码不会自动撤销已签发的会话。需要撤销全部会话时，登录后调用管理接口 `POST /api/logout-all`。

## 参与项目

遇到问题或有改进建议，欢迎提交 [GitHub Issue](https://github.com/dameng2026/personal-knowledge-base/issues)。请附上复现步骤、Python 版本和浏览器版本，并遮住截图中的账号、密钥和私人笔记。

每个测试脚本单独运行。以下示例使用已安装依赖的虚拟环境。

```bash
python tests/test_personal_plugins.py
python tests/test_sponsor.py
python tests/test_knowledge_intake.py
python tests/test_kb_add_integrity.py
python tests/test_ai_gate.py
```

<a id="sponsor"></a>
## 💖 赞助支持

如果这个项目帮你找回了重要的笔记，或是省下了整理资料的时间，欢迎通过支付宝或微信赞助，支持我继续维护项目、修复问题和完善教程。

**赞助完全自愿。** 四个内置插件均可免费使用。你也可以给仓库点一颗 Star、反馈问题，或分享自己的使用方法。

<p align="center">
  <a href="docs/contact/sponsor.png"><img src="docs/contact/sponsor.png" width="560" alt="支付宝和微信赞赏码"></a>
</p>

<a id="community"></a>
## 💬 加入交流群

欢迎来聊聊你怎么整理笔记、选用模型，或把知识库接入自己的 AI 工具。点击下方图片可查看原图。

<table>
  <tr><th>微信 · AI 交流</th><th>QQ · 共用交流群</th></tr>
  <tr>
    <td align="center"><a href="docs/contact/wechat-group.png"><img src="docs/contact/wechat-group.png" width="250" alt="微信 AI 交流群二维码"></a></td>
    <td align="center"><a href="docs/contact/qq-group.png"><img src="docs/contact/qq-group.png" width="204" alt="QQ 共用群「闲鱼自动运营交流」二维码"></a></td>
  </tr>
</table>

微信群二维码会定期失效。如果扫码进不了群，请添加微信 **`JiShu0724`**，备注「个人知识库进群」。QQ 群与其他项目共用，扫码时显示的群名为「闲鱼自动运营交流」。

<a id="services"></a>
## 🛠 定制需求与技术服务

如果你需要一对一协助，或想把知识库接入现有业务，可以通过微信联系我。

| 需求 | 可以一起做的事 |
| --- | --- |
| 部署与迁移 | 在个人电脑或服务器上搭建服务，协助迁移资料、验证备份和排查运行问题 |
| 模型与 MCP 接入 | 配置本地模型或云端 API，接入 AI 客户端，按使用场景梳理授权范围 |
| 功能定制 | 开发插件、适配现有业务系统，按工作流程定制资料导入、检索和整理功能 |

<p align="center">
  <a href="docs/contact/wechat.png"><img src="docs/contact/wechat.png" width="218" alt="大梦科技个人微信二维码"></a><br>
  <strong>微信号 <code>JiShu0724</code></strong> · 请备注「个人知识库定制」或「技术服务」
</p>

联系时请简单说明运行环境、当前遇到的问题和希望达到的效果。涉及付费服务时，双方先确认交付内容、周期和费用。请勿发送密码、API 密钥、完整数据库或未脱敏的个人资料。

## 开源许可

项目代码采用 [MIT 许可证](LICENSE)。新媒体浏览器扩展保留[原作者的许可声明](app/media_bridge/LICENSE)。赞助码、联系方式及第三方标志仅用于原有展示目的。
