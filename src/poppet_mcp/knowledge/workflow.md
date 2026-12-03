# How an animator works in Cascadeur (and how you should)

Cascadeur is a physics-aware keyframe animation tool. Its value is three engines that do
the hard parts for you: **AutoPosing** (a neural net builds a natural body from a few
points), **AutoPhysics** (makes the motion physically believable: balance, momentum,
ballistic flight) and the **cleanup tools** (foot sliding, collisions). Your job is to
*direct* those engines, not to replace them by computing every joint yourself.

## The loop

1. **Check the link and the rig.** `cascadeur_preflight`, then `rig_audit` once per rig.
   File the scene before big edits with `save_scene(project="cascy-walk-cycle",
   take="blocking")`, and pass `new_version=True` before a risky step, so every experiment
   is undoable. Put renders and exports in the folders the reply names (`put_files_here`).
2. **Get a motion source.** Prefer, in order:
   a. an existing clip (library, mocap, FBX via `import_fbx` / `import_ue_clip`);
   b. AI motion generation (`View.Inbetweening_RunMotionGeneration`) between a few whole-body
      keys, as a rough start: it moves the keys too, and does not keep a loop closed.
      (Cascadeur's video mocap needs a sign-in; this setup runs signed out.)
   c. hand-blocked key poses (below).
   A clip you edit almost always looks better than motion invented from numbers.
   With a reference (video, images, mocap), digest it whole first (`digest_video`,
   `digest_take`) and write the plan for every key pose and contact. See
   `cascadeur_guide("reference")`.
3. **Block key poses, sparsely.** Key only the storytelling poses (contact, down, passing,
   up, anticipation, apex, landing), as whole-body poses. Pose them with
   `drag_controller` (it drags AutoPosing controllers, so the whole body follows); read
   `cascadeur_guide("autoposing")` first. Then let Cascadeur's
   AI fill between the keys (`View.Inbetweening_Run` on an interval with 2+ keys; it keeps
   the keys as they are). Not on a walk or run in place: the AI fill plants feet in the
   world, so a treadmill foot holds and snaps; leave that on Bezier. Review blocking with STEP interpolation, then switch to BEZIER. With
   `block_poses`, read `cascadeur_guide("posing")` first: the spine twist, the lean and the
   arm swing are optional keys, and it shows how to close a loop before the physics pass.
4. **Timing.** Spacing sells weight. Fewer frames = fast and light, more = slow and heavy.
   Ease in and out of holds; arcs for swinging limbs (FK keys). See `cascadeur_guide("timing")`
   and `cascadeur_guide("ik_fk")`.
5. **Contacts.** Tell Cascadeur which hand or foot carries weight on which frames
   (`setup_contacts`). AutoPhysics treats those as supports. See `cascadeur_guide("contacts")`.
6. **Lint before physics.** `lint_take` catches sliding planted feet and impossible airborne
   arcs. Fix those first: AutoPhysics cannot rescue impossible blocking. A walk or run on the
   spot is recognised by itself (`in_place_detected`; pass `in_place=True` to say so): the
   planted foot glides back on purpose there, and the lint checks it against a steady glide
   instead of calling every step a slide.
7. **Physics pass.** `physics_pass(steps=["autophysics_on", "autophysics_snap",
   "collision_cleaning"])`, then `fulcrum_motion_cleaning` if feet still slide (never on a walk in place: it
   pins the gliding feet to the world).
   See `cascadeur_guide("autophysics")` and `cascadeur_guide("collision")`.
8. **Look at it.** `render_frames(... contact_sheet_every=...)` or `review_sheet`, from a side
   and a three-quarter view. Numbers passing is not the same as motion reading well. With a
   reference, `digest_take` the result and `compare_digests` it against the reference.
9. **Audit and export.** `take_audit`, `pass_status`, then `export_fbx` / `export_ue_clip`.
   Exports refuse until contacts, physics and an audit ran after the last edit.

## Golden rules

- **Don't key every controller on every frame.** Dense keys are stiff and leave AutoPhysics
  nothing to improve. A few strong poses + interpolation + physics looks alive.
- **Don't key every point on every frame.** `block_poses` / `set_pose_keys` write every point
  from geometry: use them for a few key poses, not for every frame, and let AI motion
  generation and AutoPhysics fill and fix the rest.
- **One change, then look.** Render after each physics or cleanup step; compare with the last.
- **Checkpoint first.** Save a copy before physics, unbaking or retiming; `undo` exists but a
  saved copy survives a crash.
- **Read before you write.** Use `get_scene_info`, `keys_report`, `get_point_physics` rather
  than assuming state.
- **Unknown API? Look it up.** `search_cascadeur_api("...")`, then `get_cascadeur_api("...")`
  for the exact signature, before writing `execute_csc_code`. Never guess method names.

Units: centimetres, Y up, the character faces +Z in its rest pose, its left is +X.
