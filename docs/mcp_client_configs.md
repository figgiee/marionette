# MCP client configuration snippets

marionette-mcp 1.0 is a **single stdio MCP server** (`marionette-mcp`). There is no
Cascadeur-side install: register the server in your client and start Cascadeur's
script server (**Scripts → MCP → Start script server**).

Install flavours:

- **uv tool** (recommended): `uv tool install git+https://github.com/figgiee/marionette`
  puts `marionette-mcp` on your PATH. The snippets below assume this.
- **uvx, no install**: use `"command": "uvx"` with
  `"args": ["--from", "git+https://github.com/figgiee/marionette", "marionette-mcp"]`.
- **pip in a checkout**: `pip install -e .`, then `marionette-mcp` (or
  `python -m marionette_mcp.server`) from that environment.

marionette-mcp is not on PyPI yet, so `uvx marionette-mcp` on its own does not work.

## Claude Code (CLI)

```bash
claude mcp add marionette -- marionette-mcp
```

Local dev checkout:

```bash
claude mcp add marionette -- C:/Users/you/marionette-mcp/.venv/Scripts/python.exe -m marionette_mcp.server
```

## Claude Desktop

Edit `claude_desktop_config.json` (Windows: `%APPDATA%\Claude\claude_desktop_config.json`,
macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "marionette": { "command": "marionette-mcp" }
  }
}
```

## Cursor

`~/.cursor/mcp.json` (global) or `.cursor/mcp.json` (per project):

```json
{
  "mcpServers": {
    "marionette": { "command": "marionette-mcp" }
  }
}
```

## Windsurf

`~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "marionette": { "command": "marionette-mcp" }
  }
}
```

## VS Code

`.vscode/mcp.json` (workspace) or the user-level config — VS Code uses `servers`
and an explicit `type`:

```json
{
  "servers": {
    "marionette": { "type": "stdio", "command": "marionette-mcp" }
  }
}
```

## Environment variables

| Env var | Default | What it does |
|---|---|---|
| `MARIONETTE_URL` | `http://127.0.0.1:8765` | Script server base URL. Set when the server runs on another port (port-conflict workaround). |
| `MARIONETTE_TIMEOUT` | `35` | Seconds the MCP server waits for a tool response. Keep above Cascadeur's ~30 s cap. |

Set per client in the `env` block:

```json
{
  "mcpServers": {
    "marionette": {
      "command": "marionette-mcp",
      "env": {
        "MARIONETTE_URL": "http://127.0.0.1:8766",
        "MARIONETTE_TIMEOUT": "45"
      }
    }
  }
}
```

## Verifying the setup

1. Cascadeur: **Scripts → MCP → Start script server**; Event Log shows
   `[Cascadeur MCP] listening at http://127.0.0.1:8765/mcp`.
2. Terminal probe (venv where `marionette-mcp` is installed):

   ```bash
   python -m marionette_mcp.cascadeur_connection
   # {"ok": true, "health": {...}, "ping": {...}}
   ```

3. MCP client: list tools (45 expected), call `get_script_server_status()` and
   `get_scene_info()`. The first call bootstraps the in-app runtime, so it is slower.

If the client shows no `marionette-mcp` server, run the configured command in a terminal —
the traceback there is the real error. See [TROUBLESHOOTING.md](../TROUBLESHOOTING.md).

## Cascadeur-side prerequisites

No Cascadeur-side install is needed, but every Cascadeur session needs the bootstrap:

```bash
marionette-bootstrap
```

Paste the printed `exec(open(...))` line into **Window → Python Console** and Execute.
The bootstrap starts the built-in script server on a free port (8765 by default),
installs the 10 ms interpreter keeper, and writes the chosen port to
`%LOCALAPPDATA%\marionette-mcp\server.json`. `marionette-mcp` reads that file, so no
`MARIONETTE_URL` is normally required. Set `MARIONETTE_URL` (and `MARIONETTE_SERVER_PORT` before
bootstrapping) only for custom setups.
