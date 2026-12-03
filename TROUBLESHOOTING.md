# Troubleshooting

Start here: `get_script_server_status()` in your MCP client tells you whether the
marionette-mcp side can see Cascadeur, and which URL/runtime version it is using.

## "not reachable" / connection refused

The MCP client can't reach Cascadeur's script server.

1. Is Cascadeur 2026.2.3+ running with a **scene open**?
2. Did you run the bootstrap in **Window → Python Console** this Cascadeur session?

   ```bash
   marionette-bootstrap               # prints the exact exec(open(...)) line
   ```

   Event Log should show:

   ```
   [marionette-mcp] script server ready at http://127.0.0.1:8765/mcp
   [marionette-mcp] interpreter keeper installed (10 ms); keep Cascadeur open
   ```

3. If `[marionette-mcp] bootstrap failed` appears, read the traceback below it. The most
   common cause is that `%LOCALAPPDATA%\marionette-mcp\` is not writable for the
   Cascadeur process; run `marionette-bootstrap --write <a path you own>` and paste
   that file's line instead.

## The server says "listening" but every call times out

This is the 2026.2.3 embedded-Python limitation marionette-mcp's bootstrap exists for:
Cascadeur holds the GIL in its Qt idle loop, so the built-in server's background
thread can't accept or answer requests while the app is idle. Symptom: Event Log says
`[Cascadeur MCP] listening at ...`, but connections hang and the port's accept queue
eventually stops accepting new ones.

Fix: run the bootstrap (it installs the 10 ms PySide keeper timer). If you started the
server from **Scripts → MCP → Start script server** instead, the bootstrap will stop it
and restart it on a hosted port; run the bootstrap line.

## Another program owns port 8765

Symptom: `get_script_server_status()` reports a protocol error, or `/health` returns
something that isn't `{"ok": true, "version": ...}`. On Windows, Cascadeur's
`SO_REUSEADDR` listener can even appear to start while the other program keeps
answering the port.

Fix: run the bootstrap. It walks upward from 8765 to the first free port, starts
Cascadeur's server there, and writes `%LOCALAPPDATA%\marionette-mcp\server.json` so
`marionette-mcp` finds it. If the port changes later, the file is updated on every
bootstrap run. To start from a preferred port:

```powershell
$env:MARIONETTE_SERVER_PORT = "8766"
marionette-bootstrap
```

## Timeouts on a single tool call

Cascadeur's script server allows a request ~30 s between the HTTP call and the next
`scene_idle` execution. A handler that runs longer looks like a timeout even though it
may still finish in-app. marionette-mcp raises `CascadeurTimeout` with that explanation.

- Read state back before retrying a mutation.
- `run_autophysics(timeout_sec=...)` — keep the budget at ~25 s or less and poll.
- Large FBX exports may need splitting or a retry.

## In-app tracebacks

A tool error that includes `In-app traceback:` came from Python inside Cascadeur —
that's the real error location. Cascadeur's own log at
`%LOCALAPPDATA%\Nekki Limited\Cascadeur\logs\cascadeur_log.log` often has more context
(including `scene.modify*` callback failures, which Cascadeur logs but does not raise).

## Stale runtime after upgrading marionette-mcp

Not a thing to fix: the in-app runtime is stamped with the SHA-256 of its exact source.
When the client ships a different runtime, the next call re-bootstraps automatically.
After upgrading marionette-mcp you can keep Cascadeur open. If a tool errors with a bootstrap
marker error, restart Cascadeur and re-run the bootstrap line.

## "no scene" / handlers fail on scene state

Most tools need an open scene. `get_script_server_status()` reports `has_scene`; open
a scene in Cascadeur before calling scene tools.

## Duplicate object reports a clean error

`duplicate_object` uses Cascadeur's own bundled duplicate command (in two dispatches:
select, then duplicate). It works for geometry objects (`*_Box`, meshes). Selecting a
plain joint (e.g. `pelvis`) makes the bundled command reject the operation; pick a
geometry object such as `pelvis_Box` instead. This is a Cascadeur command limitation,
not a Marionette failure.

## Zero-touch autostart (optional)

```bash
marionette-autostart --install    # writes user_scripts/marionette_autostart
marionette-autostart --status
marionette-autostart --uninstall  # restart Cascadeur afterwards
```

Restart Cascadeur once after installing. On launch the Event Log shows
`[marionette-mcp] autostart: script server ready`. If it does not, check
`%LOCALAPPDATA%\marionette-mcp\cascadeur_bootstrap.py` exists and that
`Python.Events` in `settings.json` contains `marionette_autostart` (a backup of
`settings.json` is written next to it).

## The client doesn't list marionette-mcp

- Run the same command your client runs (`marionette-mcp`) from a terminal; a client
  configured with a different Python environment won't see the package.
- `uv tool install git+https://github.com/figgiee/marionette` puts `marionette-mcp` on
  your PATH; for local development use
  `python -m marionette_mcp.server` with an absolute interpreter path.
- MCP client logs (Claude Desktop: `%APPDATA%\Claude\logs\`) show handshake errors.

## Removing marionette-mcp

Nothing is installed into Cascadeur, so there is nothing to uninstall there. Stop using
`marionette-mcp` in your client config; the bootstrap's only artefacts are the file it
writes and `%LOCALAPPDATA%\marionette-mcp\server.json`.
