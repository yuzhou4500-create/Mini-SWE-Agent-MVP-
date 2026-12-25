# Mini SWE Agent v2 · Yuzhou Agent

这是一个初学者练习 Agent 开发的项目。v2 在最初的文件工具 Agent 基础上加入 MCP 工具协议、桌面与 Web 界面、低预算聊天，以及独立的上下文管理器。Python 包版本为 0.2.0，对应本仓库的 v2 迭代。

## 功能

- 通过 MCP stdio 动态发现与调用文件工具，使用受限工作区校验路径。
- 提供独立桌面窗口、Web 界面、多会话与 SSE 操作进度。
- 日常聊天使用独立提示词，默认上下文预算 2,048 tokens，回复上限 384 tokens。
- 工具模式每次请求重新组装上下文，约 70% 的窗口用量触发旧问答压缩，通常预留约 20% 给输出。
- SQLite 保存完整问答、工具结果、偏好和结构化任务进度。长工具结果以预览和引用进入上下文，可以按需搜索或分页读取。
- 桌面整理先生成计划，经用户确认后执行，支持冲突处理和撤销。
- 支持本地 Ollama 和百炼的 OpenAI 兼容接口。

## 启动

使用 Python 3.10 或更新版本。桌面启动器面向 Windows，服务端和界面使用 Python 标准库。

```powershell
git clone https://github.com/yuzhou4500-create/Mini-SWE-Agent-MVP-.git
cd "Mini-SWE-Agent-MVP-/Mini Swe Agent 1"

# 指定允许 Agent 操作的目录
$env:YUZHOU_SAFE_ROOT = "D:\AgentWorkspace"
New-Item -ItemType Directory -Path $env:YUZHOU_SAFE_ROOT -Force

python -m yuzhou_agent serve --port 8000
```

在浏览器打开 http://127.0.0.1:8000。

### 本地模型

启动 Ollama 后，拉取默认模型。

```powershell
ollama pull qwen3.5:4b-q8_0
```

也可以在界面的模型设置中填写已安装的其他模型名，或在启动前配置环境变量。

```powershell
$env:OLLAMA_MODEL = "你的本地模型名称"
$env:OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
$env:OLLAMA_CONTEXT_BUDGET = "8192"
```

本机另行训练的模型可以通过相同方式使用。模型文件需要自行提供。

### 云端模型

```powershell
$env:DASHSCOPE_API_KEY = "填写你自己的密钥"
$env:DASHSCOPE_MODEL = "qwen4-max"
```

启动服务后，在界面中切换到云端。可用模型以你的服务账户为准。

### Windows 桌面窗口

```powershell
python -m yuzhou_agent desktop

# 可选，构建本机启动器
python packaging/build_desktop.py
```

启动器位于 `dist/Yuzhou Agent.exe`，构建过程会创建桌面快捷方式。

## 上下文与持久化

工具模式使用固定提示词、当前任务、最近问答、历史摘要与相关偏好组装上下文。压缩摘要采用本地字段提取与截取，Token 数采用估算值。已有旧轮次依然保存在 SQLite。

默认数据库位于 `%LOCALAPPDATA%/YuzhouAgent/context.sqlite3`，终端与 Python 调用默认使用 `cli-context.sqlite3`。可以通过 `YUZHOU_DESKTOP_DATA_DIR` 或 `YUZHOU_CONTEXT_DB` 指定位置。清空或删除会话也会移除对应存档。

任务状态可用于了解中断前的进度。恢复会话后，需要结合当前文件状态确认后续操作。

工具模式提供 `search_session_memory` 和 `read_tool_result` 两个本地记忆工具。偏好通过 `/api/memory/preferences` 保存，完整接口说明见项目内的 `Readme.txt`。

## 测试

```powershell
python -m unittest discover -s tests -v
```

打包测试检查本机生成的 exe，运行完整测试前先执行 `python packaging/build_desktop.py --no-shortcut`。路径安全测试中的 `outside_link` 需要指向工作区以外的测试目录。建议通过 `YUZHOU_SAFE_ROOT` 指定独立测试目录，以免测试文件混入日常工作区。

## 项目结构

- `Mini Swe Agent 1/yuzhou_agent/` 包含 Agent、MCP、桌面管家、上下文管理器和界面。
- `Mini Swe Agent 1/tests/` 包含沙箱、MCP、API、桌面流程和上下文持久化测试。
- `Mini Swe Agent 1/packaging/` 包含 Windows 启动器构建脚本。
- 项目根部的 `agent.py`、`tools.py` 等文件保留旧入口兼容。

完整操作与记忆接口说明见 `Mini Swe Agent 1/Readme.txt`。
