# Working from a reference (video, images, mocap)

Read a reference **whole** before touching a key. Looking at frames one by one makes
separate poses with no through-line; the timing, the weight shifts and the contacts live in
the sequence.

## 1. Digest it

- **Video or an image folder:** `digest_video(path, frames=24)`. One numbered sheet of the
  whole clip (`sheet`) plus a chart: motion energy over time, holds (key pose candidates)
  and the fastest moments, converted to frames at 30 fps. Look at the sheet and read the
  chart together.
- **Mocap or any clip already in the scene:** `digest_take(first, last)`. Supports per frame
  (which hands and feet are planted, airborne spans), key pose candidates, the fastest
  frames, the centre of mass height curve and root travel, in a few lines.

## 2. Prefer real motion over copying by eye

The best result edits real motion instead of rebuilding it:

1. Video to 3D motion: an external tool that writes FBX/BVH. (Cascadeur's own video mocap,
   `MocapTool`, needs a Cascadeur sign-in, and this setup runs signed out.)
2. Bring it in: `import_fbx(path, target="animation")` onto the rig.
3. Make it editable: keep the key poses the digest points to and let Cascadeur interpolate
   between them. (Animation unbaking, `unbake_take`, does this automatically but also needs
   the sign-in.)
4. Then fix what the brief asks, and run the normal loop (contacts, physics pass, audit).

When there is no mocap, block from the digest: the holds give the key pose frames and the
sheet gives the poses. Put the reference in the viewport behind the character with
`run_action("View.Bind video")` or `View.Reference image` so renders show both.

## 3. Plan the whole move first

Write the plan before acting:

| Frame | Pose (what the body does) | Supports | Note |
|---|---|---|---|
| 0 | stand, weight on both feet | both feet | |
| 12 | crouch, arms back | both feet | anticipation, CoM lowest |
| 18 | push off | R foot | fastest |
| 27 | apex, knees tucked | airborne | CoM highest |

Use the digest's numbers: key pose frames from the holds, supports from the contact spans,
the CoM curve for how low and high the body goes.

## 4. Compare your result

After the physics pass, `digest_take` your take and run
`compare_digests(reference_json, take_json)`. It checks duration, the motion curve, supports,
key pose timing (within 2 frames) and the CoM range. Then render the same frames from the
same side as the reference and look at both sheets. Numbers passing is not the same as
matching the reference.
