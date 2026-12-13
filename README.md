# Colab MCP Plus

[![Compatibility](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml/badge.svg)](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml)
[中文说明](#中文快速开始) · [Issue review](ISSUES.md) · [Apache-2.0](LICENSE)

Connect **Codex**, **Claude Code** or **Antigravity** to Google Colab in your local browser. The notebook tools are visible on the first MCP request, even if your client caches the list. You choose when to connect and which notebook the agent may edit.

Unofficial community fork of [googlecolab/colab-mcp](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1). The Plus changes are independently maintained. Google does not maintain this fork.

## Install once

Use [uv](https://docs.astral.sh/uv/guides/tools/) and Git on the computer running your client and browser. Sign in to the Google account where you want to save notebooks. Run this once in a terminal.

```sh
uv tool install --python 3.13 --compile-bytecode git+https://github.com/dyich/colab-mcp-plus.git
uv tool dir --bin
```

The second command prints the executable directory. If your desktop app cannot find `colab-mcp-plus`, set its command to the full path there, ending in `colab-mcp-plus.exe` on Windows. To check the local command, run `colab-mcp-plus --help`. To use a reviewed revision, append `@<full-commit-sha>` to the Git URL.

**Upgrading from 1.1** — Replace the previous `uvx` command and all of its Git arguments with the installed command below. Keep only one server entry. Restart your client. The first installation downloads dependencies and precompiles Python files. Subsequent launches run the executable directly, without a Git fetch or package resolution. Browser pairing still needs an internet connection and your approval.

### Codex

Merge this section into `~/.codex/config.toml` (Windows `%USERPROFILE%\.codex\config.toml`). Restart Codex and check `/mcp` in the CLI. [Codex MCP guide](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.colab_plus]
command = "colab-mcp-plus"
args = []
startup_timeout_sec = 30
tool_timeout_sec = 300
```

### Claude Code

For a new user-scoped entry use the [Claude Code CLI](https://code.claude.com/docs/en/mcp). If the name already exists, update the old entry in its original scope. Reopen the session and check `/mcp`. Project-scoped configurations can use the JSON below in `.mcp.json`.

```sh
claude mcp add --transport stdio --scope user colab_plus -- colab-mcp-plus
```

### Antigravity

In [Antigravity](https://antigravity.google/docs/mcp/), open **MCP Servers → Manage MCP Servers → View raw config**. Merge the `colab_plus` entry into the existing `mcpServers` object in `mcp_config.json`. Refresh the servers or restart the app.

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

1. Ask the agent to call `open_colab_browser_connection` once. A fresh session uses [Colab's new notebook flow](https://colab.research.google.com/notebook#create=true). Rename the file in Colab and check that you have a saved `/drive/...` URL. Google controls file creation and saving. This bridge does not request Drive API credentials.
2. Review the MCP request in the browser and click **Connect**. Keep the tab open. The tool returns without waiting for your click by default. A pending response with `connected=false` is normal. Call `colab_status` to check progress.
3. If Colab created a file but lost the connection prompt during a redirect, copy **only** the notebook's clean `https://colab.research.google.com/drive/<id>` link. Call `open_colab_browser_connection` with that `notebook_url` and the same session. This pairs the saved file with fresh credentials. If no file was created, first use [colab.new](https://colab.new/) in the intended Google account, then supply the saved link.
4. After `phase=ready`, ask the agent to insert a cell containing `print(6 * 7)`, run that cell by ID and show its output. If needed, connect the Colab compute runtime separately. Expect `42`.
5. Call `disconnect_colab` to close the local bridge. To stop runtime resource usage, manage the runtime in Colab.

**Privacy** — Never paste the pairing token or the `#...` fragment into chat, config files or issues. Your agent can edit a paired notebook and access data available to code running there. Review approvals. If execution is interrupted, inspect the notebook before retrying.

### Choose a notebook

These are example tool calls for the agent, one per session. Use the same session label on subsequent calls to that notebook.

```text
open_colab_browser_connection(session="report")
open_colab_browser_connection(session="quick", mode="scratchpad")
open_colab_browser_connection(session="resume", notebook_url="https://colab.research.google.com/drive/REPLACE_ME")
colab_status(session="report")
disconnect_colab(session="report")
```

- The default mode for a fresh session is `new`. Pass `mode="scratchpad"` to use a temporary notebook. To open an existing file, pass `notebook_url` without `mode`. Both Colab Drive and simple Colab `/github/owner/repo/blob/main/file.ipynb` links are accepted. A numeric `authuser` is preserved.
- An omitted session name means `default`. Repeating an open request reuses a pending or connected session. For another fresh notebook, choose a different name. After a disconnect, use the saved URL to resume. A client restart forgets local sessions.
- The bridge supports up to eight listeners. Colab account limits still apply. A name identifies the local connection, not the identity of a manually paired tab. Confirm the tab before editing.

### What is taking time?

| Status | Next step |
| --- | --- |
| Server missing from the client | Verify the installed command or its full path. Remove obsolete Git arguments and restart the client. |
| `idle` | The server is responding. Open a session or check its name. |
| `opening` or `launch_failed` | Check the default browser on the machine running the server. Avoid mixing Windows clients with a separate WSL, SSH or container network. |
| `waiting_for_browser` | Sign in, check the Colab tab and approve pairing. If the prompt disappeared, use the clean Drive link as described above. |
| `handshaking` or `loading_tools` | The tab reached the local listener. Wait for Colab to finish advertising its tools. |
| `ready` | The browser has supplied tools. The compute runtime may still require a connection. |
| `handshake_failed` or `disconnected` | Reconnect in the original tab or disconnect the bridge and reopen the saved URL. |

The server waits at most 0.2 seconds for the local browser launcher before reporting its state. Use `wait_seconds` between 0 and 120 to optionally wait for pairing. A timeout leaves the listener running. A successful pairing alone cannot verify that Drive saved the file. [Colab storage FAQ](https://research.google.com/colaboratory/faq.html?hl=en)

### Tool compatibility

| Tool | When to use it |
| --- | --- |
| `open_colab_browser_connection`, `colab_status`, `disconnect_colab` | Manage pairing. The default pairing wait is 0 seconds. |
| `get_cells`, `add_code_cell`, `add_text_cell`, `update_cell` | Read, insert or replace cells. Use the exact ID returned by Colab. |
| `run_code_cell`, `execute_cell` | Run by `cellId` or use `execute_cell(cellIndex=...)` on a frontend that accepts indexes. |
| `move_cell`, `delete_cell` | Reorder or delete a cell by ID when the browser offers the operation. |

A stable local tool list is not a guarantee that every browser version implements every tool. Unsupported operations return errors. This is a browser bridge. It does not allocate GPUs, keep idle runtimes alive, read arbitrary local files or change client permissions. [Issue-by-issue notes and workarounds](ISSUES.md)

### Update the installed command

Quit clients using this tool, especially on Windows. If installed from GitHub, run `uv tool upgrade colab-mcp-plus --reinstall` and restart the clients. If installed from a wheel, reinstall from the new wheel instead.

## 中文快速开始

这是面向 **Codex、Claude Code、Antigravity** 的非官方社区版。安装和配置示例见上方。先安装一次，再让客户端直接运行 `colab-mcp-plus`。如果电脑上已有旧配置，请替换原来的 `uvx` 命令并清空参数。Windows 下可运行 `uv tool dir --bin` 查找程序路径，使用正斜杠填写完整的 `.exe` 路径。

1. 想正常新建时，可以对助手说「用 Colab 新建一份普通笔记本，会话名为 report。等我确认连接后再操作。」在页面里重命名，确认已保存并出现 `/drive/...` 地址。临时草稿需要显式指定 `mode="scratchpad"`。
2. 看到配对请求后点击 **Connect**。默认不等待点击，初次返回 `connected=false` 很常见。让助手调用 `colab_status(session="report")`，看到 `ready` 再编辑。运行代码时可能还需连接计算运行时。
3. 如果已经新建文件，却没出现配对提示，把地址栏中 `#` 及后面的内容全部去掉，仅用干净的 `/drive/...` 链接作为 `notebook_url`，沿用同一会话再调用一次。请勿分享配对令牌。若登录跳转中断新建，可先用 [colab.new](https://colab.new/) 建好文件再按此方式连接。
4. 想再建一本就换个会话名。同一会话重复调用会复用当前连接。下次要继续编辑，请指定保存后的笔记本链接。`disconnect_colab` 只断开本地桥接，停止运行时需要在 Colab 里另行操作。

## Development

Run `uv sync --locked` and `uv run pytest -q`. [GitHub Actions](https://github.com/dyich/colab-mcp-plus/actions) tests the installed CLI and a simulated Colab peer on Windows and Linux. The three named client fixtures model client behavior. They do not launch the vendor apps or use a Google account. See [CONTRIBUTING.md](CONTRIBUTING.md).
