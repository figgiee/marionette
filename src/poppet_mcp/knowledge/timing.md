# Timing, spacing and appeal (the animation principles that matter most here)

Ugly motion is usually a timing problem, not a pose problem.

## Timing (how many frames)

At 30 fps, rough starting points: a normal walk cycle 30-36 frames per two steps; a run
16-20; a quick head turn 6-10; a punch strike 3-5 with 8-12 of anticipation; a jump crouch
6-10, airtime from physics (let the ballistic tool decide). Fewer frames = lighter and faster.

## Spacing (where the frames go)

- **Ease in / ease out:** start and end of a move are slow, the middle fast. Cascadeur's
  BEZIER interpolation does this; LINEAR does not (it looks mechanical).
- **Holds** need a little drift, or they look dead. A "moving hold" keeps the body breathing.
- Use `set_interpolation(frames, "STEP")` to review blocking pose by pose, then `BEZIER`.

## The principles worth checking on every take

1. **Anticipation**: a small move the opposite way before a big move (crouch before a jump).
2. **Arcs**: limbs, heads and the centre of mass move along arcs. FK keys give arcs (see
   `ik_fk`).
3. **Overlap and follow-through**: parts arrive at different times. The hand lands after the
   elbow; hair, tails and loose parts trail. `SecondaryMotion` helps (see `autophysics`).
4. **Weight**: heavier = slower to start and stop, deeper down poses on landing.
5. **Squash and stretch for cartoon / kids style**: exaggerate the down pose on landing,
   stretch on takeoff. Cascadeur is realistic by default; push the key poses further than you
   think for a Pixar-style read.
6. **Silhouette**: a pose should read from its outline alone. Render from the side.
7. **Asymmetry**: avoid mirror-twin arms and legs on the same frame.

## Kids-show style notes

Bigger, clearer, simpler poses; fewer, stronger keys; snappier timing into holds; more
anticipation; exaggerated squash on landings. Physics still helps: keep contacts and balance
believable even when the poses are cartoony.

## Checks

`measure_motion` (speeds, contact), `lint_take` (sliding, airborne arcs), and a contact sheet
every 2-3 frames from the side view. Look for even spacing (bad) vs eased spacing (good).
