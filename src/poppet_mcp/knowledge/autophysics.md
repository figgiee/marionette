# AutoPhysics

**What it is.** Cascadeur simulates a physically correct version of your animation, shown as
a green "ghost" character. It keeps your poses as close as it can while fixing what physics
would not allow: the centre of mass path, balance over the supports, momentum, ballistic
flight in jumps, and body rotation. **Snap** copies the green result into your animation.

**What it needs from you.**
1. Contacts (fulcrums) on the frames where hands or feet carry weight. See `contacts`.
2. Blocking that is roughly possible. AutoPhysics corrects; it cannot invent a jump arc from
   poses that hang in the air. Run `lint_take` first.
3. An interval: select the frames to work on (`select_interval`) when you only want part.

## The steps (tool: `physics_pass`)

| Step | Cascadeur action | What it does |
|---|---|---|
| `autophysics_on` | `AutoPhysicsTool.Switch Auto Physics` | Turn AutoPhysics on and solve (toggle) |
| `autophysics_snap` | `AutoPhysicsTool.Snap to Auto Physics` | Write the green result into the animation. Dialog: `only_keys` (keep key structure, for blocking) or `all_frames` (bake every frame, for mocap and finals) |
| `collision_cleaning` | `View.FixCollisions` | Push limbs out of the body and out of collision geometry |
| `fulcrum_motion_cleaning` | `View.FixFoot` | Remove sliding inside fulcrum spans |
| `freeze_physics` | `Switch Frozen Auto Physics` | Freeze the current physics result |

A full pass is `["autophysics_on", "autophysics_snap", "collision_cleaning"]`. Completion is
read from Cascadeur's own log ("Autophysics core finished"), and the reply reports how far each
sampled point moved (`max_change_cm`).

## Tuning (per frame, on the Center of mass): `set_autophysics_frames`

- `priority_frame`: keep the pose on this frame exactly (e.g. the jump apex pose you love).
- `frame_weight`: how strongly to respect your pose on a frame.
- `vertical_jerk` / `horizontal_jerk`: limit sudden centre-of-mass changes.
- `rotation_blending`: blend physics rotation with yours.

Scene-wide modes live in the physics settings panel (`get_physics_settings("physics")`):
Physics corrector, Smooth trajectory, Smooth rotation, Compensation motion, Separation of motion,
Secondary motion and Penetration cleaning, each with an alpha.

## Jumps and flips

The Ballistic Trajectory tool shows the true parabola for airborne frames
(`BallisticTrajectoryTool.Ballistic trajectory`, `... Snap centers of mass to selected
trajectory`). Use it when a jump floats or drops too fast.

## Reading the result

- A big `max_change_cm` on a point means physics disagreed with your pose there. Look at that
  frame: usually a missing contact or an impossible pose.
- Render before and after with the same camera. Judge by eye.
- If it got worse: `undo`, fix contacts or blocking, run again. Don't stack passes.

## Gotchas

- `run_autophysics` (old tool) only *requests* a snap and cannot confirm completion; prefer
  `physics_pass`.
- The snap dialog blocks scripts until answered; `physics_pass` answers it.
- Long solves run on Cascadeur's main thread. Work on intervals for long takes.
