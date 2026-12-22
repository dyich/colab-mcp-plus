# Colab MCP Plus

[![Compatibility](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml/badge.svg)](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml)
[Apache 2.0](LICENSE)

[English](#install-once) · **[中文安装与使用](#中文快速开始)** · [Client setup](#configure-your-client) · [Try it](#try-it) · [Troubleshooting](#troubleshooting)

Open a Google Colab notebook in your browser, approve the connection, then ask your AI assistant to read, edit and run cells. A new session opens the standard Colab notebook creation page. You can also reopen a saved notebook or choose a temporary Scratchpad.

用 AI 助手新建、编辑和运行 Colab 笔记本。默认打开普通笔记本，可在 Colab 中保存到 Google Drive，下次凭链接继续编辑。[直接查看中文教程 →](#中文快速开始)

**Project origin.** [dyich](https://github.com/dyich) independently maintains Colab MCP Plus, an unofficial MCP server for Google Colab. It is based on [googlecolab/colab-mcp at b9ab389](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1) under the [Apache License 2.0](LICENSE). This project is independent of Google and has no Google endorsement.

**Modifications.** The Colab MCP Plus maintainers revised this README, packaging, dependencies, browser pairing, notebook selection, tool discovery and tests. The original copyright and attribution notices are retained. [Review the changes](ISSUES.md)

| Client | Setup | Test coverage |
| --- | --- | --- |
| Codex | [TOML](#codex) | Simulated MCP client |
| Claude Code | [CLI](#claude-code) | Simulated MCP client |
| Antigravity | [JSON](#antigravity) | Simulated MCP client |
| Claude Desktop | [Local JSON](#claude-desktop) | Experimental configuration, no desktop app test |

## Install once

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Git](https://git-scm.com/downloads) on the computer running the client and browser. Run `uv --version` and `git --version` in a terminal to check both. Sign in to your preferred Google account in the default browser.

**Choose one installation method.** All clients on this computer can launch the same executable. [uv isolates the dependencies](https://docs.astral.sh/uv/concepts/tools/) and precompiles them during installation. Starting the installed command skips the Git download and dependency resolution. The Python you select here runs the local MCP server. Colab runs notebook cells in the [selected runtime](https://research.google.com/colaboratory/faq.html).

### Option A · Let uv select Python

```sh
uv tool install --python 3.13 --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

uv looks for Python 3.13 and can download it if needed. You can install directly from GitHub without cloning the repository or downloading a wheel.

### Option B · Use your own Python

The [package](pyproject.toml) requires Python 3.11 or later. CI covers 3.11 and 3.13. [`--python` accepts an executable path](https://docs.astral.sh/uv/concepts/python-versions/). The commands below disable automatic Python downloads. The first install still needs internet access for the package and its dependencies.

**Windows · PowerShell.** Replace the example path with your own. For Anaconda, activate your preferred environment and run `python -c "import sys; print(sys.executable)"` to find it.

```powershell
uv tool install --python "D:\Anaconda\python.exe" --no-python-downloads --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

**macOS and Linux · Terminal.** This uses the interpreter resolved by `python3`. You can also supply its absolute path.

```sh
uv tool install --python "$(python3 -c 'import sys; print(sys.executable)')" --no-python-downloads --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

### Find the executable

Run the block for your OS. It prints the executable path and the help text. Save that path for the client setup. `uv tool list` shows the installed version.

Use `colab-mcp-plus --version` to check the version and Python executable. The compatibility alias `colab-mcp` may conflict with an upstream installation. Point your client at the full `colab-mcp-plus` path if both are installed.

**Windows · PowerShell**

```powershell
$exe = (Join-Path (uv tool dir --bin) 'colab-mcp-plus.exe').Replace('\', '/')
$exe
& $exe --help
```

**macOS and Linux · Terminal**

```sh
exe="$(uv tool dir --bin)/colab-mcp-plus"
echo "$exe"
"$exe" --help
```

## Configure your client

Use the section for your client. When `colab-mcp-plus` is on the client's `PATH`, the short command works. For desktop apps, use the [full path printed above](#find-the-executable) in `command`. Example paths vary by account.

| OS | Example value for `command` |
| --- | --- |
| Windows | `C:/Users/alex/.local/bin/colab-mcp-plus.exe` |
| macOS | `/Users/alex/.local/bin/colab-mcp-plus` |
| Linux | `/home/alex/.local/bin/colab-mcp-plus` |

Keep existing servers. If upgrading from `uvx`, replace the old Colab command, clear the Git arguments and keep one entry. Completely quit and reopen the client after saving.

### Codex

**Desktop app.** Add a new MCP server, choose **STDIO**, name it `colab_plus` and enter the full executable path in **Command**. Leave arguments and environment variables empty. Save and restart. Choose one setup method per server.

**Configuration file.** Add or update this section in `~/.codex/config.toml` (Windows `%USERPROFILE%\.codex\config.toml`). In the CLI, run `/mcp` to check the server. [Codex MCP guide](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.colab_plus]
command = "colab-mcp-plus"
args = []
startup_timeout_sec = 30
tool_timeout_sec = 300
```

If you used the desktop app, keep your existing server name. The optional `tool_timeout_sec = 300` allows extra time for slow reads and edits. [Long-running cells](#long-running-cells) started by ID can report progress within a 60-second client timeout.

### Claude Code

Run these commands in a terminal for a new user-level entry. If needed, replace the last argument of the first command with the quoted full path. For an existing entry, check its scope with `claude mcp get colab_plus` before changing it. In a new session, check `/mcp`. [Claude Code MCP guide](https://code.claude.com/docs/en/mcp)

```sh
claude mcp add --transport stdio --scope user colab_plus -- colab-mcp-plus
claude mcp get colab_plus
```

### Antigravity

- **IDE** — Open **… → MCP Servers → Manage MCP Servers → View raw config**.
- **App** — Open **Customizations → Installed → MCP Servers → Copy Config File Path**, then open that file.

Merge the [JSON below](#json-configuration) into `mcp_config.json`. Restart the server or refresh the list. [Antigravity MCP guide](https://antigravity.google/docs/mcp/)

### Claude Desktop

**Experimental.** Use the [local MCP configuration](https://modelcontextprotocol.io/docs/develop/connect-local-servers) on the computer running Claude Desktop. Merge the [JSON below](#json-configuration) into the file for your OS and set `command` to the full executable path.

- Windows — `%APPDATA%\Claude\claude_desktop_config.json`
- macOS — `~/Library/Application Support/Claude/claude_desktop_config.json`

Fully quit and reopen Claude Desktop. In a chat, check **+ → Connectors** for `colab_plus`. [Claude Desktop help](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

### JSON configuration

For Antigravity or Claude Desktop, the complete file for a first server looks like this. If `mcpServers` exists, add only the `colab_plus` entry inside it. Use forward slashes in Windows paths.

```json
{
  "mcpServers": {
    "colab_plus": {
      "command": "colab-mcp-plus",
      "args": []
    }
  }
}
```

## Try it

Start with a disposable notebook. Send this message to your assistant.

> Use Colab to create one normal notebook with session name `report`. Wait for me to approve the connection before editing. Keep using this session for every step.

1. In Colab, confirm the account, rename the notebook and approve the **MCP Connect** prompt. Keep the tab open. Signing in can interrupt pairing. If the prompt is missing, use the recovery steps below.
2. Ask the assistant to call `colab_status(session="report")`. An initial `connected=false` is expected while approval is pending. Wait for `phase=ready`.
3. Ask it to add a code cell containing `print(6 * 7)`, run that cell by ID and show the output. Connect the Colab compute runtime if prompted. Expect `42`.
4. Save in Colab and wait for the saved indicator. Look for a `/drive/` URL, then reopen the file from Google Drive and check the cell. **`ready` confirms the browser connection only.** Google controls [notebook storage](https://research.google.com/colaboratory/faq.html).
5. Ask the assistant to call `disconnect_colab(session="report")`. Stop the compute runtime separately in Colab if you are finished with it.

### Open a saved notebook or recover a missing prompt

If Colab created a notebook but the pairing prompt disappeared, keep the pending `report` session. Take the saved Colab link, remove everything from `#` onward, and keep only the clean `/drive/FILE_ID` URL. Ask the assistant to make this **MCP tool call** with the actual file ID. Do not run it in a terminal or notebook.

```text
open_colab_browser_connection(session="report", notebook_url="https://colab.research.google.com/drive/FILE_ID")
```

If no file was created, first make one at [colab.new](https://colab.new/) in the intended account and save it. To switch away from an already connected notebook, disconnect first or choose another session name.

> **Privacy** — Never share the pairing token or the `#…` fragment. Only approve a tab you trust. An agent can edit the notebook and run code with access to data available to its runtime. Review the code before execution and remove sensitive data from reports and logs.

### Choose a notebook

| Goal | Ask the assistant to call |
| --- | --- |
| Start a normal notebook | `open_colab_browser_connection(session="report")` |
| Start a temporary Scratchpad | `open_colab_browser_connection(session="draft", mode="scratchpad")` |
| Resume a Drive file | `open_colab_browser_connection(session="resume", notebook_url="https://colab.research.google.com/drive/FILE_ID")` |
| Check a session | `colab_status(session="report")` |
| Release the local connection | `disconnect_colab(session="report")` |

- Use `mode` or `notebook_url` separately. `new` is the default for a fresh session. Colab HTTPS links can point to `/drive/…` or `/github/owner/repo/blob/main/file.ipynb`. GitHub paths support encoded spaces, parentheses and plus signs. The bridge keeps a numeric `authuser` and, for Drive links, a valid `resourcekey`. Treat this key as private.
- Use the same `session` on every call for a notebook. The default is `default`. Repeating an open request reuses a pending or connected session. For another file, choose a new name. Each server process supports up to eight sessions. Restarting it clears the session list. Use the saved URL to resume.
- `wait_seconds` defaults to `0`. The server gives the browser launcher up to 0.2 seconds before reporting progress. You can request up to 120 seconds of pairing wait. A timeout leaves the listener open.
- Session names accept 1–48 ASCII letters, digits, underscores or hyphens. The server rejects invalid arguments before opening a browser or sending a cell operation.

### Long-running cells

Run by `cellId` to follow a long job. For example, ask your assistant to make these MCP calls, replacing `CELL_ID` with the ID from `get_cells`.

1. Call `run_code_cell(session="report", cellId="CELL_ID")` once. A quick run returns its result directly. After 50 seconds, an unfinished run returns `running` or `queued` with available output.
2. While either state persists, call `cell_status(session="report", cellId="CELL_ID", wait_seconds=45)`. Omit `wait_seconds` for an immediate check. The wait accepts 0–1,800 seconds and ends early when a tracked run completes. Allow up to 5 extra seconds for output reads. A slow read can leave the progress report without output.
3. Check the result for `finished` or `error`. If you get `unknown` or `not_run`, inspect the tab before retrying. A browser-started cell with no output can look unstarted. The bridge infers state from its own requests, outputs and Colab's execution number.

`rejected` means Colab declined the bridge's last run request. Check the tab before retrying. The bridge tracks the execution number and a SHA-256 digest of the output. Once either changes, `cell_status` uses the notebook's current state and output. A browser run that reproduces both values can go undetected.

Keep the tab and server open. Repeating a run by ID within the same session while it is active returns progress. A client timeout or cancellation does not stop the cell. Use the Colab tab to interrupt it. After a disconnect or restart, tracking may be lost. Use `colab_status` for tracked IDs and `cell_status` to inspect a cell.

A slow tool-list refresh keeps the last known tools and running cells available while the bridge retries. Initial discovery still has a 60-second limit. Colab can reuse the error codes `-32000` and `-32001`. A reply from the tab with one of those codes is reported as a Colab error. A transport disconnect or local timeout leaves the outcome uncertain.

Both `run_code_cell` and `execute_cell` accept `timeout` to change the initial wait by ID. The server option `--call-timeout` (default 240 seconds) applies to ordinary reads, edits and legacy runs by `cellIndex`. Index-based runs support a per-call timeout but have no progress tracking or duplicate protection. Both timeout options accept 1–86,400 whole seconds. Pairing has a separate wait.

### Output and images

A completed run returns about 20,000 characters of text at most, keeping the newest output. The budget includes JSON escaping and per-output fields. Long streams keep their `outputs` list, with a trailing error and its `ename` in a separate item. Large results may omit rich formats such as HTML. Use the notebook for the complete output. On tabs that support reading outputs, `cell_status` summarizes the latest 4,000 characters and three images. Older tabs can return the bounded result from memory.

PNG and JPEG figures are separate MCP image blocks, up to 10 per regular result and 5,000,000 base64 characters per image. SVG and interactive plots are not converted. The 64 MiB WebSocket limit applies **before** summarization or local cell selection. Reduce displayed output or save large results in the runtime.

### Tool compatibility

The client can list all 12 tools before pairing. Check `colab_status` for the operations the paired Colab tab offers.

| Tools | Purpose |
| --- | --- |
| `open_colab_browser_connection`, `colab_status`, `disconnect_colab` | Start, inspect or close a session |
| `get_cells`, `add_code_cell`, `add_text_cell`, `update_cell` | Read, insert or replace cells. Updating replaces the entire cell content. |
| `run_code_cell`, `execute_cell` | Run by `cellId`. On compatible frontends, `execute_cell` also accepts a zero-based `cellIndex`. Supply one identifier. |
| `cell_status` | Inspect a cell by ID, optionally waiting for a tracked run to finish. |
| `move_cell`, `delete_cell` | Move or remove a cell by ID |

To read cells 1 through 3, call `get_cells(session="report", cellIndexStart=1, cellIndexEnd=3)`. Bounds are zero-based and inclusive. Either bound can be omitted. A range returns `cells`, `cellIndexStart` and `totalCells`. The bridge selects the range from the tab's full list. Omit both bounds to keep the tab's original response.

Omit `cellIndex` or pass `-1` to append a code or Markdown cell. When Colab requires an index, the bridge reads `get_cells` first. If it cannot determine the position, no edit is sent. An explicit zero-based index skips the lookup. For `move_cell`, `-1` selects the last existing position.

Choose GPUs and manage runtimes in Colab. The bridge does not allocate hardware, keep runtimes alive or provide direct file transfers. See [upstream issues and workarounds](ISSUES.md).

## Troubleshooting

| Symptom or phase | What to do |
| --- | --- |
| Client cannot find the server | Run the [executable check](#find-the-executable), paste the full path into `command`, clear stale `uvx` arguments and restart the client. |
| `idle` | The server is responding. Open a notebook or check the session name. |
| `opening` or `launch_failed` | Check the default browser. Run the client, server and browser on the same machine and network environment. WSL, containers and SSH can separate them. |
| `waiting_for_browser` | Approve the prompt in Colab. If it disappeared, [pair the saved file](#open-a-saved-notebook-or-recover-a-missing-prompt). |
| `handshaking` or `loading_tools` | Allow the tab to finish loading. An empty tool list is retried for up to 60 seconds before the connection is released. |
| `ready` but code will not run | Check the browser's available tools, cell ID and compute runtime connection. |
| `handshake_failed` or `disconnected` | Try reconnecting in the tab. If you opened a saved link and closed the tab, explicitly open the same session to relaunch it. For a new notebook, use its saved Drive link. |
| An edit or run timed out | Inspect the notebook before retrying. The action may already have completed. |

### Update the installed command

Quit clients using this installation. To update an unpinned [uv tool](https://docs.astral.sh/uv/concepts/tools/#upgrading-tools) installed from GitHub, run the following command and restart the clients.

```sh
uv tool upgrade colab-mcp-plus --reinstall --compile-bytecode
```

To change the Python path, repeat the chosen install command with `--reinstall` after `uv tool install`. To pin a reviewed revision, append `@<full-commit-sha>` to the Git URL and substitute the commit hash. Update the pin explicitly when changing revisions.

### Uninstall

Remove the `colab_plus` entry from each client that uses it. For the user-level Claude Code entry above, run `claude mcp remove colab_plus --scope user`. Quit those clients and uninstall the shared tool.

```sh
uv tool uninstall colab-mcp-plus
```

Saved notebooks remain in Google Drive.

---

## 中文快速开始

[安装](#安装一次) · [配置客户端](#配置客户端) · [新建与保存](#新建与保存) · [继续编辑](#继续编辑已有笔记本) · [排查问题](#常见问题) · [更新与卸载](#更新与卸载) · [English](#install-once)

Colab MCP Plus 由 [dyich](https://github.com/dyich) 独立维护，基于 [googlecolab/colab-mcp 的 b9ab389 版本](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1) 开发，沿用 [Apache License 2.0](LICENSE) 并保留原有版权和署名。本项目未经 Google 官方背书。维护者改写了本说明，调整了打包方式、依赖、浏览器配对、笔记本选择、工具发现和测试。

助手可以在你确认连接后读取、编辑和运行笔记本单元格。新会话默认打开普通笔记本，需要临时草稿时才选择 Scratchpad。

**验证范围**　自动化测试模拟了 Codex、Claude Code 和 Antigravity 的协议请求以及 Colab 标签页。Claude Desktop 提供试用配置。测试没有启动这四个客户端，也没有登录 Google 账号验证云端保存。

### 安装一次

在运行客户端和浏览器的电脑上安装 [uv](https://docs.astral.sh/uv/getting-started/installation/) 和 [Git](https://git-scm.com/downloads)。打开终端，分别运行 `uv --version` 和 `git --version`，两条命令都应显示版本号。用默认浏览器登录准备保存笔记本的 Google 账号。

**下面两种方式任选一种。** 同一台电脑上的多个客户端可以共用一次安装。首次安装需要联网下载项目和依赖，之后客户端直接启动本地程序，无需每次访问 GitHub。无需手动下载 ZIP 或 `.whl` 文件。

#### 方式一　让 uv 选择 Python

在 Windows PowerShell、macOS 或 Linux 终端执行这一行。

```sh
uv tool install --python 3.13 --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

uv 会查找 Python 3.13，找不到时可以自动下载。无需预先安装 Anaconda。

#### 方式二　指定自己的 Python

[本项目](pyproject.toml) 要求 Python 3.11 及以上，自动化测试覆盖 3.11 和 3.13。`--python` 可以指定解释器路径，`--no-python-downloads` 禁止 uv 额外下载 Python。uv 使用选定的解释器创建[独立环境](https://docs.astral.sh/uv/concepts/tools/)，依赖装在该环境里。请保留原解释器。

**Windows PowerShell**　如果使用 Anaconda，先激活想用的环境，再执行 `python -c "import sys; print(sys.executable)"`。用输出的路径替换示例中的 `D:\Anaconda\python.exe`。

```powershell
uv tool install --python "D:\Anaconda\python.exe" --no-python-downloads --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

**macOS 和 Linux**　下面的命令会使用当前 `python3` 对应的解释器。也可以把 `--python` 后面引号里的内容换成解释器的完整路径。

```sh
uv tool install --python "$(python3 -c 'import sys; print(sys.executable)')" --no-python-downloads --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
```

本地 Python 负责启动 MCP。笔记本代码在 Colab 选定的运行时执行，使用云端运行时时，本地的 Anaconda 包不会自动出现在云端。

#### 查找启动程序

按系统执行下面一组命令。第一项输出是启动程序的完整路径，接下来应显示帮助信息。记下这个路径，配置客户端时会用到。运行 `uv tool list` 可查看已安装的版本。

运行 `colab-mcp-plus --version` 可同时核对版本和 Python 路径。为兼容旧配置保留了 `colab-mcp` 别名。如果也安装过上游同名命令，请给客户端填写 `colab-mcp-plus` 的完整路径。

**Windows PowerShell**

```powershell
$exe = (Join-Path (uv tool dir --bin) 'colab-mcp-plus.exe').Replace('\', '/')
$exe
& $exe --help
```

**macOS 和 Linux**

```sh
exe="$(uv tool dir --bin)/colab-mcp-plus"
echo "$exe"
"$exe" --help
```

### 配置客户端

只配置你使用的客户端。终端能找到 `colab-mcp-plus` 时可以直接用命令名。桌面应用建议在 `command` 中填写上一步输出的完整路径。下表给出的是示例，请按实际路径填写。

| 系统 | 启动程序路径示例 |
| --- | --- |
| Windows | `C:/Users/alex/.local/bin/colab-mcp-plus.exe` |
| macOS | `/Users/alex/.local/bin/colab-mcp-plus` |
| Linux | `/home/alex/.local/bin/colab-mcp-plus` |

保留其他 MCP 服务。已经配置过旧版时，替换原来的 `uvx` 命令，清空旧的 Git 参数，避免重复注册。保存配置后完全退出并重启客户端。

#### 配置 Codex

**桌面应用**　在 MCP 列表中添加新服务，选择 **STDIO**，名称填 `colab_plus`，命令填上面查到的启动程序完整路径。参数和环境变量留空。保存并重启。两种配置方式选一种即可。

**配置文件**　打开 `~/.codex/config.toml`。Windows 可按 `Win + R`，输入 `notepad "%USERPROFILE%\.codex\config.toml"`。添加或更新下列配置。使用 Codex CLI 时可输入 `/mcp` 查看状态。[官方说明](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.colab_plus]
command = "colab-mcp-plus"
args = []
startup_timeout_sec = 30
tool_timeout_sec = 300
```

通过桌面应用添加服务后，也可以在上面的配置文件中找到已有服务，保留原服务名。示例中的 `tool_timeout_sec = 300` 是可选配置，给较慢的读取和编辑操作留出余量。按 ID [运行耗时较长的单元格](#运行耗时较长的单元格)时，客户端超时设为 60 秒也能分次查看进度。

#### 配置 Claude Code

首次添加用户级配置时，在终端执行下列命令。若命令名无法启动，把第一行末尾的 `colab-mcp-plus` 换成带引号的完整路径。已有同名服务时，先用第二行查看原配置的作用范围。重新打开会话后输入 `/mcp` 检查。[官方说明](https://code.claude.com/docs/en/mcp)

```sh
claude mcp add --transport stdio --scope user colab_plus -- colab-mcp-plus
claude mcp get colab_plus
```

#### 配置 Antigravity

- **IDE** 打开 **… → MCP Servers → Manage MCP Servers → View raw config**。
- **App** 打开 **Customizations → Installed → MCP Servers → Copy Config File Path**，再打开复制路径所指的文件。

把[下方 JSON](#通用-json-配置) 合并到 `mcp_config.json`，保存后刷新列表或重启该服务。[官方说明](https://antigravity.google/docs/mcp/)

#### 配置 Claude Desktop

**试用配置，尚未在桌面端实测。** 打开对应的[本地 MCP 配置文件](https://modelcontextprotocol.io/docs/develop/connect-local-servers)，按下方示例配置，建议把 `command` 换成完整路径。

- Windows 使用 `%APPDATA%\Claude\claude_desktop_config.json`。
- macOS 使用 `~/Library/Application Support/Claude/claude_desktop_config.json`。

完全退出并重新打开 Claude Desktop，在聊天输入框旁点击 **+ → Connectors**，检查是否能看到 `colab_plus`。[桌面端帮助](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

#### 通用 JSON 配置

Antigravity 和 Claude Desktop 分别使用各自的配置文件，可以共用下面的写法。如果文件中已经有 `mcpServers`，只把 `colab_plus` 这一项加到已有对象里。Windows 路径可使用正斜杠 `/`。

```json
{
  "mcpServers": {
    "colab_plus": {
      "command": "colab-mcp-plus",
      "args": []
    }
  }
}
```

### 新建与保存

建议先用空白笔记本试一次。配置好客户端后，直接对助手说下面这句话。

> 用 Colab 新建一个普通笔记本，会话名为 `report`。先打开一次，等我确认连接后再编辑。接下来的操作都用同一个会话。

1. 在 Colab 里确认 Google 账号，给笔记本改名，核对 MCP 配对请求后点击 **Connect**，保持标签页打开。若没有配对框，按[下节](#继续编辑已有笔记本)操作。
2. 让助手调用 `colab_status(session="report")`。默认不等待用户点击，刚打开时出现 `connected=false` 很常见。等到 `phase=ready` 再编辑。
3. 告诉助手「在 report 中添加一个代码单元格，写入 `print(6 * 7)`，按单元格 ID 运行并告诉我输出」。如有提示，另行连接 Colab 计算运行时。预期结果是 `42`。
4. 在 Colab 中保存，等待页面显示已保存，检查网址是否含有 `/drive/`。再从 Google Drive 打开这份文件，确认刚才的代码还在。**`ready` 只表示浏览器已连接。** [文件的创建和保存由 Colab 管理](https://research.google.com/colaboratory/faq.html)。
5. 完成后可让助手调用 `disconnect_colab(session="report")` 断开本地连接。如果还要停止计算资源，请在 Colab 中单独管理运行时。

### 继续编辑已有笔记本

如果新文件已保存，但跳转后没有出现配对框，沿用等待中的 `report` 会话。复制 Colab 网址，去掉 `#` 和它后面的所有内容。将下面的 `FILE_ID` 换成实际文件 ID，请助手执行这次 **MCP 工具调用**。这段示例无需粘贴到终端或代码单元格。

```text
open_colab_browser_connection(session="report", notebook_url="https://colab.research.google.com/drive/FILE_ID")
```

如果登录跳转后没有创建文件，可先用 [colab.new](https://colab.new/) 新建并保存，再按上面的方法连接。下次重启客户端后，也可以用保存好的链接继续编辑。

> **隐私提醒**　请勿分享配对令牌或包含 `#…` 的完整链接。配对后助手能编辑笔记本，运行的代码可以访问该运行时能读取的数据。确认标签页和待运行的代码，分享日志前请删去敏感信息。

| 想做的事 | 给助手的提示 |
| --- | --- |
| 新建另一份普通笔记本 | 换一个会话名，例如 `open_colab_browser_connection(session="report2")`。 |
| 只要临时草稿 | 调用 `open_colab_browser_connection(session="draft", mode="scratchpad")`。 |
| 切换文件 | 使用新会话名，或先断开旧会话。传入 `notebook_url` 时省略 `mode`。 |
| 确认连接到哪个会话 | 调用 `colab_status(session="report")`，核对当前标签页后再编辑。 |

同一会话名会复用正在等待或已连接的会话。默认名称为 `default`，每个服务进程最多同时保留 8 个会话。服务重启后会话列表会清空。工具参数 `wait_seconds` 可设为 0 到 120 秒，默认 0 秒。等待超时后仍可在浏览器中确认。

会话名可含 1 至 48 个英文字母、数字、下划线或短横线。服务会先校验参数，再打开浏览器或操作单元格。已有的 Colab 链接可使用 `/drive/…` 或 `/github/…/blob/…ipynb` 路径。GitHub 路径可含编码空格、括号和加号。链接会保留数字形式的 `authuser` 及 Drive 链接中有效的 `resourcekey`，请勿公开分享该密钥。

### 读取和追加单元格

例如，`get_cells(session="report", cellIndexStart=1, cellIndexEnd=3)` 会返回第 2 至第 4 个单元格。索引从 0 开始，包含结束位置，首尾参数可以只给一个。指定范围后会返回 `cells`、`cellIndexStart` 和总数 `totalCells`。服务从页面的完整列表中截取所选范围。省略两个参数则保留原来的返回格式。

添加代码或 Markdown 单元格时，省略 `cellIndex` 或传入 `-1` 就能追加到末尾。如果 Colab 要求明确的位置，服务会先通过 `get_cells` 读取单元格数量。无法确定位置时会停止写入，直接指定从 0 开始的位置可以跳过查询。`move_cell` 的 `-1` 表示移到最后一个已有位置。

### 运行耗时较长的单元格

长任务请按 `cellId` 运行。让助手按下面的顺序调用工具，把 `CELL_ID` 换成 `get_cells` 返回的实际 ID。

1. 调用一次 `run_code_cell(session="report", cellId="CELL_ID")`。短任务直接返回结果。如果 50 秒后还没结束，会返回 `running`（运行中）或 `queued`（排队中）及当前可读的输出。
2. 仍在运行或排队时，用 `cell_status(session="report", cellId="CELL_ID", wait_seconds=45)` 继续查看。省略 `wait_seconds` 会立即查询。可以指定等待 0 至 1,800 秒，服务跟踪的任务结束后会提前返回。给读取输出额外留出最多 5 秒，读取过慢时可能只返回状态。
3. 看到 `finished`（完成）或 `error`（出错）后检查结果。遇到 `unknown`（无法确认）或 `not_run`（没有运行记录）时，先查看 Colab 页面再决定是否重跑。服务根据本次会话的请求、输出和执行编号推断状态。在网页上刚启动、还没输出的单元格也可能显示为 `not_run`。

`rejected` 表示 Colab 拒绝了本服务上一次运行请求。重试前请先查看 Colab 页面。服务会记录执行编号和输出的 SHA-256 摘要。只要观察到任一项变化，`cell_status` 就会按笔记本当前状态返回结果。如果网页重跑后两项都相同，服务可能无法识别这次重跑。

请保持标签页和服务开启。在同一会话中重复请求运行仍在执行的同一 ID，只会返回进度。客户端超时或取消等待后，代码可以继续执行。要中止代码，请在 Colab 页面操作。断线或服务重启后可能丢失跟踪记录。可用 `colab_status` 查看正在跟踪的 ID，用 `cell_status` 查看单元格。

页面刷新工具列表过慢时，服务保留上次可用的工具和正在跟踪的任务，并重试读取。首次获取工具仍有 60 秒限制。页面返回的 `-32000` 和 `-32001` 会按 Colab 错误报告。真正断线或本地等待超时时，运行结果可能尚无法确认。

按 ID 运行时，`run_code_cell` 和 `execute_cell` 的 `timeout` 参数可调整首次等待时间。启动参数 `--call-timeout` 默认 240 秒，适用于普通读取、编辑和旧版按 `cellIndex` 运行的操作。按索引运行可单独指定 `timeout`，但不支持进度跟踪和防重复运行。两种超时参数都接受 1 至 86,400 的整数秒。配对等待时间单独计算。

### 输出与图片

运行完成后直接返回的结果最多保留约 20,000 个字符，优先保留最新输出。长度按 JSON 转义后的文本和输出字段计算。即使日志有大量短行，也会保留 `outputs` 列表，末尾的报错仍是带有 `ename` 的独立 `error` 项。过长时可能省略 HTML 等富文本，完整内容请在笔记本中查看。如果 Colab 页面支持读取输出，`cell_status` 会摘要返回最近约 4,000 个字符和 3 张图片。较旧的页面不支持读取输出时，服务可从内存返回已限制长度的运行结果。

PNG 和 JPEG 会作为 MCP 图片单独返回，常规结果最多附 10 张，每张图片的 Base64 编码上限为 5,000,000 个字符。SVG 和交互式图表不转换。单条 WebSocket 入站消息的 64 MiB 上限在摘要和截取单元格范围之前生效。输出太大时请减少显示内容，或将结果保存到运行时文件。

### 常见问题

| 现象或状态 | 建议操作 |
| --- | --- |
| 客户端找不到服务 | [检查启动程序](#查找启动程序)，把完整路径填入 `command`，清空旧的 `uvx` 参数并重启客户端。 |
| `idle` | 服务已经响应。检查会话名，或让助手打开笔记本。 |
| `opening` 或 `launch_failed` | 检查默认浏览器。尽量让客户端、MCP 和浏览器在同一台电脑的同一网络环境中运行。WSL、容器或 SSH 可能将它们隔开。 |
| `waiting_for_browser` | 在 Colab 确认配对。提示消失时，[用已保存的链接重新连接](#继续编辑已有笔记本)。 |
| `handshaking` 或 `loading_tools` | 等待标签页加载，再查一次状态。工具列表持续为空时，最多等待 60 秒就会释放当前连接。 |
| `ready` 但运行失败 | 检查计算运行时、单元格 ID 和 `colab_status` 返回的可用工具。 |
| `handshake_failed` 或 `disconnected` | 尝试在原标签页重连。若之前通过已保存的链接打开，标签页关闭后可用原会话名再次调用打开工具。新建的笔记本请用保存后的 Drive 链接恢复。 |
| 编辑或执行中途超时 | 先检查笔记本，操作可能已经完成，直接重试可能导致重复执行。 |

客户端在配对前即可列出 [12 个工具](#tool-compatibility)，配对后可用的操作取决于 Colab 页面。GPU 选择、计算资源释放和文件传输请在 Colab 中处理。[已知问题与解决办法](ISSUES.md)

### 更新与卸载

**更新**　先退出使用这个工具的客户端。从 GitHub 安装且未固定提交版本时，可执行以下命令，完成后重启客户端。

```sh
uv tool upgrade colab-mcp-plus --reinstall --compile-bytecode
```

更换 Python 时，在原安装命令的 `uv tool install` 后面加上 `--reinstall`，并更新解释器路径。如果需要固定到审核过的提交，在 Git 地址末尾添加 `@` 和完整提交哈希。切换版本时手动替换哈希。

**卸载**　从各个客户端的配置中移除 `colab_plus` 条目。按上文添加过 Claude Code 用户级配置的用户，可运行 `claude mcp remove colab_plus --scope user`。退出相关客户端后执行下面的命令。已经保存到 Google Drive 的笔记本会保留。

```sh
uv tool uninstall colab-mcp-plus
```

---

## Development

From a local checkout, run the same test suite used for compatibility checks.

```sh
uv sync --locked
uv run --locked ruff check src tests
uv run --locked pytest -q
```

[GitHub Actions](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml) tests the installed package on Windows and Ubuntu with Python 3.11 and 3.13. [Protocol tests](tests/stdio_test.py) launch the real command. [Session tests](tests/session_test.py) and [WebSocket tests](tests/websocket_server_test.py) simulate browser interactions. These checks do not launch vendor apps, log in to Google or verify Drive persistence. Use [Try it](#try-it) for a live check.

[Contributing](CONTRIBUTING.md) · [Upstream issue review](ISSUES.md) · [Apache License 2.0](LICENSE)
