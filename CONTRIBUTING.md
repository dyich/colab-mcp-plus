# Contributing to Colab MCP Plus

The Colab MCP Plus maintainers adapted this guide from [googlecolab/colab-mcp](https://github.com/googlecolab/colab-mcp/tree/b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1/CONTRIBUTING.md). Open pull requests against the `main` branch of **dyich/colab-mcp-plus**.

Include a regression test and the affected client, operating system and version. Describe what happened before and after pairing. Remove notebook links, account identifiers, access tokens, browser fragments and private output from screenshots and logs.

Run `uv sync --locked` and `uv run pytest -q`. Use only disposable notebooks for the live checks in the README. Report separately which checks used simulated peers and which used real clients.

## Attribution

This project is distributed under the [Apache License 2.0](LICENSE). Keep applicable upstream notices and mark files you modify. Preserve the modification notice when regenerating `uv.lock`. Submit contributions under the same license.
