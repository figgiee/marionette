# Cascadeur's Python API (csc) for execute_csc_code

Use the typed tools first. Drop to `execute_csc_code` only when no tool covers the job.

## Find the API before you call it

1. `search_cascadeur_api("fulcrum")`: searches the `.pyi` stubs Cascadeur ships in
   `resources/scripts/stubs` (new in 2026.2) and, with `kind="scripts"`, Nekki's own ~20k lines
   of bundled Python in `resources/scripts/python` (real usage examples).
2. `get_cascadeur_api("csc.model.ModelEditor")`: the exact signatures and docstrings for one
   class, module or function.
3. The `csc://schema` resource: the live API surface of the running build.

Never invent a method name. If search finds nothing, the API probably does not exist and the
feature is reachable only as an action (`list_actions`, `run_action`).

## Shape of the API (from Cascadeur's docs)

- **Application level:** `csc.app.get_application()` → `Application` (scene tabs, dialogs,
  settings), `ToolsManager` (tools by name), action manager (`call_action(id)`).
- **Scene level:** `csc.domain.Scene`, with `csc.model` (`ModelEditor`, `BehaviourEditor`),
  `csc.update` (node editor, edit mode only), `csc.layers.Editor` (timeline layers), and
  `csc.domain.assets.AssetsManager` (meshes).
- **Every change goes through a modify call** so it lands in undo history:
  `scene.modify(name, fn(model, update, scene))`,
  `scene.modify_with_session(name, fn(model, update, scene, session))`,
  `scene.modify_update(name, fn(model, update, scene_updater))`.

## Rules that prevent crashes and hangs

- Code runs on Cascadeur's main (Qt) thread. Keep each call short; the script server gives up
  after about 30 s. Split long loops into several calls.
- Never `time.sleep` or poll inside Cascadeur code; it freezes the app.
- Don't call native video export from script (`play_to_video_file` crashed 2026.2.3); use
  `render_frames`.
- A dialog left open blocks later actions: `list_dialogs`, then `answer_dialog`.
- Save a copy before risky code. `undo` covers modify calls, not file operations.
- Coverage is uneven (Nekki's own words): most of the API is rigging; many animation features
  exist only as actions.
