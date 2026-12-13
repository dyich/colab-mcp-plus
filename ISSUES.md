# Upstream issue review

Colab MCP Plus is based on [googlecolab/colab-mcp b9ab389](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1). Scope is local stdio with Codex, Claude Code and Antigravity. Changes here do not close issues upstream.

## Changes and reproduction checklist

| Upstream | What to check |
| --- | --- |
| [#50](https://github.com/googlecolab/colab-mcp/issues/50), [#71](https://github.com/googlecolab/colab-mcp/issues/71), [#83](https://github.com/googlecolab/colab-mcp/issues/83) | List tools once before connecting. Use that same list to edit and run a cell after connecting. Include a valid Claude Code configuration. |
| [#73](https://github.com/googlecolab/colab-mcp/issues/73) | Start the installed wheel in a clean environment without the failing FastMCP → Docket → fakeredis import chain. |
| [#75](https://github.com/googlecolab/colab-mcp/issues/75), [#120](https://github.com/googlecolab/colab-mcp/issues/120) (closed) | Open a trusted existing notebook and document manual pairing. |
| [#103](https://github.com/googlecolab/colab-mcp/issues/103) | Check modern discovery and a versionless list alongside legacy initialization. |
| [#105](https://github.com/googlecolab/colab-mcp/issues/105) | Keep connections for different notebooks isolated. |
| [#121](https://github.com/googlecolab/colab-mcp/issues/121), [#122](https://github.com/googlecolab/colab-mcp/issues/122) | Let the UI wait expire or cancel the request. A later connection must still work. |
| [#123](https://github.com/googlecolab/colab-mcp/issues/123) | Verify the advertised port accepts IPv4 on dual-stack hosts. |

## Implementation notes

Colab MCP Plus replaces the FastMCP proxy middleware with the official MCP Python SDK 2.x. The stdio server has a fixed tool catalog. Each named browser bridge has a different token, loopback port and MCP session. A UI wait observes a readiness event without owning the connection task. Browser pairing requires initialization and a nonempty tool list. Reconnecting creates new streams.

See [stdio tests](tests/stdio_test.py), [pairing and forwarding tests](tests/session_test.py) and [socket tests](tests/websocket_server_test.py). These are simulated peers. The modern discovery tests cover the reported failures, not a certification of every MCP method. The live client checklist is in the [README](README.md#try-it).

## Scope and external dependencies

- [#74](https://github.com/googlecolab/colab-mcp/issues/74) requests runtime allocation and file transfer. Account permissions, access to local files and Colab runtime choices require explicit boundaries. Use Colab’s Runtime menu to select a CPU/GPU or disconnect and delete a runtime. For interactive transfers in a trusted notebook, use the Files pane or the following cells separately. Select each upload manually. Download only a file you intend to export.

  ```python
  from google.colab import files
  uploaded = files.upload()
  ```

  ```python
  from google.colab import files
  files.download("/content/result.csv")
  ```

  No autonomous runtime or local filesystem control is implemented.
- [#45](https://github.com/googlecolab/colab-mcp/issues/45) and [#79](https://github.com/googlecolab/colab-mcp/issues/79) concern Gemini CLI and its approval policy. Colab MCP Plus targets the three clients above and preserves user approval controls.
- [#108](https://github.com/googlecolab/colab-mcp/issues/108) asks about project maintenance. See this repository's own history for activity.
- [#87](https://github.com/googlecolab/colab-mcp/issues/87), [#89](https://github.com/googlecolab/colab-mcp/issues/89), [#106](https://github.com/googlecolab/colab-mcp/issues/106), [#107](https://github.com/googlecolab/colab-mcp/issues/107), [#111](https://github.com/googlecolab/colab-mcp/issues/111), [#112](https://github.com/googlecolab/colab-mcp/issues/112), [#113](https://github.com/googlecolab/colab-mcp/issues/113), [#114](https://github.com/googlecolab/colab-mcp/issues/114), [#117](https://github.com/googlecolab/colab-mcp/issues/117), [#118](https://github.com/googlecolab/colab-mcp/issues/118) and [#119](https://github.com/googlecolab/colab-mcp/issues/119) lack a reproducible server issue or contain unrelated material.

The remaining closed reports concern a missing URL fragment ([#46](https://github.com/googlecolab/colab-mcp/issues/46)), a different host environment ([#52](https://github.com/googlecolab/colab-mcp/issues/52)) and an unrelated attachment ([#116](https://github.com/googlecolab/colab-mcp/issues/116)). Do not include connection tokens, full pairing links or private notebook contents in bug reports.
