# Tools

marionette-mcp registers its tools in toolsets. A client starts with `core`, the animation loop.
The model can call `list_toolsets` and `enable_toolset(name)` to turn on more mid-session,
or set `MARIONETTE_TOOLSETS=all` (or a comma-separated list) to start with more.

98 tools in 10 toolsets. Descriptions are the first line of each tool's docstring;
full parameters are in the MCP schema your client receives.

## `core` (35)

The animation loop: link check, scene files, reference digests, AutoPosing, contacts, physics pass, lint, render, audit, export, the guide and API search.

| Tool | What it does |
|---|---|
| `cascadeur_preflight` | Run before any Cascadeur work: link, scene, runtime version and account state. |
| `get_scene_info` | Get scene summary: name, frame range, current frame, object and layer counts. |
| `use_scene` | Pin every pipeline tool to the open scene (tab) named `scene_name`. |
| `save_scene` | Save the current scene, filed under a name that says what it is. |
| `load_scene` | Open a `.casc` file in a new tab, or switch to its tab when it is already open. |
| `undo` | Invoke Cascadeur's undo (`Scene.Undo`). |
| `list_objects` | List scene objects as `{id, name, type}`, optionally filtered by substring. |
| `set_current_frame` | Move the playhead to `frame`. |
| `keys_report` | Key counts per layer and interpolation counts, plus the clip length. |
| `set_controller_position` | Set world Position at `frame` (creates a key); local=True selects Local Position. |
| `set_controller_rotation` | Set a controller's rotation as a quaternion `(x, y, z, w)` at `frame`. |
| `drag_controller` | Drag one AutoPosing controller the way an animator does, so the whole body follows. |
| `set_interpolation` | Set the in-between type for the sections that start at `frames`, on every layer. |
| `select_interval` | Select frames `first`..`last` on every animation layer of the timeline. |
| `setup_contacts` | Set up hand and foot contacts for AutoPhysics in one call. |
| `lint_take` | Check a blocked take for physically impossible motion before running physics. |
| `measure_motion` | Per-frame world positions and speeds of named points, plus ground contact. |
| `physics_pass` | Run Cascadeur's physics tools and report what they changed. |
| `render_frames` | Render a frame range to PNG stills, then an MP4 and a contact sheet, outside Cascadeur. |
| `digest_video` | Digest a reference video or image folder whole: one numbered sheet plus a timing chart. |
| `digest_take` | Digest the motion in the scene whole: supports, phases, key poses and curves. |
| `compare_digests` | Score a take against a reference, from two `digest.json` files. |
| `take_audit` | Check the visible take for what reads as wrong in the game, and record the result. |
| `pass_status` | Which steps of the full Cascadeur pass are missing (pinned scene, else the visible tab). |
| `export_fbx` | Export the current scene to a binary FBX (baked animation, Y-up). |
| `list_dialogs` | Visible Cascadeur dialogs and their button labels (a dialog can block script actions). |
| `answer_dialog` | Press `button` in the visible dialog titled `title`. Use list_dialogs first. |
| `list_actions` | Cascadeur's menu and toolbar actions (about 220), optionally filtered by substring. |
| `run_action` | Run any Cascadeur action, optionally on a selection and at given frames. |
| `execute_csc_code` | Execute Python in Cascadeur's embedded interpreter (typed escape hatch). |
| `cascadeur_guide` | How Cascadeur works and how to use it well. Read before using a feature you don't know. |
| `search_cascadeur_api` | Search Cascadeur's own Python API before writing `execute_csc_code`. |
| `get_cascadeur_api` | Exact signatures and docstrings for one module, class or function in Cascadeur's API. |
| `list_toolsets` | The tool sets of marionette-mcp, which are on, and the tools in each. |
| `enable_toolset` | Turn on a tool set (see `list_toolsets`) so its tools appear. `all` turns on every set. |

## `blocking` (14)

Exact pose placement and reads: whole-body pose specs, AutoPosing locks, rest poses, rig audit, fingers, telemetry and motion sampling.

| Tool | What it does |
|---|---|
| `block_poses` | Block key poses from compact specs and key them on the open rig. |
| `block_walk_cycle` | Block a whole walk cycle on the spot in one call, sized to the open rig. |
| `set_pose_keys` | Key world positions for named controller points: `{frame: {point: [x, y, z]}}`. |
| `autoposing_locks` | Which AutoPosing points are locked on `frame` (default: the current frame). |
| `lock_controllers` | Lock (or unlock) AutoPosing points on `frame` so they stay put while others are dragged. |
| `get_rig_rest` | World positions of the rig's controller points (and joints) at `frame`. |
| `rig_audit` | Audit the open scene's rig before posing or exporting. |
| `pose_fingers` | Key a hand shape on `side` (`"l"`/`"r"`) at `frames`. |
| `capture_finger_rest` | Save every finger controller's local rotation at `frame` as a rest pose for |
| `set_controller_scale` | Set a controller's scale at `frame` (useful for stretchy IK targets). |
| `read_telemetry` | Read position + rotation of controllers at specific frames. |
| `read_telemetry_range` | Read controller transforms across a frame range in one update-graph walk. |
| `sample_motion` | Sample named objects over an inclusive frame range without moving the playhead. |
| `get_object_transform` | Read Position + Rotation + Scale for one object at `frame`. |

## `physics` (8)

Fine control of contacts and AutoPhysics: per-point physics/IK properties, fulcrum spans, per-frame AutoPhysics weights, physics settings panels, box obstacles.

| Tool | What it does |
|---|---|
| `get_point_physics` | Physics and IK properties of controller points (hands, feet, balls) at `frame`. |
| `set_point_physics` | Set one physics/IK property on controller points. |
| `set_fulcrum_spans` | Pin contacts: turn each point's fulcrum on for the given frame spans, off elsewhere. |
| `set_autophysics_frames` | Per-frame AutoPhysics weights on the rig's Center of mass. |
| `get_physics_settings` | Read Cascadeur's settings panels for this scene. |
| `set_physics_setting` | Change one row of the physics or scene settings panel for this scene. |
| `add_box_obstacle` | Add a box obstacle (vault box, wall, rail block) to the scene, in cm. |
| `run_autophysics` | Request native Snap to Auto Physics; completion is not verified. |

## `takes` (5)

Whole-take edits: retime, mirror, copy between rigs, unbake, time warps.

| Tool | What it does |
|---|---|
| `retime_take` | Stretch or compress the whole take's timing; fulcrum spans move with it. |
| `mirror_take` | Mirror the take left to right: lead foot and hand swap sides. |
| `copy_take` | Copy a take from one open scene's rig onto another's (for example Quinn to Ada). |
| `unbake_take` | Turn a baked take (a key on every frame) into a few key poses with interpolation. |
| `retime_keys` | Move the take's key frames through a time warp, keeping every key's pose. |

## `layers` (11)

Animation layers and raw keyframes.

| Tool | What it does |
|---|---|
| `list_layers` | List animation layers with their ids, names and keyframe counts. |
| `get_keyframes` | Return the keyframe frames on `layer_id` inside the inclusive range. |
| `add_keyframe` | Add a keyframe on `layer_id` at `frame` using fixed interpolation. |
| `remove_keyframe` | Remove the keyframe at `frame` on `layer_id`. |
| `bake_range` | Bake per-frame keys across an inclusive range on `layer_id`. |
| `add_layer` | Create a new animation layer under the scene root (or `parent_id`). |
| `delete_layer` | Delete an animation layer by id. |
| `set_layer_visible` | Show/hide an animation layer. |
| `set_layer_locked` | Lock/unlock an animation layer against edits. |
| `get_active_layer` | Return the timeline layer selection (layer-editor semantics). |
| `set_active_layer` | Select a single timeline layer (see `get_active_layer`). |

## `selection` (6)

Read and change the selection.

| Tool | What it does |
|---|---|
| `get_selection` | List the currently selected objects/controllers (id, name, type). |
| `set_selection` | Replace the current selection with the given object names. |
| `clear_selection` | Clear the current object selection. |
| `selection_filter` | Replace the selection with objects whose name matches `pattern`. |
| `selection_extend` | Add names to the current selection (set union); reports `missing` names. |
| `selection_subtract` | Remove names from the current selection (set difference). |

## `scene` (9)

Scene management and object inspection: new scene, tabs, FBX import, hierarchy, attributes, delete and duplicate.

| Tool | What it does |
|---|---|
| `new_scene` | Create a fresh empty scene. |
| `close_spare_tabs` | Save every open scene, then list the spare tabs (and close them when that is on). |
| `import_fbx` | Import an FBX file. |
| `get_object_hierarchy` | Return the object hierarchy as `{id, name, parent_id, child_ids}` rows. |
| `list_object_attributes` | List every attribute node on an object's root group. |
| `delete_object` | Delete an object (and its subtree) by name. |
| `duplicate_object` | Duplicate an object and return the newly created object names. |
| `get_current_frame` | Return the playhead frame index. |
| `redo` | Invoke Cascadeur's redo (`Scene.Redo`). |

## `review` (3)

Viewport camera and stills: viewport mode and camera, screenshots, contact sheets.

| Tool | What it does |
|---|---|
| `set_viewport` | Set the active viewport's visualiser mode, camera and current frame. |
| `make_contact_sheet` | Tile images into one contact sheet PNG, read left to right, top row first. |
| `screenshot_viewport` | Capture the 3D viewport to a PNG and return the written path/size. |

## `unreal` (3)

Unreal round trip: upright UE clip import, joints-only export, game-camera review sheet.

| Tool | What it does |
|---|---|
| `import_ue_clip` | Import an Unreal-exported animation FBX onto an Unreal rig so it lands upright. |
| `export_ue_clip` | Export the visible tab's skeleton animation (joints only) to a binary FBX for Unreal. |
| `review_sheet` | Paired review sheet: the game's camera on the top row, a side view below. |

## `raw` (4)

Low-level escape hatches: raw script server calls, link status, actions by ID.

| Tool | What it does |
|---|---|
| `run_script` | Run raw Python inside Cascadeur and return the script server's raw reply. |
| `get_script_server_status` | Check the marionette-mcp <-> Cascadeur link and report both sides' versions. |
| `call_action` | Invoke any Cascadeur menu/toolbar action by its ID. |
| `run_autoposing` | Run the AutoPosing action on the current frame. |

## Resources

- `csc://schema`: the connected Cascadeur's `csc.*` API surface, introspected when read.
- `cascadeur://guide/{topic}`: the same short guides as `cascadeur_guide(topic)`.
