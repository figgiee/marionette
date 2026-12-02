# IK, FK and key types

Cascadeur rigs have two kinds of controllers:

- **Point controllers** (`*_MainPoint_*`, spheres in the viewport): positions. Moving a hand
  point drags the arm along (inverse kinematics, **IK**). AutoPosing and fulcrums work on these.
- **Box controllers** (`*_Box*`): rotations of a bone. Rotating the upper arm swings everything
  below it (forward kinematics, **FK**). Fingers are posed this way (`pose_fingers`).

## Key types decide the in-between

Each key (per object, per interval) has a type that decides **how the frames between keys
are filled**:

| Type | Interpolates | Looks like | Use for |
|---|---|---|---|
| **IK** | point positions | straight-line paths for hands and feet | planted feet, a hand sliding along a rail, precise contact paths |
| **FK** | joint rotations | natural arcs | swinging arms and legs, waves, punches, anything that should move in an arc |
| **GR** (global rotation) | rotations in world space | keeps a part's world orientation | head or hands that must keep facing a direction while the body turns |
| **Fulcrum** | contact-aware | keeps supports fixed | contact intervals |

A walk's swinging arm keyed as IK travels in a straight line between keys and looks robotic.
The same keys as FK swing in an arc. **Default: FK for free limbs, IK for limbs in contact.**

## Changing key types

Select the interval, then run the action (all verified live on 2026-12-02):

```text
select_interval(first, last)
run_action("Timeline.Change to FK key on interval")
# also: "Timeline.Change to IK key on interval", "Timeline.Change to GR key on interval",
#       "Timeline.Change to fulcrum key on interval"
```

**The "on interval" actions change every layer in the timeline selection, not just the
controllers you selected.** `select_interval` selects all layers, so the example above turns
the whole body FK on those frames. To change one limb, change the whole interval and then
put the planted limbs back (IK), or use the per-frame versions without "on interval"
(`Timeline.Change to FK key`) with `run_action(..., frames=[...])`. Check with a render.

## Stretchy IK and IK weights

Point controllers can carry IK weights and scale (`set_controller_scale` for stretchy IK
targets). Read the available properties with `get_point_physics` and `list_object_attributes`
before setting them.

## Gotchas

- Changing a key type changes the in-between, not the keyed poses. Render to check.
- `unbake_take` has an `ik_preference` parameter: higher keeps more IK sections when it
  rebuilds keys from a baked take. It needs a Cascadeur sign-in, so it won't work signed out.
- If an arm pops or flips between keys, check whether the interval is IK with a pole that
  crosses; FK usually fixes it.
