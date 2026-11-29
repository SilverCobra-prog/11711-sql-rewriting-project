# Google Colab MCP setup

Installed on November 29, 2026, at the user's request, from the official
[googlecolab/colab-mcp repository](https://github.com/googlecolab/colab-mcp).

- Package: `colab-mcp` 1.0.1.
- Source revision: `b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1`.
- Python: isolated uv tool environment using Python 3.13.
- Codex server name: `colab-mcp`, enabled, stdio transport.
- Executable: `~/.local/bin/colab-mcp` (registered using its absolute path).
- Registration lives in the user's `~/.codex/config.toml`; credentials and the
  full personal Codex configuration are not copied into this repository.

Reproduce this revision:

```bash
uv tool install --python 3.13 git+https://github.com/googlecolab/colab-mcp@b9ab3899e0f1fa493390b1fd6d54aa2e464ecdf1
codex mcp add colab-mcp -- "$HOME/.local/bin/colab-mcp"
```

The official server bridges a locally running MCP client to a Colab session
in the browser. Its README requires support for dynamic tool-list notifications
(`notifications/tools/list_changed`). The initial tool is
`open_colab_browser_connection`; notebook tools are exposed after the browser
connection is established.

Validation performed:

1. Installed the package and dependencies successfully in an isolated uv tool
   environment.
2. Registered the server through `codex mcp add`; `codex mcp get colab-mcp --json`
   confirmed it is enabled and points to the installed executable.
3. Started the server over stdio using the MCP Python client, completed
   initialization, and listed tools. The server identified itself as `ColabMCP`
   (FastMCP version 2.14.5), using protocol `2025-11-25`, and exposed
   `open_colab_browser_connection`.
4. Closed the verification client/server after the test. The browser connection
   tool was not invoked, and no Colab runtime or GPU was allocated by this test.

Operator verification records are under ignored
`benchmarks/results/colab-mcp-install/`, including `verification.json` and the
startup stderr log. Start a fresh Codex session to load the newly configured
server, then use its connection tool to establish the Colab browser bridge.
