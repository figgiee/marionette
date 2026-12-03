# Contacts: fulcrum points and fixation

**Fulcrum point** = a support. A foot standing on the floor, a hand pushing off a vault box.
While a point is a fulcrum, AutoPhysics treats it as fixed ground the body can push against,
and Fulcrum Motion Cleaning removes its sliding. Contacts are the single most important input
to AutoPhysics: without them it does not know where the body is supported, so it lets the
character float or fall.

**Fixation** = pin a point in place (a hand gripping a fixed bar). Stronger than a fulcrum:
the point does not move at all.

## What each point carries (verified live on 2026.2.3)

Every hand, foot and ball-of-foot point has behaviours you can read with `get_point_physics`
and set with `set_point_physics`:

| Behaviour | Property examples | Meaning |
|---|---|---|
| `FulcrumPoint` | state, `collision_radius`, `max_speed` | Is it a support now; how far and fast it may slide |
| `Fixation` | `fixed` | Hard pin |
| `AutoPhysicsApply` | `keep_global_translation`, rotation keep | How much AutoPhysics may move this point (1 = keep where you put it) |
| `SecondaryMotion` | `damping` | Follow-through / overlap |
| `CollisionPenetrationCleaning` | | Whether cleaning pushes it out of geometry |

## The one-call way

`setup_contacts({"foot_MainPoint_l": [[0, 11]], "ball_MainPoint_l": [[0, 11]], ...})`
turns fulcrums on for those spans (off elsewhere), sets `keep_global_translation` during the
spans, and keys the span edges. Pass `keep_rotation` for flat feet or flat palms.

Rules of thumb:
- Heel and toe together: give `foot_MainPoint_*` and `ball_MainPoint_*` the same span
  (except heel-lift on push-off, where the ball stays and the heel releases).
- A walk has alternating foot spans with a short overlap (double support).
- A run has gaps with no support: those are flight phases; check them with `lint_take`.

## Gotchas

- **Fulcrum state only changes at keys.** A span from 12 to 16 needs keys at 12 and 17.
  `setup_contacts` and `set_fulcrum_spans` add them for you (`key_boundaries=True`).
- Read back what Cascadeur stored; the tools return per-frame state. Mismatch means a key
  was missing at a span edge.
- After retiming or mirroring, contacts move with the take only if you pass the
  `fulcrum_points` argument to `retime_take` / `mirror_take`.
