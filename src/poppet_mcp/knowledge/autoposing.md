# AutoPosing

**What it is.** A neural network that predicts a natural full-body pose from a handful of
controller points. Move the pelvis, a hand and a foot, and AutoPosing places the spine,
shoulders, elbows, knees and head the way a person would stand. It is the main reason
Cascadeur poses look human instead of robotic.

**Main vs additional points.** The *main* points (pelvis, chest, head, hands, feet, plus
elbow and knee direction) drive the pose. *Additional* points (spine segments, clavicles,
toes) are filled in by the network. Animate the main points; touch additional ones only to
fix a detail. `AutoPosingTool.SwitchAdditionalPointsDrawing` shows them in the viewport.

**Locks.** A locked point keeps its position when AutoPosing moves the rest. Lock a planted
foot or a hand on a rail before re-posing the body. Actions: `AutoPosingTool.SwitchLock`,
`AutoPosingTool.SwitchLockOnInterval`, `AutoPosingTool.AutoUnlock`. Turning AutoPosing on can
open an "Adjust AutoPosing lock state?" dialog; answer it with `run_action(...,
dialog_answers=...)` or `answer_dialog`.

## How to pose with it (recommended)

1. Go to the key frame (`set_current_frame`).
2. Write positions for the main points only (`set_controller_position` on
   `pelvis_*`, `hand_*`, `foot_*`, optionally `chest_*` and `head_*`).
3. `run_autoposing()` to let the network fill the rest.
4. Read back (`read_telemetry` / `measure_motion`) and render one still to check.
5. Key the frame. Repeat for the next key pose.

Batch the point writes for one frame, then run AutoPosing once.

## Why not compute every joint yourself

`block_poses` / `set_pose_keys` solve every controller from geometry with fixed bone
lengths. That is precise but has no idea how bodies balance or twist, so poses read stiff,
and keying every point gives AutoPhysics nothing to correct. Use them for exact placements
(hands on a box edge, feet on marks), then let AutoPosing and AutoPhysics do the rest.

## Gotchas

- AutoPosing acts on the current frame; it does not interpolate between keys.
- Lock state cannot be read back from Python on 2026.2.3; track what you locked.
- If a pose explodes, `undo`, lock fewer points and retry with smaller moves.
