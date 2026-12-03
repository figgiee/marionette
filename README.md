# marionette

[![CI](https://github.com/figgiee/marionette/actions/workflows/ci.yml/badge.svg)](https://github.com/figgiee/marionette/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

An MCP server that lets Claude, or any MCP client, animate characters in
[Cascadeur](https://cascadeur.com/).

It talks to the script server built into Cascadeur 2026.2+ and gives the model typed tools
for the whole animation loop: inspect the rig, block poses, drag controllers with
AutoPosing, set up contacts, run AutoPhysics, check the result and export FBX.

## Features

- **98 tools in 10 toolsets.** The model starts with the 35 `core` tools and turns on
  others (`blocking`, `physics`, `takes`, `layers`, ...) when it needs them, so its
  context stays small. Full list: [docs/tools.md](docs/tools.md).
- **Built-in Cascadeur knowledge.** Short guides on AutoPosing, contacts, AutoPhysics,
  collision, IK/FK and timing, plus search over the Python API stubs that ship with your
  Cascadeur install.
- **Reference digests.** `digest_video` turns a reference clip into one frame sheet and a
  timing chart; `digest_take` does the same for the scene; `compare_digests` scores one
  against the other.
- **Motion checks.** `lint_take` flags sliding feet and impossible jump arcs before the
  physics pass; `take_audit` flags floor penetration, foot skate and held poses after it.
- **A tutorial benchmark.** `marionette-bench` has an agent redo Cascadeur's official
  tutorials through this server and scores the result against the tutorial's own
  animation.

## Requirements

- Cascadeur 2026.2.3 or newer
- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- An MCP client (Claude Code, Claude Desktop, Cursor, VS Code, ...)

Tested on Windows.

## Quickstart

**1. Install.** marionette is not on PyPI yet, so install it from GitHub:

```bash
uv tool install git+https://github.com/figgiee/marionette
```

**2. Start the link in Cascadeur.** Open a scene, then run:

```bash
marionette-bootstrap
```

It prints one line of Python. Paste it into **Window > Python Console** in Cascadeur and
run it. The Event Log shows `[marionette-mcp] script server ready`. Repeat this after each
Cascadeur restart, or run `marionette-autostart --install` once to have Cascadeur start
it on launch.

**3. Add the server to your client.**

```bash
claude mcp add marionette -- marionette-mcp
```

```json
{ "mcpServers": { "marionette": { "command": "marionette-mcp" } } }
```

The JSON form is for Claude Desktop (`claude_desktop_config.json`). Cursor, Windsurf and
VS Code: [docs/mcp_client_configs.md](docs/mcp_client_configs.md).

Then ask something like *"What's in my Cascadeur scene?"*. If it can't connect, see
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## How it works

```
MCP client ──stdio──▶ marionette-mcp ──HTTP (localhost)──▶ Cascadeur script server
                                                             │
                                                             ▼
                                                   in-app runtime ──▶ open scene
```

Cascadeur's script server runs Python on the main thread between frames. On the first
call, marionette-mcp loads a small runtime into Cascadeur; after that each tool call is
one JSON round trip. The bootstrap line exists because the script server stops
responding while Cascadeur is idle in 2026.2.3, and the bootstrap keeps it serviced.
Details: [docs/architecture.md](docs/architecture.md).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MARIONETTE_TOOLSETS` | `core` | Toolsets enabled at start, comma-separated, or `all`. |
| `MARIONETTE_URL` | found automatically | Script server URL, if you need to override it. |
| `MARIONETTE_TIMEOUT` | `35` | Seconds to wait for a tool call. |
| `MARIONETTE_SERVER_PORT` | `8765` | First port the bootstrap tries. |
| `CASCADEUR_DIR` | found automatically | Cascadeur install used for API search. |

## Limitations

- Cascadeur caps each script call at about 30 seconds, so long solves or exports can time
  out. A timeout does not always mean the operation failed.
- `run_autophysics` triggers Cascadeur's solver but cannot confirm it converged. Check the
  result with `lint_take` or `take_audit`.
- The recorded live verification ([docs/verification](docs/verification/)) covers the
  1.0 tool set, not every tool added since.
- Cascadeur 2025.3 and older are not supported. The last release for them is
  [v0.6.0](https://github.com/figgiee/marionette/releases/tag/v0.6.0).

## Docs

[Usage](USAGE.md) · [Tools](docs/tools.md) · [Architecture](docs/architecture.md) ·
[Troubleshooting](TROUBLESHOOTING.md) · [Migrating from older versions](docs/migration.md) ·
[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

This project was called **poppet** and **cascadeur-mcp** before; the old command names
still work.

## License

MIT. marionette is an independent project, not affiliated with Nekki. Cascadeur is a
trademark of Nekki Limited.
