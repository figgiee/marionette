# Migrating from older versions

## From poppet / cascadeur-mcp

The package is `marionette_mcp` (distribution `marionette-mcp`), the commands are
`marionette-mcp`, `marionette-bootstrap`, `marionette-autostart` and `marionette-bench`,
and settings are `MARIONETTE_*`. The old names keep working: `cascadeur-*` and `poppet-*`
commands, `python -m poppet_mcp.server`, and `POPPET_*` / `CASCADEUR_MCP_*` settings.

To move over:

1. Reinstall: `uv tool install --force git+https://github.com/figgiee/marionette`
   (or `pip install -e .` again in a checkout).
2. If you use the autostart add-on, run `marionette-autostart --install` once. It removes
   the old `poppet_autostart` handler so Cascadeur never runs two bootstraps.
3. Point your MCP client at `marionette-mcp` when convenient.

Saves now go to `Documents/Cascadeur/marionette-projects`; earlier saves stay where they are.

## From 0.6 (file queue) to 1.0

1. Delete the old Cascadeur-side package (skip if you never used 0.6):
   `%LOCALAPPDATA%\Nekki Limited\Cascadeur\user_scripts\cascadeur-mcp\` and
   `...\user_scripts\poppet_events\`.
2. Optionally remove cascadeur-mcp entries from `Python.Path` / `Python.Commands` /
   `Python.Events` in Cascadeur's `settings.json` (harmless if left; no longer used).
   Restart Cascadeur once so the old menu commands disappear.
3. Run `marionette-bootstrap` and paste the printed line into Cascadeur's Python Console.
4. Keep your MCP client entry as it is. Tool names and parameters are unchanged; new tools
   are `get_script_server_status` and `run_script`.
5. Forget the old drain step, focus nudge and queue directories.

Cascadeur 2025.3.x users: stay on
[v0.6.0](https://github.com/figgiee/marionette/releases/tag/v0.6.0).
