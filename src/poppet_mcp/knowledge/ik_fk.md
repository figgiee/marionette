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

A swinging arm keyed as IK with keys far apart travels in a straight line between them; the
same keys as FK swing in an arc. **Default: FK for free limbs, IK for limbs in contact.**

How much it matters, measured on a walk (Cascy, 13 keys a cycle, 2 to 6 frames apart, Bezier):

- With keys that close, the arm keys as FK moved the hand's path by at most 0.6 cm and the
  elbow angle by 0 to 3° against the same keys as IK. Renders could not be told apart. A
  stiff arm on dense keys is a posing problem (see `cascadeur_guide("posing")`), not a key
  type problem.
- **After an AutoPhysics pass the key type changes nothing.** The pass stores every frame
  (the intervals read FIXED or STEP), so there is no in-between left to interpolate. Set key
  types before the pass, when they matter at all.

## Changing key types

Select the interval, then run the action (verified live on 2026-12-02):

```text
select_interval(first, last)
run_action("Timeline.Change to FK key on interval")
# also: "Timeline.Change to IK key on interval", "Timeline.Change to GR key on interval",
#       "Timeline.Change to fulcrum key on interval"
```

**Both forms of the action change every layer, not just the controllers you selected.**
That was measured for "on interval" and for the per-frame `Timeline.Change to FK key` with
only the arm points selected: legs, pelvis and torso turned FK too. To change the whole
body and then put planted limbs back, use the actions. To change one layer only, use the
layer editor from a script (`execute_csc_code`), inside one scene edit:

```python
FK = csc.layers.layer.IkFk.FK          # also .IK and .GR

def to_fk(section):
    section.key.common.ik_fk = FK
    section.interval.common.ik_fk = FK

model.layers_editor().change_section(frame, layer_id, to_fk)   # once per key frame
```

Read a key's type back with `layers_viewer.layer(layer_id).key(frame).common.ik_fk`, and
the interval's with `.section(frame).interval.common.ik_fk`. Check with a render.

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
