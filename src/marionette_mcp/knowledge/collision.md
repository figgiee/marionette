# Collision

Two separate things share the word:

1. **Self-collision cleaning**: arms passing through the torso, legs through each other.
   Fixed by **Collision Penetration Cleaning** (`physics_pass` step `collision_cleaning`,
   action `View.FixCollisions`). The character's own collision shapes come with the rig.
2. **Environment collision**: the floor, a box, a wall, a chair. Cascadeur only knows about an
   object if it is a **collision object**. Otherwise hands go straight through the table.

## Making the world solid

- `add_box_obstacle(min_cm, max_cm, make_kinematic_collision=True)` adds a box and asks for
  `Collision.Add kinematic mesh` on it. Read `kinematic_collision` in the reply: on
  2026-12-02 Cascadeur did **not** know that action with the Collision panel closed, so the box
  can end up visible but not solid. If so, tell the user to add it as a kinematic mesh by hand.
- The other collision actions in the catalogue (`Collision.Add box`, `Collision.Add capsule`,
  `Collision.Generate convex mesh`, `Collision.Generate by skinning`,
  `Collision.Delete selected`) were not registered either in that check. `run_action` says so
  (`exists: false` and a hint); don't retry them blindly.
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
