# AutoPosing

**What it is.** A neural network that predicts a natural full-body pose from a handful of
controller points. When an animator drags a hand in the viewport with AutoPosing on, the
spine, shoulders, elbows, knees and head follow the way a person would move. It is the main
reason hand-made Cascadeur poses look human instead of robotic.

## What works from a script (checked live on 2026.2.3, 2026-12-02)

**`drag_controller` is the way to pose with AutoPosing.** It does what an animator does:
picks the AutoPosing controller of one point and drags it in the viewport, with events made
inside Cascadeur (the user's real mouse and keyboard are not touched). The neural net then
re-poses the whole body. Checked live: dragging the right hand up 20 cm also moved the
chest, the forearm, the other arm and the head, and left the feet planted.

```
drag_controller("hand_MainPoint_r", delta=[0, 25, 10], frame=0)
drag_controller("pelvis_MainPoint", to=[0, 70, 0], frame=12)
```

- It keys the frame first: a drag only edits a keyed frame.
- Cascadeur can stay behind other windows while it runs. Only a minimised window or an
  open Cascadeur dialog stops it (the reply quotes the dialog; `answer_dialog` closes it).
  (Checked live: 4 of 4 background drags on a keyed frame re-posed the body; a drag on
  a frame without a key did nothing.)
- It turns the camera side-on to the move for the drag, then puts the camera back.
- Read the reply. `reached` and `error_cm` say how close the point landed, `body_followed`
  lists the other points that moved. `dragged: false` comes with a `why`.
- One point per call. Build a pose from 2 to 4 drags (pelvis first, then hands or feet),
  then look at it with `review_sheet`.
- The camera is chosen so no other controller sits under the click (from the front the
  pelvis is covered by its direction controller). Nothing is dragged unless the
  click selected exactly one controller, the point's own (its id is read from the saved
  scene file); a click on a neighbour is tried again from another view. `nearest_controller` and `clearance_px`
  in each entry of `drags` say what was closest on screen.
- A big drag lands within about 2 cm; the tool drags again to close the gap (`passes`).
- AutoPosing has limits: with both feet planted the pelvis only goes so low and the chest
  only so far. `reached: false` with a point that stopped short is that limit, not a
  fault. Move the pelvis first, then the chest, head and hands.

### Locks decide what stays put (measured live)

A locked AutoPosing point stays where it is; every unlocked point is re-posed by the net
whenever a controller is dragged or a lock changes.

- Out of the box only the two ankles are locked, on every frame. That is why feet stay
  planted, and why dragging one hand up also raises the other.
- A drag locks the point it dragged, on that frame. So a pose builds up drag by drag:
  what you have placed stays.
- `drag_controller(..., hold=["hand_MainPoint_l"])` locks those points first: the right
  hand goes up and the left stays on the hip (0.00 cm), a one-arm reach.
- `lock_controllers(points, frame, locked=True|False)` and `autoposing_locks(frame)`
  (toolset `blocking`) set and read locks. Each lock change re-predicts the unlocked
  points, so lock everything you want kept before judging the pose.
- **A frame that already holds a pose** (keys from `block_poses`, mocap): the first drag
  makes Cascadeur ask "Adjust AutoPosing lock state to preserve current pose?".
  `keep_pose=True` (the default) answers Yes: 18 points are locked and the pose is kept;
  a hand drag then moves the hand and forearm only. `keep_pose=False` answers No: the
  body snaps to the net's own pose (about the rest pose) and the keyed pose is gone.
- `drag_controller` needs the scene saved to a file once (`save_scene`): it reads each
  point's controller id from the file and refuses to drag blind without it. Reading or
  setting locks (`hold`, `lock_controllers`, `autoposing_locks`) also needs autosave on,
  because lock state changes with every drag and only the file shows it.
- A point that stops short of its goal comes back with `locked_on_frame`: the locked
  points that held the body in place.

**Plain API calls do not drive AutoPosing.** Its controllers are tool objects
(`csc.domain.Tool_object_id`); the Python API can select them but not move them.
`set_controller_position` moves a rig point, not an AutoPosing controller:

- Moving `hand_MainPoint_r` up 30 cm bent the elbow; the chest, pelvis, head and clavicles
  moved 0 cm. `run_autoposing()` changed nothing, and `AutoPosingTool.Update` put the hand
  back where it was.
- Moving the pelvis down 25 cm dragged the torso down upright (no hip hinge), pushed the
  knees past the toes and slid the feet.

So don't pose by moving one main point with `set_controller_position`: you get an arm
moving on a statue.

## Whole-body poses, in order of preference

1. **Start from real motion** (mocap, a library clip, an imported take) and edit it. See
   `cascadeur_guide("reference")`.
2. **Pose a few key frames with `drag_controller`, then let Cascadeur's AI fill between
   them.** Select the interval with at least 2 key frames (`select_interval`), then
   `run_action("View.Inbetweening_Run")`. It keeps your keys exactly and shapes only the
   frames between them (checked live: 5 walk keys held to 0.0 cm and the loop still
   closed). It plants feet in the world, so not on a walk in place: there the stance foot
   holds and snaps; leave an in-place cycle on Bezier (`cascadeur_guide("posing")`). `View.Inbetweening_RunMotionGeneration` is a different thing: it invents the
   motion and moves your keys too (10 to 30 cm in the same test, and it broke the loop).
   Use it for a rough first pass you will re-key, never on keys you want kept or on a loop.
3. **Exact whole-body placement:** `block_poses` (toolset `blocking`) solves every point
   from geometry. It is precise but reads stiff; see `cascadeur_guide("posing")`.
4. **Move body parts together.** If you move the pelvis, move the chest and head with it,
   and put planted feet back where they were. Then check with a render.

## The points

The rig's AutoPosing inputs are named by an `AutoPosingLink` behaviour on each point:
main points (`pelvis`, `chest`, `head`, `hand_r`, `foot_l`, ...), additional points
(`pelvis_add`, `hand_add_r`, `calf_add_l`, ...), direction points (`hand_dir_r`,
`head_dir`, `toe_dir_l`) and boxes (`box_hand_r`, fingers). Animate the main points.

## Gotchas

- `drag_controller` edits one keyed frame; it does not interpolate between keys.
- `run_autoposing()` (toolset `raw`) only re-runs the tool's update; it does not re-pose.
- Lock state cannot be read through Cascadeur's API on 2026.2.3; `autoposing_locks` reads
  it from the saved file.
- A drag of several selected controllers moves them as a block (the whole body, if the
  pelvis's chain is selected). `drag_controller` never presses unless exactly one
  controller is selected, and it is the point's own.
- A dragged point is locked where it lands. Its neighbours then have little room: with a
  hand locked, the forearm moves a few millimetres; with pelvis and feet locked, the chest
  barely moves. Drag in the order pelvis, feet and hands, head, and unlock a point with
  `lock_controllers([...], locked=False)` when it should give again.
- Commands that add constraints or noise refuse AutoPosing controllers ("Command can't be
  applied to AutoPosing controllers").
