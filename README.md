# Colab MCP Plus

[![Compatibility](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml/badge.svg)](https://github.com/dyich/colab-mcp-plus/actions/workflows/compatibility.yml)
[中文说明](#中文快速开始) · [Issue review](ISSUES.md) · [Apache-2.0](LICENSE)

Connect **Codex**, **Claude Code** or **Antigravity** to Google Colab in your local browser. The notebook tools are visible on the first MCP request, even if your client caches the list. You choose when to connect and which notebook the agent may edit.

Unofficial community fork of [googlecolab/colab-mcp](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1). The Plus changes are independently maintained. Google does not maintain this fork.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git on the computer running both the client and browser. Sign in to Colab there. Run this once to fetch dependencies and check the executable before configuring your client.

```sh
uvx --python 3.13 --from git+https://github.com/dyich/colab-mcp-plus.git colab-mcp-plus --help
```

This installs from GitHub. For a reproducible setup, append `@<full-commit-sha>` to the Git URL after reviewing that commit. Disable any duplicate Colab MCP entries first. A remote shell, container or WSL may use a different browser or loopback network. On Windows, use native Windows uvx with your local browser.

### Codex

Merge this section into `~/.codex/config.toml` (Windows `%USERPROFILE%\.codex\config.toml`). Restart Codex. The CLI's `/mcp` command shows the server. [Codex MCP guide](https://developers.openai.com/codex/mcp/)

```toml
[mcp_servers.colab_plus]
command = "uvx"
args = ["--python", "3.13", "--from", "git+https://github.com/dyich/colab-mcp-plus.git", "colab-mcp-plus"]
startup_timeout_sec = 120
tool_timeout_sec = 300
```

### Claude Code

Use the [Claude Code CLI](https://code.claude.com/docs/en/mcp) and reopen the session. Check `/mcp`. For project scope you can also use the JSON below in `.mcp.json`.

```sh
claude mcp add --transport stdio --scope user colab_plus -- uvx --python 3.13 --from git+https://github.com/dyich/colab-mcp-plus.git colab-mcp-plus
```

### Antigravity

In [Antigravity](https://antigravity.google/docs/mcp/), go to **MCP Servers → Manage MCP Servers → View raw config**. Merge the `colab_plus` entry into the existing `mcpServers` object in `mcp_config.json`, then refresh the servers or restart the app.

```json
{
  "mcpServers": {
    "colab_plus": {
      "command": "uvx",
      "args": ["--python", "3.13", "--from", "git+https://github.com/dyich/colab-mcp-plus.git", "colab-mcp-plus"]
    }
  }
}
```

## Try it

1. Ask the agent to call `open_colab_browser_connection`. A scratch notebook opens. In Colab, **review the request and click Connect**. Keep this tab open.
2. If the wait ends first, finish connecting and call `colab_status`. The listener remains available. A ready session reports the tools the browser actually offers.
3. In a disposable notebook, try *“Add a code cell with `print(6 * 7)`, run that exact cell using the returned ID and show me its output.”* Connect a Colab runtime if prompted. Expect `42`.
4. Call `disconnect_colab` to close the local bridge. To stop resource consumption, manage the runtime separately in Colab.

Only connect notebooks you trust. An agent with execution permission can change the notebook and access data available to its runtime. Keep pairing tokens and URLs containing them private. Review client approvals before running code. If the client times out during a write or execution, inspect the notebook before retrying.

### Existing notebooks and parallel sessions

Pass a trusted Colab link as `notebook_url`. The bridge rebuilds the URL, retaining numeric `authuser` and replacing the fragment. Supported forms include `https://colab.research.google.com/drive/<id>` and simple Colab `/github/owner/repo/blob/main/file.ipynb` links. If Colab ignores the fragment, use a scratch tab's pairing token privately in the target notebook via **Tools → Command palette → Connect to a local Colab MCP server**. Confirm the tab before requesting edits.

Use a distinct `session` on **every call** for each concurrent notebook. Omitted names use `default`. The bridge supports up to eight local listeners. Colab account limits still apply. The session label and requested URL do not verify the identity of a manually paired tab.

```text
open_colab_browser_connection(session="train", wait_seconds=0)
open_colab_browser_connection(session="analysis", notebook_url="https://colab.research.google.com/drive/REPLACE_ME")
colab_status(session="train")
add_code_cell(session="train", code="print(42)")
disconnect_colab(session="train")
```

### Tool compatibility

| Tool | When to use it |
| --- | --- |
| `open_colab_browser_connection`, `colab_status`, `disconnect_colab` | Manage pairing. The default wait is 15 seconds. |
| `get_cells`, `add_code_cell`, `add_text_cell`, `update_cell` | Read, insert or replace cells. Use the exact ID returned by Colab. |
| `run_code_cell`, `execute_cell` | Run by `cellId` or use `execute_cell(cellIndex=...)` on a frontend that accepts indexes. |
| `move_cell`, `delete_cell` | Reorder or delete a cell by ID when the browser offers the operation. |

A stable local tool list is not a guarantee that every browser version implements every tool. Unsupported operations return errors. This is a browser bridge. It does not allocate GPUs, keep idle runtimes alive, read arbitrary local files or change client permissions. [Issue-by-issue notes and workarounds](ISSUES.md)

### Troubleshooting

- **Server missing** — Run the install check from the same OS user. If a desktop app cannot find `uvx`, use its absolute path from `where.exe uvx` or `command -v uvx`. Escape Windows backslashes in JSON and TOML.
- **Only one tool** — Check for an old upstream entry. Restart the client and inspect its MCP list before connecting.
- **Still waiting** — Check the target tab and sign-in, browser permission for loopback access, and `colab_status`. For a different tab, disconnect the old session or open a new named one.
- **Updating** — Run the install command with `uvx --refresh` in place of `uvx`, then restart the client.

## 中文快速开始

这是面向 **Codex、Claude Code、Antigravity** 的非官方社区版。先在浏览器所在的电脑上安装 Git 和 uv，运行上面的安装检查，再按对应客户端的小节配置。使用 Windows 桌面客户端时建议使用 Windows 版 uvx。

1. 让助手调用 `open_colab_browser_connection`，在 Colab 页面检查请求并点击连接。要打开已有笔记本，传入 `notebook_url`。
2. 等待超时后仍然可以在原标签页连接，再调用 `colab_status` 确认状态。多个笔记本同时工作时，每次调用都要带上对应的 `session`。
3. 在临时笔记本里试一下「添加一个打印 6 乘 7 的代码单元格，执行刚创建的单元格并返回结果」。如果提示需要运行时，请先在 Colab 中连接。
4. `disconnect_colab` 只断开本地桥接。需要停止计费资源时，请在 Colab 中另行断开并删除运行时。

请勿分享配对令牌或带令牌的链接。连接后，助手可以通过运行代码访问该运行时中的数据。自动测试覆盖协议和模拟浏览器连接，真实客户端与 Colab 的组合仍需按上面步骤验证。

## Development

Run `uv sync --locked` and `uv run pytest -q`. [GitHub Actions](https://github.com/dyich/colab-mcp-plus/actions) tests the installed CLI and a simulated Colab peer on Windows and Linux. The three named client fixtures model client behavior. They do not launch the vendor apps or use a Google account. See [CONTRIBUTING.md](CONTRIBUTING.md).
