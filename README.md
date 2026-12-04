# marionette-mcp — Cascadeur MCP

[![CI](https://github.com/figgiee/marionette/actions/workflows/ci.yml/badge.svg)](https://github.com/figgiee/marionette/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Cascadeur 2026.2.3](https://img.shields.io/badge/Cascadeur-2026.2.3-orange.svg)](https://cascadeur.com/)
[![Version 1.1.1](https://img.shields.io/badge/version-1.1.1-green.svg)](CHANGELOG.md)

Model Context Protocol server for [Cascadeur](https://cascadeur.com/) **2026.2.3+**.
marionette-mcp gives Claude (or any MCP client) **97 typed tools** ([the full list](docs/tools.md)), grouped into toolsets, for character animation —
scene/rig inspection, sparse keyframes, AutoPosing, AutoPhysics, telemetry, layers,
scene I/O, FBX, viewport capture, escape hatches — and drives Cascadeur through the
**built-in MCP script server that ships with Cascadeur 2026.2**.

There is **nothing to install inside Cascadeur**: no `user_scripts` copy, no
`settings.json` edits, no menu commands, no queue draining, no window-focus dance.
Requires Cascadeur 2026.2.3+, Python 3.11+ (`uvx` is enough), the MCP SDK 1.x
(`mcp>=1.0.0,<2`; the 2.x SDK renamed `FastMCP`) and an MCP client.

> **Cascadeur 2025.3.x is not supported in 1.0.** The file-queue 0.6 line is preserved
> at the [v0.6.0 release](https://github.com/figgiee/marionette/releases/tag/v0.6.0).

## Quickstart (three steps)

1. **Install marionette-mcp** in your MCP client's environment:

   ```bash
   uvx marionette-mcp                 # zero-install; or: pip install marionette-mcp
   ```

2. **In Cascadeur, once per launch:** open a scene, then **Window → Python Console**,
   paste and Execute the line that `marionette-bootstrap` prints:

   ```bash
   uvx marionette-bootstrap           # writes the bootstrap file and prints the line
   ```

   It looks like:

   ```python
   exec(open(r"C:\Users\<you>\AppData\Local\marionette-mcp\cascadeur_bootstrap.py").read())
   ```

   Event Log then shows:

   ```
   [marionette-mcp] script server ready at http://127.0.0.1:8765/mcp
   [marionette-mcp] interpreter keeper installed (10 ms); keep Cascadeur open
   ```

   The same file works after every Cascadeur restart — re-run that one line.

3. **In your MCP client:** register marionette-mcp.

   ```bash
   claude mcp add marionette-mcp -- uvx marionette-mcp       # Claude Code
   ```

   ```json
   // Claude Desktop — claude_desktop_config.json
   { "mcpServers": { "marionette-mcp": { "command": "uvx", "args": ["marionette-mcp"] } } }
   ```

   Cursor / Windsurf / VS Code: [docs/mcp_client_configs.md](docs/mcp_client_configs.md).

No `MARIONETTE_URL` needed: the bootstrap records the chosen port in
`%LOCALAPPDATA%\marionette-mcp\server.json` and `marionette-mcp` picks it up. Ask "what's in
my Cascadeur scene?". The **first tool call bootstraps marionette-mcp's ~70 KB in-app
runtime** into Cascadeur (slower); later calls are small JSON round trips. Failures:
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

### Why a bootstrap at all?

Cascadeur 2026.2's built-in script server runs its HTTP handler on a background
Python thread. Cascadeur's embedded interpreter keeps the GIL inside its Qt idle loop,
so that thread **starves whenever the app is idle** — the menu command prints
"listening", but connections sit unanswered and `/run` scripts never reach the idle
event they wait for. The bootstrap installs a 10 ms PySide timer that keeps the
interpreter ticking and drives `scene_idle`, which makes the server responsive and its
queue drain. This is a workaround for a 2026.2.3 limitation, contained in one
paste-once file; when Nekki fixes the idle loop, the built-in menu command alone will
suffice. Details: [docs/architecture.md](docs/architecture.md).

### Zero-touch option: the Cascadeur-side add-on

Nothing is wrong with a Cascadeur-side add-on — it is just not required. If you
prefer no per-session paste, install the optional **autostart** package:

```bash
uvx marionette-autostart --install
```

It writes a ~3-file `user_scripts/marionette_autostart` event package (plus one entry in
Cascadeur's `Python.Events`, backed up first) that starts the script server and keeper
whenever Cascadeur launches. Restart Cascadeur once after installing; after that no
console step is needed. Remove it with `uvx marionette-autostart --uninstall`.
The core integration stays install-free — the add-on is purely optional convenience.

## The brain: guide, API search and toolsets

The tools are the hands; these give the model the knowledge to use them well.

- **Server instructions.** Every client gets a short onboarding manual in the MCP
  handshake: what AutoPosing, AutoPhysics and the cleanup tools do, the order to work in,
  and the rules that keep motion from looking stiff.
- **`cascadeur_guide(topic)`** and the `cascadeur://guide/{topic}` resources: short
  explainers for `workflow`, `reference`, `autoposing`, `contacts` (fulcrums), `autophysics`,
  `collision`, `ik_fk`, `timing`, `api` and `troubleshooting`, each tied to the tools that
  act on it. Source: [`src/marionette_mcp/knowledge/`](src/marionette_mcp/knowledge/).
- **`search_cascadeur_api(query)` → `get_cascadeur_api(name)`**: search the `.pyi` stubs
  Cascadeur 2026.2+ ships in `resources/scripts/stubs`, and Nekki's bundled Python for real
  usage, then read exact signatures. Reads the install on this PC, so it always matches
  your Cascadeur version; Cascadeur does not need to be running.
- **Reference digests.** `digest_video` turns a reference video or image folder into one
  numbered sheet of the whole clip plus a timing chart (holds, fastest moments);
  `digest_take` does the same for motion in the scene (supports per frame, airborne spans,
  key pose candidates, centre of mass curve, root travel); `compare_digests` scores a take
  against a reference. The model reads the whole move at once and plans it before keying.
- **Toolsets.** Every tool is served from the start, as one list that does not change
  during a session. Clients with tool search, such as Claude Code, load a tool's definition
  only when the model needs it. `list_toolsets` maps the tools by job (`core`, `blocking`,
  `physics`, `takes`, `layers`, `selection`, `scene`, `review`, `unreal`, `raw`). For a
  client without tool search, `MARIONETTE_TOOLSETS=physics,takes` serves `core` plus those
  sets, fixed when the server starts.

## The tutorial benchmark

`marionette-bench` measures what matters: can the AI, through this server, get the
result a person gets by following Cascadeur's own tutorials? Each task in
[`src/marionette_mcp/bench/tasks/`](src/marionette_mcp/bench/tasks/) is one official tutorial.
The tutorial's finished animation is the bar.

```text
marionette-bench list                  # tasks, and what is still TODO in each
marionette-bench prepare walk_cycle    # download the tutorial, cut + digest its clips
marionette-bench run walk_cycle        # headless Claude animates a copy of the scene, then score
marionette-bench judge walk_cycle --run-dir <run>   # vision review against the rubric
```

`marionette-bench parity` runs smaller checks, one capability at a time, each taken from a
tutorial step a person does by hand (T1 reach, T2 crouch, T3 grounded physics, T4 jump
arc, T5 two-pose in-between, T6 penetration cleaning, T7 unbaking, T8 video mocap). Each
has a pass bar in centimetres and runs on its own copy of the Cascy sample; `--only T3 T4`
picks some. Results go to `parity.json` in the run folder. T7 and T8 need a Cascadeur
sign-in, which is optional, so signed out they are skipped and don't count.

A run is scored on four things:

- **Hard checks:** no floor penetration, no sliding feet, no held STEP jumps, no pops, a
  full physics pass, and a closed loop for cycles.
- **The reference match:** `compare_digests` against the tutorial's result (timing,
  supports, key poses, CoM range).
- **A side-by-side sheet:** the tutorial's frames on top, the AI's below.
- **What the agent did:** its tool calls, the guides it read, its errors and its cost.

Everything lands in `%LOCALAPPDATA%\marionette\bench\runs\<date>\<task>-<time>\` (`report.md`,
`scores.json`, `side_by_side.png`, `transcript.jsonl`). `MARIONETTE_BENCH_DIR` moves it: point it
under `%TEMP%` when the shell is sandboxed, because Cascadeur must be able to open the run's
scene, and a sandbox can hide files written under `%LOCALAPPDATA%`. Needs Cascadeur open, `ffmpeg`, the
`claude` CLI, and `yt-dlp` for `prepare`.

## Architecture

```
MCP client ──stdio──▶ marionette-mcp ──HTTP 127.0.0.1:<port>──▶ Cascadeur script server
                                                                │ scene_idle (driven
                                                                │ by marionette-mcp's 10 ms
                                                                │ QTimer keeper)
                                                                ▼
                                                       marionette_rt (in-app runtime)
                                                                │  csc.* / scene.*
                                                                ▼
                                                       the running Cascadeur scene
```

Cascadeur's script server exposes one primitive: run Python on the next
`scene_idle`, on the Qt main thread — a safe point for scene mutations. On the first
call marionette-mcp embeds `src/marionette_mcp/runtime/inapp.py` in a single expression, executes
it inside Cascadeur as private module `marionette_rt`, then sends compact
`{"command", "params"}` JSON through it. The runtime's SHA-256 is stamped in-app, so
an upgraded marionette-mcp re-bootstraps automatically instead of using stale handlers.

| Env var | Default | Meaning |
|---|---|---|
| `MARIONETTE_URL` | auto-discovered, else `http://127.0.0.1:8765` | Script server base URL. |
| `MARIONETTE_TIMEOUT` | `35` | Seconds the MCP server waits for a tool response (must stay above Cascadeur's ~30 s cap). |
| `MARIONETTE_SERVER_PORT` | `8765` | Preferred port the **bootstrap** tries first; it walks upward if taken. |
| `MARIONETTE_TOOLSETS` | `all` | Toolsets to serve, comma-separated (`core` is always included), fixed at start. Aliases `POPPET_TOOLSETS`, `CASCADEUR_MCP_TOOLSETS`. |
| `CASCADEUR_DIR` | auto-detected | The Cascadeur install whose stubs and scripts `search_cascadeur_api` reads. |

The `MARIONETTE_*` env names and the `marionette-mcp` / `marionette-bootstrap` console scripts
are kept as compatibility aliases (the project shipped as *marionette* before this
release); the Python package is still `marionette_mcp`.

## Tools

`run_autophysics` requests the native **Snap to Auto Physics** action. It returns
`status="requested"`, `completion_verified=false` and `converged=null`; inspect
native feedback and the resulting animation separately. Its legacy `timeout_sec`
argument is accepted but ignored. Stable key counts do not prove solver completion
or physical balance, and blocking Cascadeur's main thread can delay native work.

`set_controller_position` writes world `Position` by default, including native
Point controllers. Pass `local=True` for a joint's `Local Position` channel.

Verification legend: **live** = exercised end-to-end on Cascadeur 2026.2.3 during the
1.0 release verification ([report](docs/verification/)); **expected** = unit-tested and
statically verified against the 2026.2.3 stubs, not yet exercised live; **known
issue** = does not work on 2026.2.3 yet. Full results:
[docs/verification/](docs/verification/).

### Scene & objects

| Tools | Status |
|---|---|
| `get_scene_info()` | live — name, frame, object/layer counts (289 objects / 13 layers on Cascy) |
| `list_objects(name_contains?)` | live — id/name/type, optional substring filter |
| `get_current_frame()` / `set_current_frame(frame)` | live — playhead moves; readback applies on the next scene update |
| `get_object_transform(object_name, frame?, local?)` | live — position/rotation/scale |
| `get_object_hierarchy()` | live — id/name/parent/children |
| `list_object_attributes(object_name)` | live — discovery aid for `execute_csc_code` |

### Selection

| Tools | Status |
|---|---|
| `get_selection()` / `set_selection(names)` / `clear_selection()` | live — undo-wrapped |
| `selection_extend(names)` / `selection_subtract(names)` | live — set union / difference |
| `selection_filter(pattern, mode=contains\|prefix\|suffix\|regex)` | live |

### Pose & telemetry

| Tools | Status |
|---|---|
| `set_controller_position(controller_id, frame, x, y, z)` | live — writes a key, verified via readback |
| `set_controller_rotation(controller_id, frame, qx, qy, qz, qw)` | expected — same verified write path |
| `set_controller_scale(controller_id, frame, sx, sy, sz, local?)` | live |
| `read_telemetry(controller_ids, frames)` | live — position + Euler rotation |
| `read_telemetry_range(controller_ids, start, end, step?, local?)` | live — one update-graph walk |

### Layers & keyframes

`sample_motion(object_names, frame_start, frame_end, frame_step=1, local=False)`
reads up to 2048 object/frame transforms in one native update context. It leaves
the playhead unchanged and returns native scene units, with xyzw quaternions.
Use it to measure contact drift, root travel and joint discontinuities. It reads
the evaluated transform channels by default; it does not infer contacts, FPS,
physical balance or animation quality from those samples. Missing rotation or
scale channels are reported explicitly. Native channel behavior applies outside
the authored key range; use `list_layers` to inspect the scene range first.

| Tools | Status |
|---|---|
| `list_layers()` | live — id, name, object count, key count, visible/locked |
| `get_keyframes(layer_id, frame_start, frame_end)` | live — inclusive range |
| `add_keyframe(layer_id, frame)` / `remove_keyframe(layer_id, frame)` | live |
| `add_layer(name, parent_id?)` / `delete_layer(layer_id)` | live |
| `set_layer_visible(layer_id, visible)` / `set_layer_locked(layer_id, locked)` | live |
| `bake_range(layer_id, frame_start, frame_end)` | live |
| `get_active_layer()` / `set_active_layer(layer_id)` | live — mapped to the timeline layer selection |

### Solvers

| Tools | Status |
|---|---|
| `run_autoposing()` | live invocation — action fires on the current frame |
| `run_autophysics(timeout_sec=30.0)` | expected — not re-verified live; keep `timeout_sec` ≤ ~25 s under the script-server cap |

### Scene & FBX I/O

| Tools | Status |
|---|---|
| `save_scene(path)` | live — `view.Scene.save`, client waits for the file to hit disk |
| `load_scene(path)` | live — opened the 4 MB Cascy sample |
| `new_scene()` | live — created a fresh `untitled.casc` scene |
| `import_fbx(path, target=scene\|animation)` | expected — not exercised end-to-end |
| `export_fbx(path)` | live — dialog-free binary FBX (2.9 MB for Cascy) |

### Object edit & viewport

| Tools | Status |
|---|---|
| `delete_object(name)` | expected |
| `duplicate_object(name)` | live — Cascadeur's bundled duplicate command (two dispatches); geometry objects only, joints return a clear error |
| `undo()` / `redo()` | live — `Scene.Undo` / `Scene.Redo` |
| `screenshot_viewport(path?, wait_sec=10)` | live — asynchronous render, client waits for the PNG (2.2 MB for Cascy) |

### Escape hatches & diagnostics

| Tools | Status |
|---|---|
| `execute_csc_code(code)` | live — in-app Python via `marionette_rt`; `csc`, `scene`, `app` in scope |
| `call_action(action_id)` | live — any menu/toolbar action ID, fire-and-forget |
| `run_script(code)` | live — raw script-server pass-through, returns `{ok, value, messages, error}` |
| `get_script_server_status()` | live — `connected`, `url`, `server_version`, `runtime_version`, `python`, `has_scene`, or `error` |

Resource: `csc://schema` — live JSON of the connected Cascadeur's `csc.*` API surface
(106 KB on 2026.2.3), introspected at read time.

## Live verification

The 1.0 release was verified against a running Cascadeur 2026.2.3 with the Cascy
sample scene:

- `scripts/live_verify.py` — **45/45** end-to-end tool steps passed; read + mutation
  (including `duplicate_object`), export and screenshot all exercised. Report:
  [docs/verification/live-verify.json](docs/verification/live-verify.json).
- `scripts/live_e2e_mcp.py` — full **MCP stdio → marionette-mcp → Cascadeur** path: 45
  tools registered, status/scene/layers/frame/`run_script`/`execute_csc_code` passed.
  Transcript: [docs/verification/live-e2e-mcp.txt](docs/verification/live-e2e-mcp.txt).
- `python -m pytest tests` — 219 passed, 1 skipped; protocol tests run Cascadeur's
  *shipped* `script_server.py` offline with fake `csc`/`events`.
- **Optional add-on zero-touch:** installed `marionette-autostart`, relaunched
  Cascadeur cold with no console/menu action, and the server came up
  (`[marionette-mcp] autostart: script server ready` in the Event Log) with a working
  `ping`.
- **Independent validation:** current public implementations were re-cloned and
  re-inspected at their HEADs (commits in the report):
  [docs/research/independent-validation.md](docs/research/independent-validation.md).
- **Full capability proof:** every one of the 45 tools called through the real MCP
  stdio server (**63/63 calls passed**, including `duplicate_object`), with viewport
  screenshots of the visible effects, plus the FBX/.casc artifacts written and
  re-imported during the run: [docs/proof/](docs/proof/README.md).

## Known limitations

- **One console paste per Cascadeur launch** (see *Why a bootstrap at all?*).
- **~30 s per tool call** — Cascadeur's script server caps a request. Long solves or
  exports may need splitting or a retry; timeouts are not proof the operation failed.
- **AutoPhysics / FBX import** were not re-verified live in 1.0.

## Renamed: poppet / cascadeur-mcp is now marionette

The package is `marionette_mcp` (distribution `marionette-mcp`), the commands are
`marionette-mcp`, `marionette-bootstrap`, `marionette-autostart` and `marionette-bench`,
and settings are `MARIONETTE_*`. The old names keep working: `cascadeur-*` and `poppet-*`
commands, `python -m poppet_mcp.server`, and `POPPET_*` / `CASCADEUR_MCP_*` settings.
To move over: `pip install -e .` again in your checkout, run
`marionette-autostart --install` once (it removes the old `poppet_autostart` handler), and
point your MCP client at `marionette-mcp` when convenient. Saves now go to
`Documents/Cascadeur/marionette-projects`; earlier saves stay where they are.

## Migrating from 0.6 (file queue) to 1.0

1. Delete the old Cascadeur-side package (skip if you never used 0.6):
   `%LOCALAPPDATA%\Nekki Limited\Cascadeur\user_scripts\cascadeur-mcp\` and
   `...\user_scripts\poppet_events\`.
2. Optionally remove cascadeur-mcp entries from `Python.Path` / `Python.Commands` /
   `Python.Events` in Cascadeur's `settings.json` (harmless if left; no longer used).
   Restart Cascadeur once so the old menu commands disappear.
3. `uvx marionette-bootstrap` and run the printed line in Cascadeur's Python Console.
4. Keep your MCP client entry as-is. Tool names/parameters are unchanged; new tools are
   `get_script_server_status` and `run_script`.
5. Forget the old drain step, focus nudge and queue directories.

Cascadeur 2025.3.x users: stay on
[v0.6.0](https://github.com/figgiee/marionette/releases/tag/v0.6.0).

## Why marionette-mcp?

Cascadeur's built-in server exposes one tool (`run_script`) and two resources. marionette-mcp
adds the typed, verified layer: 45 named tools, a live API schema, structured errors,
and an in-app runtime that keeps handler logic out of prompts. Of the public Cascadeur
MCP servers surveyed in [docs/research/github-landscape.md](docs/research/github-landscape.md),
marionette-mcp is the only typed implementation built on the native server (the others ship
their own Cascadeur-side bridges).

## Docs

[USAGE.md](USAGE.md) · [TROUBLESHOOTING.md](TROUBLESHOOTING.md) ·
[docs/architecture.md](docs/architecture.md) ·
[docs/mcp_client_configs.md](docs/mcp_client_configs.md) ·
[docs/publishing.md](docs/publishing.md) ·
[docs/research/](docs/research/README.md) ·
[independent validation](docs/research/independent-validation.md). License: MIT — see [LICENSE](LICENSE).
marionette-mcp is independent of Nekki; Cascadeur is a trademark of Nekki Limited.
