# marionette

[![CI](https://github.com/figgiee/marionette/actions/workflows/ci.yml/badge.svg)](https://github.com/figgiee/marionette/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/figgiee/marionette/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

<!-- mcp-name: io.github.figgiee/marionette -->

An MCP server that lets Claude, or any MCP client, animate characters in
[Cascadeur](https://cascadeur.com/).

It talks to the script server built into Cascadeur 2026.2+ and gives the model typed tools
for the whole animation loop: inspect the rig, block poses, drag controllers with
AutoPosing, set up contacts, run AutoPhysics, check the result and export FBX.

## Features

- **97 tools in 10 toolsets**, all served from the start. A client with tool search
  (Claude Code) loads a tool's definition only when the model needs it; for other clients,
  `MARIONETTE_TOOLSETS` narrows the list. Full list: [docs/tools.md](https://github.com/figgiee/marionette/blob/main/docs/tools.md).
- **Typed results and strict arguments.** The tools a model reads field by field
  (`take_audit`, `lint_take`, `physics_pass`, `pass_status` and three more) declare an
  output schema. A call that names an argument a tool does not declare fails with the
  closest match, instead of running with a default.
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
it on launch. The server finds the port by itself, including after Cascadeur restarts.

**3. Add the server to your client.**

```bash
claude mcp add marionette -- marionette-mcp
```

```json
{ "mcpServers": { "marionette": { "command": "marionette-mcp" } } }
```

The JSON form is for Claude Desktop (`claude_desktop_config.json`). Cursor, Windsurf and
VS Code: [docs/mcp_client_configs.md](https://github.com/figgiee/marionette/blob/main/docs/mcp_client_configs.md).

Then ask something like *"What's in my Cascadeur scene?"*. If it can't connect, see
[TROUBLESHOOTING.md](https://github.com/figgiee/marionette/blob/main/TROUBLESHOOTING.md).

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
Details: [docs/architecture.md](https://github.com/figgiee/marionette/blob/main/docs/architecture.md).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MARIONETTE_TOOLSETS` | `all` | Toolsets to serve, comma-separated, fixed at start. `core` is always kept. |
| `MARIONETTE_URL` | found automatically | Script server URL. Set it only to pin one; a pinned URL is not followed to a new port. |
| `MARIONETTE_TIMEOUT` | `35` | Seconds to wait for a tool call. |
| `MARIONETTE_SERVER_PORT` | `8765` | First port the bootstrap tries. |
| `CASCADEUR_DIR` | found automatically | Cascadeur install used for API search. |

## Limitations

- Cascadeur caps each script call at about 30 seconds, so long solves or exports can time
  out. A timeout does not always mean the operation failed.
- `run_autophysics` triggers Cascadeur's solver but cannot confirm it converged. Check the
  result with `lint_take` or `take_audit`.
- The recorded live verification
  ([docs/verification](https://github.com/figgiee/marionette/tree/main/docs/verification))
  covers the 1.0 tool set, not every tool added since.
- Verified on Cascadeur 2026.2.3. Cascadeur 2026.3 changed its embedded Python and its
  animation layers, and marionette has not been re-verified on it.
- Cascadeur 2025.3 and older are not supported. The last release for them is
  [v0.6.0](https://github.com/figgiee/marionette/releases/tag/v0.6.0).

## Docs

[Usage](https://github.com/figgiee/marionette/blob/main/USAGE.md) ·
[Tools](https://github.com/figgiee/marionette/blob/main/docs/tools.md) ·
[Architecture](https://github.com/figgiee/marionette/blob/main/docs/architecture.md) ·
[Troubleshooting](https://github.com/figgiee/marionette/blob/main/TROUBLESHOOTING.md) ·
[Migrating from older versions](https://github.com/figgiee/marionette/blob/main/docs/migration.md) ·
[Publishing](https://github.com/figgiee/marionette/blob/main/docs/publishing.md) ·
[Contributing](https://github.com/figgiee/marionette/blob/main/CONTRIBUTING.md) ·
[Changelog](https://github.com/figgiee/marionette/blob/main/CHANGELOG.md)

This project was called **poppet** and **cascadeur-mcp** before; the old command names
still work.

## License

MIT. marionette is an independent project, not affiliated with Nekki. Cascadeur is a
trademark of Nekki Limited.
