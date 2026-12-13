# Contributing to Colab MCP Plus

This is an independent fork of [googlecolab/colab-mcp](https://github.com/googlecolab/colab-mcp). Target the `main` branch of **dyich/colab-mcp-plus** when opening a pull request. GitHub may preselect the parent project.

Include a regression test and the affected client, operating system and version. Describe what happened before and after pairing. Remove notebook links, account identifiers, access tokens, browser fragments and private output from screenshots and logs.

Run `uv sync --locked` and `uv run pytest -q`. Use only disposable notebooks for the live checks in the README. Report separately which checks used simulated peers and which used real clients.

## Attribution

The upstream project and its copyright notices are retained under Apache-2.0. This fork changes the packaging, connection handling, tool registration, tests and documentation. New contributions should use the same license.
