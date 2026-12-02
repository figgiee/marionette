# AutoPosing

**What it is.** A neural network that predicts a natural full-body pose from a handful of
controller points. When an animator drags a hand in the viewport with AutoPosing on, the
spine, shoulders, elbows, knees and head follow the way a person would move. It is the main
reason hand-made Cascadeur poses look human instead of robotic.

## What works from a script (checked live on 2026.2.3, 2026-12-02)

**AutoPosing does not re-pose the body from a script yet.** Its controllers are tool
objects (`csc.domain.Tool_object_id`) that the Python API cannot list or move.
`set_controller_position` moves a rig point, not an AutoPosing controller, so:

- Moving `hand_MainPoint_r` up 30 cm bent the elbow; the chest, pelvis, head and clavicles
  moved 0 cm. `run_autoposing()` changed nothing, and `AutoPosingTool.Update` put the hand
  back where it was.
- Moving the pelvis down 25 cm dragged the torso down upright (no hip hinge), pushed the
  knees past the toes and slid the feet.
- Locks (`AutoPosingTool.SwitchLock`) act on a selected AutoPosing controller, so from a
  script they change nothing.

So don't pose by moving one main point and calling `run_autoposing()`: you get an arm
moving on a statue.

## How to get whole-body poses instead

1. **Start from real motion** (mocap, a library clip, an imported take) and edit it. See
   `cascadeur_guide("reference")`.
2. **Key a few whole-body poses, then let Cascadeur's AI fill between them.** Select the
   interval with at least 2 key frames (`select_interval`), then
   `run_action("View.Inbetweening_RunMotionGeneration")`. It moves the whole body (about
   15 s for 60 frames) and logs "Root motion: done". `View.Inbetweening_Run` is the plain
   AI inbetweening between keys. Render and compare with the keys you set.
3. **Exact whole-body placement:** `block_poses` (toolset `blocking`) solves every point
   from geometry. It is precise but reads stiff; keep keys few, use FK on swinging limbs
   and finish with a physics pass.
4. **Move body parts together.** If you move the pelvis, move the chest and head with it,
   and put planted feet back where they were. Then check with a render.
5. If the user is at the PC, the best poses still come from dragging AutoPosing
   controllers in the viewport by hand.

## The points

The rig's AutoPosing inputs are named by an `AutoPosingLink` behaviour on each point:
main points (`pelvis`, `chest`, `head`, `hand_r`, `foot_l`, ...), additional points
(`pelvis_add`, `hand_add_r`, `calf_add_l`, ...), direction points (`hand_dir_r`,
`head_dir`, `toe_dir_l`) and boxes (`box_hand_r`, fingers). Animate the main points.

## Gotchas

- `run_autoposing()` acts on the current frame and does not interpolate between keys.
- Lock state cannot be read from Python on 2026.2.3.
- Commands that add constraints or noise refuse AutoPosing controllers ("Command can't be
  applied to AutoPosing controllers").
