# Collision

Two separate things share the word:

1. **Self-collision cleaning**: arms passing through the torso, legs through each other.
   Fixed by **Collision Penetration Cleaning** (`physics_pass` step `collision_cleaning`,
   action `View.FixCollisions`). The character's own collision shapes come with the rig.
2. **Environment collision**: the floor, a box, a wall, a chair. Cascadeur only knows about an
   object if it is a **collision object**. Otherwise hands go straight through the table.

## Making the world solid

- `add_box_obstacle(min_cm, max_cm, make_kinematic_collision=True)` adds a box and runs
  `Collision.Add kinematic mesh` on it, so AutoPhysics and cleaning treat it as solid.
- Other candidate actions (from the 2026.2.3 catalogue, not all verified live):
  `Collision.Add box`, `Collision.Add capsule`, `Collision.Generate convex mesh`,
  `Collision.Generate by skinning`, `Collision.Delete selected`. Run them with
  `run_action(action_id, select=[object])` and check the log lines in the reply.
- "Kinematic" means the object moves only as animated; physics does not push it around.

## The floor

The ground plane is the floor for AutoPhysics. `take_audit(floor_height_cm=...)` reports feet,
hands, head and pelvis going below it.

## Contact vs collision

A hand resting on a box needs **both**: the box as a collision object (so nothing sinks in)
and the hand as a fulcrum during the touch (so physics uses it as a support). See `contacts`.

## Gotchas

- `FixCollisionsTool.Collision Penetration Cleaning` is in the install's strings but not known to
  the action manager; use `View.FixCollisions`.
- Collision cleaning moves limbs; run it after the AutoPhysics snap, then re-check contacts.
- `collision_radius` on a fulcrum point is a contact tolerance, not a collision shape.
