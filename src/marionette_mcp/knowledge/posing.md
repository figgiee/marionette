# Blocking whole-body poses (`block_poses`)

`block_poses` (toolset `blocking`) turns a short pose spec into a position for every body
point, keeping the rig's bone lengths. It does exactly what the spec says and nothing more:
a spec that gives only the pelvis, hands and feet makes an upright torso with a walking
pair of legs under it. **The life of a pose is in the optional keys.** Use them.

## The pose spec

Units are cm, Y is up, the character faces +Z at rest and its left is +X. Rotations are
`[yaw, pitch, roll]` in degrees: yaw turns to the character's left, positive pitch leans
forward (for a foot: toes down), positive roll lifts the left side.

| Key | What it is |
|---|---|
| `pelvis` (required) | `[x, y, z]` world position of the pelvis point |
| `hand_l`, `hand_r`, `foot_l`, `foot_r` (required) | world positions of the wrists and ankles |
| `pelvis_rot` | hips: yaw for the stride, roll for the hip drop |
| `stomach_rot`, `chest_rot` | spine, each relative to the part below: lean, twist, side bend |
| `neck_rot`, `head_rot` | relative to the part below; `head_world` sets the head absolutely |
| `clav_l`, `clav_r` | shoulder lift and reach, relative to the chest |
| `elbow_l/r`, `knee_l/r` | direction the elbow or knee points (a vector, not a position) |
| `hand_rot_l/r` | wrist, relative to the forearm; `hand_world_l/r` is absolute |
| `foot_rot_l/r` | absolute foot rotation: heel strike is toes up (negative pitch) |
| `toe_l`, `toe_r` | toe bend in degrees, for push-off |

Measure the rig before choosing numbers: `get_rig_rest()` reports the ankle and hip heights.
An ankle at the rest ankle height is a flat foot on the floor. A foot target further from
the hip than the leg is long straightens the leg fully and pulls the foot short, which pops.

## What makes a pose read as alive

- **Hips and shoulders oppose each other.** When the hips turn one way, the chest turns the
  other. Give both `pelvis_rot` and `chest_rot` on every key.
- **The spine is never a straight pole.** Lean into the direction of travel, and spread a
  bend across `stomach_rot` and `chest_rot` instead of putting it all in one.
- **Arms never hang.** Hands at their rest positions are the clearest sign of a machine.
  Swing them, bend the elbows a little, and offset left from right.
- **The head stays level** while the body moves under it: counter the chest with `neck_rot`.
- **Weight is over the supporting foot.** Shift the pelvis sideways over the planted foot
  and lower it when the leg takes load.
- **No twins.** Left and right sides in the same pose on the same frame look symmetrical
  and dead.

## A walk cycle, as starting numbers

**Start from `block_walk_cycle`** (toolset `blocking`). One call keys the whole cycle on the
spot, sized to the rig: the tutorial's stride and bob, heel strike and settle, back-foot kick,
hip and shoulder twist, arm pendulum with a late elbow and wrist, relaxed fingers, the foot
contacts and the priority frames. Then `physics_pass` and `take_audit`, render, and change
its character by re-keying single poses (and their mirror half a cycle later). The table and
the notes below say what is in it and what to keep true when you change it.

Take `L` = the rest hip height (the leg length). One step is half the cycle. The official
tutorial's walk is 32 frames a cycle at 30 fps, a step every 16 frames (`block_walk_cycle`'s
default); 48 frames is a slow stroll, and a walk that slow reads as held at each contact. These are
ranges to start from for a relaxed adult walk; render and adjust. The low end of each
range is the size of the official tutorial's walk.

| Pose | When (of one step) | Legs | Hips and spine | Arms |
|---|---|---|---|---|
| Contact | 0 | front heel `0.28-0.38 L` ahead of the pelvis, toes up 15-25°; back foot the same distance behind, heel lifted, toes bent 20-30° | pelvis `0.02-0.04 L` below standing; `pelvis_rot` yaw 5-8° so the front leg's hip leads (left foot in front: negative yaw); spine yaw the other way so the forward arm's shoulder leads; lean forward 3-5° | hand opposite the front leg `0.25-0.35 L` ahead of the shoulder, elbow bent; the other hand `0.2-0.3 L` behind |
| Down | about 1/8 | front foot flat, knee bends to take the weight; back toes leave the floor | pelvis at its lowest, `0.03-0.06 L` below standing, shifted 2-3 cm toward the front foot | arms at their widest |
| Passing | 1/2 | support leg nearly straight under the pelvis; swing foot beside it, lifted about `0.1 L`, knee bent | pelvis rising; yaw near 0; hip on the swing side drops 3-5° (roll) | hands pass the hips, elbows still slightly bent |
| Up | about 3/4 | support heel lifts, pushing off the toes; swing leg reaches forward | pelvis at its highest, at or just above standing | arms swinging through to the other side |
| Contact | 1 | the mirror of the first contact | mirror | mirror |

- The second step is the first with left and right swapped, and yaw and roll negated.
- **Which way is the twist?** Positive yaw turns the character to its left, which brings
  its *right* side forward. At the contact with the left foot in front, the left hip leads
  (`pelvis_rot` yaw about -5) and the right shoulder leads, because the right arm is the one
  in front (`stomach_rot` + `chest_rot` yaw about +15 to +19 against the pelvis). Seven
  hand-run takes had both signs the other way round, so each shoulder went back as its arm
  came forward, and no check or review caught it. Check it in a top or front render: the
  forward hand's shoulder must be the forward shoulder.
- **Walking in place** (a treadmill walk): the pelvis stays over one spot and the floor
  moves straight back under it at one steady speed. What rides the floor is the part of the
  foot that touches it: the heel from the heel strike until the foot is flat, the whole
  sole, then the ball of the foot while the heel lifts, and the toe tip last. `foot_l/r`
  is the ankle, and the ankle is never on the floor: it travels over the heel as the foot
  rolls flat and ahead of the ball as the heel lifts. Ankles keyed at even steps along Z
  make the heel skate at the strike and the ball skate during the push-off (7 cm, measured).
  `block_walk_cycle` places the ankle from the heel, ball and toe tip; when you re-key a
  foot by hand, keep that part where it was against the floor's line (`size` in its reply
  gives `floor_cm_per_frame`).
- Offsets sell it: let the chest twist peak a frame or two after the hips, and the hand a
  frame or two after the chest, instead of everything hitting its extreme on one frame.
  The official tutorial's forward hand stays near hip height with the elbow bent about 30
  degrees; a forearm held level reads as stiff.
- **The tutorial's walk is not a textbook heel-strike walk.** Measured frame by frame: its
  foot comes down toes low and touches with the ball or the whole sole, the heel stays
  down until just after the other foot lands, and the toe leaves about a fifth of a cycle
  after that landing, so both feet carry the body for a long moment after each step and
  its slowest moments fall there. `block_walk_cycle` makes a heel-strike walk with a short
  double support; to match the tutorial's timing, land flatter and keep the back foot down
  longer.

## A loop has to close before the last physics pass

1. Key the last frame with **the same pose spec as frame 0**, in the same `block_poses`
   call as the rest, on exactly the last frame of the clip. `block_poses` grows the clip to
   the last key you give it, so a key past the end makes a longer clip.
2. Mark both ends so the physics pass keeps them: `set_autophysics_frames([first, last],
   priority_frame=True)`.
3. Run `physics_pass`, then check the loop (`digest_take`, or compare the two frames with
   `get_rig_rest(frame=...)`).
4. If the pass opened the loop, fix the keys and run the pass again. Do not re-key the last
   frame after the final pass: that edit makes the pass out of date, and exports refuse.

**Bezier in-betweens ease to a stop at the clip's first and last key.** Cascadeur runs one
smooth curve through the keys, and at both ends of the clip it starts and ends at rest. A
loop does not stop there, so whatever lies between the last two keys falls behind: on a
32-frame walk with its last keys at 28 and 32, the ball of the pushing-off foot was 1.5 to
2.7 cm behind the floor on frames 29 to 31, while the same frames of the other step, in
the middle of the clip, stayed within 0.45 cm (measured; a cubic spline through the keys
with zero speed at both ends gives the same numbers to 0.1 cm). **Key the frame next to
each end as well** (frame 1, and the frame before the last, better the two before it),
with the pose the motion has there: then no in-between is left to ease. `block_walk_cycle`
does this at every contact.

## Fewer keys, and what fills between them

Nine to eleven keys a cycle (contact, down, mid-swing, passing, up, twice) read better
than a key on every pose. What goes between them depends on whether the feet travel:

- **A walk or run in place (a treadmill cycle): leave the keys on Bezier interpolation.**
  Do not run `View.Inbetweening_Run` on it. Measured on Cascy: the AI in-between keeps the
  keys but plants the stance foot near each key (it expects feet fixed in the world), so
  the foot holds for three frames, snaps back 7 cm a frame, overshoots and comes forward
  again. The same keys on Bezier glide evenly. Keep the part of the stance foot that is on
  the floor on a constant backward step per frame (see "Walking in place" above).
- **Motion that travels** (feet fixed in the world while planted): select the interval and
  `run_action("View.Inbetweening_Run")`. It keeps every key and shapes the frames between.
- Never use motion generation (`View.Inbetweening_RunMotionGeneration`) on keys you want
  kept or on a loop: it moves the keys 10 to 30 cm.

What a hand-made walk has that sized numbers do not. The official tutorial's walk on
Cascy was measured from its stills: it is small. The ankles get about 62 cm apart
(`0.65 L`) and the hips rise and fall under 3 cm. Takes with a 73 cm stride and a 7.7 cm
bob read as stiffer, and matching the tutorial's size alone did not close the gap. What
the tutorial has, most visible first:

1. **The back foot kicks up behind.** Right after toe-off the heel rises behind the body
   with the knee bent near 90°, before the leg swings through. A foot lifted straight up
   under the hip reads as a shuffle.
2. **The arms never stop.** They are a pendulum on their own timing, elbows bent and a
   little out. No hand sits in the same place on two keys in a row; a held A-shape for a
   few frames is what a reviewer calls "parked".
3. **The stance knee gives** a little just after heel strike; the front leg is straight at
   the strike itself, toes up.
4. **Chest up, shoulders twisting against the hips, head steady.**

What the arm and hand need, from four takes that changed only the upper body:

- **The back swing is nearly straight and goes well behind the hip; the bend is in
  front.** Elbow about 10° bent at the back end, 40 to 45° at the front, upper arm about
  30° forward to 30 to 35° back. A take that kept the elbow 18° or more bent on the back
  swing left the hand 13 cm behind the pelvis (34 cm in front): it read as "an arm held out
  like a tray".
- Carry the lag in the timing, not in a held bend: upper arm peaks a frame after the
  opposite foot lands, the elbow closes about 3 frames later, the wrist trails 2 more.
- **Relax the fingers** with `pose_fingers`, a little tighter on the forward swing. The
  rest pose's splayed fingers read as paddles in every still.
- Chest yaw against the pelvis has to be 15 to 19° (pelvis 5°) to show at all, and it shows
  from the front far more than in a three-quarter view. Hang the arm from where that twist
  puts the shoulder, not from a shoulder that stays over the hip.
- **Keep the swinging hand clear of the thigh** (upper arm about 8° out from the body).
  A hand that brushes the leg is pushed away by collision cleaning in the physics pass
  (15 cm on one take), and the balance correction for that reaches the stance feet: the
  slip went from 0 to 1.5 cm. With the hand clear, the same legs slip 0 again. Mark the
  contact and settle frames as priority frames before the pass and check the slip after it.
- Fingers on Cascy: `pose_fingers(side, frames, curl=[20, 25, 15], thumb=[12, 8, 5])`, about
  7° tighter on the forward swing and 7° more open on the back swing.

Still true from our own takes: the support leg is straight at passing, so the pelvis is at
rest height there (a bob that only goes down from standing is a permanent crouch); and a
key two frames after each contact, with the heel still on the floor's line, removes the
Bezier ease-in.

Check the contact frames in the shot's camera. A forward hand on the line between camera
and pelvis reads as resting on the hip. Moving it further forward clears the outline;
moving it sideways toward the camera does not.

`digest_take(in_place=True)` reports the worst slip against the floor's glide, read at the
heel and at the ball while each is down: under 1 cm for `block_walk_cycle`'s keys, about
6 cm for ankles keyed evenly on Bezier, 17 to 21 cm for a foot that is held and snapped.

## Then look

`review_sheet` from the side and from a three-quarter view. Check, in this order: does the
torso lean and twist, do the arms swing through a clear arc, is the stride long enough to
read, does the pelvis rise and fall. Numbers passing is not the same as a walk that reads.
