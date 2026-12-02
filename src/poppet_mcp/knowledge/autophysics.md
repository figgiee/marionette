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
| `autophysics_on` | `AutoPhysicsTool.Switch Auto Physics` | Turn AutoPhysics on and solve. The action toggles; the step toggles back if it was already on |
| `autophysics_snap` | `AutoPhysicsTool.Snap to Auto Physics` | Write the green result into the animation. Dialog: `only_keys` (keep key structure, for blocking) or `all_frames` (bake every frame, for mocap and finals) |
| `collision_cleaning` | `View.FixCollisions` | Push limbs out of the body and out of collision geometry |
| `fulcrum_motion_cleaning` | `View.FixFoot` | Remove sliding inside fulcrum spans. It pins the foot to the world: never on a walk in place, whose feet must glide back with the floor (measured: feet moved up to 39 cm and the loop broke) |
| `freeze_physics` | `Switch Frozen Auto Physics` | Freeze the current physics result |

A full pass is `["autophysics_on", "autophysics_snap", "collision_cleaning"]`, which is the
default. Snap with AutoPhysics off writes nothing (the log says "No working Autophysics");
`physics_pass` then switches it on and snaps again (`recovered` in the step). Completion is
read from Cascadeur's own log ("Autophysics core finished"), and the reply reports how far each
sampled point moved (`max_change_cm`). On a 61-frame clip the full pass took about 10 s.

## Tuning (per frame, on the Center of mass): `set_autophysics_frames`

- `priority_frame`: keep the pose on this frame exactly (e.g. the jump apex pose you love).
- `frame_weight`: how strongly to respect your pose on a frame.
- `vertical_jerk` / `horizontal_jerk`: limit sudden centre-of-mass changes.
- `rotation_blending`: blend physics rotation with yours.

Scene-wide modes live in the physics settings panel (`get_physics_settings("physics")`):
Physics corrector, Smooth trajectory, Smooth rotation, Compensation motion, Separation of motion,
Secondary motion and Penetration cleaning, each with an alpha. `physics_pass` leaves them as
the scene has them. Read them before you conclude a mode is off: the Cascy sample scene has
every one on at alpha 50, Secondary motion included.

Secondary motion is not a way to loosen keyed limbs. Each point also has a `SecondaryMotion`
behaviour (`local_blending`, `global_blending`, `damping`, `air_friction`; on Cascy arms and
feet 10 / 0 / 10 / 0, head and chest 100 / 0 / 0 / 0). On a walk with arm keys every 2 to 6
frames, going from the defaults to alpha 100 with damping and blending 0 on both arms and the
head changed the baked motion by less than 0.1 cm (live, 2026-12-02). Follow-through on keyed
arms has to be in the keys: offset the elbow and the wrist in time.

## Jumps and flips

The Ballistic Trajectory tool shows the true parabola for airborne frames. Its action IDs
(`BallisticTrajectoryTool.Ballistic trajectory` and others) were not registered by script on
2026-12-02, so check jumps from numbers instead: `lint_take` compares each airborne phase with
the ballistic rise, and `set_autophysics_frames` with AutoPhysics fixes the flight. Use it when
a jump floats or drops too fast.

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
