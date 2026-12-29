Yuzhou Agent v0.4.0 — AI 智能桌面管家
====================================

基于 MCP（Model Context Protocol，JSON-RPC 2.0 stdio）协议封装的本地文件与 AI 智能桌面管家 Agent（支持 Web 前后端分离与原生 Windows 桌面端）。

桌面端使用方式：
- 双击桌面快捷方式或解压包根目录的 Yuzhou Agent.exe。模型选择、密钥和听写详见《使用说明.txt》。
- 重新打包桌面启动器与图标：python packaging\build_desktop.py
- 桌面端日志路径：%LOCALAPPDATA%\YuzhouAgent\desktop.log

联网搜索与 Mini Context Engine v2：
- 点击输入框下方的「联网搜索」后输入公开关键词并发送。也可直接输入「联网搜索 Python sqlite3 官方文档」或「/search Python sqlite3」。每次仅针对当前消息，工具和日常聊天模式都支持。再次点击按钮可取消前缀。
- 搜索使用 DuckDuckGo（HTML / Lite），仅提交搜索词，最多 240 字，不自动提交本地文件、偏好或历史。请勿输入敏感信息。无单独搜索密钥。网络不可达、限流或验证页面会提示失败。
- 搜索摘要使用当前选择的模型。若选择云端，将按现有配置把查询和网页摘要发给云端模型。模型不可用时直接展示来源。只使用搜索结果摘要，点击链接可核对原文。搜索回合不能调用文件操作工具。
- 内置引擎位于 yuzhou_agent/mini_context。首次打开自动在原 SQLite 库建立索引并补录成功问答。工具与日常聊天、不同会话分别检索。失败或中断的回复不写入引擎。搜索原文链接保存在会话记录中，检索使用模型摘要。
- 索引和问答同库提交、同库清除，数据库为本机明文。原有手动偏好、文件权限及工具结果分页保留。/api/health 显示引擎和搜索服务名称。

上下文与记忆：
- 工具模式逐步重算 Token 预算。工作区上下文接近模型窗口的 70% 时，旧轮次压缩为任务、结论及进度摘要。SQLite 保留完整问答和工具结果。Token 由本地估算，工具模式通常预留约 20% 给输出。
- 大工具结果以统计、预览及引用进入上下文。工具模式可以使用 search_session_memory 搜索当前会话，或以 read_tool_result 分页查看完整结果。大型桌面整理清单超过预算时，现有本地规则会处理完整清单。
- 桌面/Web 的默认数据库为 %LOCALAPPDATA%\YuzhouAgent\context.sqlite3。可以通过 YUZHOU_DESKTOP_DATA_DIR 或 YUZHOU_CONTEXT_DB 指定位置。终端与 Python 调用默认使用同目录下的 cli-context.sqlite3。会话重启后可继续，清空和删除会话同时删除该会话的存档。
- 本地接口 GET /api/sessions/{id}/memory?query=关键词 按词搜索当前会话。可加 mode=chat 搜索日常聊天。使用 ref 和 offset 参数可分段查看工具原文，使用 turn_id、role 和 offset 可读取问答原文。
- 通过 POST /api/memory/preferences 保存偏好，请求体为 {"key":"文件命名","value":"请使用日期前缀"}。使用同名 key 和空字符串 value 可移除。GET /api/memory/preferences 查看已保存偏好。只有匹配当前任务的偏好会加入工具模式的上下文。

AI 智能桌面管家使用方式：
1. 点击顶栏「桌面管家」，先确认授权访问真实桌面（或指定模拟桌面目录用于测试）。
2. 默认仅发送文件元数据给模型；如需读取少量文本摘录辅助分类，请手动勾选对应开关。
3. 可在主对话框直接输入自然语言指令：
   - 帮我整理一下桌面。
   - 把学习资料和开发项目分开。
   - 只整理桌面上的 PDF 文件。
   - 找出与 AI Agent 开发相关的文件。
   - 撤销上一次桌面整理。
4. 所有整理操作遵循 Plan-Execute 模式：未点击「确认执行整理」前不会移动任何文件，执行后支持实时进度、整理报告与一键撤销。
5. 权限与操作日志持久化位于：%LOCALAPPDATA%\YuzhouAgent\（可通过 YUZHOU_DESKTOP_DATA_DIR 覆盖）。

命令行使用方式（在项目根目录下）：
- 启动独立桌面窗口：python -m yuzhou_agent desktop
- 启动 Web 服务与简约界面：python -m yuzhou_agent serve --port 8000
- 终端交互模式：python -m yuzhou_agent cli
- 独立 MCP stdio 服务端：python -m yuzhou_agent mcp
- 查看 MCP 动态发现的工具清单：python -m yuzhou_agent tools
- 运行自动化测试：python -m unittest discover -s tests -v
