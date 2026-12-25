# Changelog

All notable changes to cascadeur-mcp — Cascadeur MCP. Follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versioning per
[SemVer](https://semver.org/).

## [Unreleased]

### Changed

- **Each server reserves far less memory.** numpy's OpenBLAS set aside work memory for every
  CPU thread as soon as it loaded. On a 32-thread Windows PC an idle server held 795 MB of
  committed memory; it now holds 58 MB. Set `OPENBLAS_NUM_THREADS` yourself to override.
- **Renamed to marionette.** Package `marionette_mcp` (distribution `marionette-mcp`),
  commands `marionette-mcp`, `marionette-bootstrap`, `marionette-autostart` and
  `marionette-bench`, settings `MARIONETTE_*`, repository figgiee/marionette. The old
  names keep working: `cascadeur-*` and `poppet-*` commands, `python -m poppet_mcp.server`
  (the same modules, not copies), `POPPET_*` and `CASCADEUR_MCP_*` settings, and the old
  `%LOCALAPPDATA%` state folders. `marionette-autostart --install` removes the old
  `poppet_autostart` handler so Cascadeur never runs two bootstraps. Saves go to
  `Documents/Cascadeur/marionette-projects`.
- **One fixed tool list.** The server serves every tool from the start (`MARIONETTE_TOOLSETS`
  now defaults to `all`) and no longer changes its list during a session: `enable_toolset`
  is removed and the server stops advertising `tools.listChanged`. Measured on this
  release, the full list is 98 tools and about 87 KB of schema against 38 KB for `core`,
  but Claude Code's tool search loads only the names up front, so the `core` default hid
  tools without saving context there. MCP 2026-07-28 also expects `tools/list` to be the
  same on every connection. `list_toolsets` stays as a read-only map with a `served` flag
  per set. A client without tool search can still narrow the list with
  `MARIONETTE_TOOLSETS=<sets>`, fixed when the server starts.
- **Unknown arguments are refused.** A call that names an argument a tool does not declare
  (`physics_pass(frame_strat=0)`) used to run with the default. It now fails before the
  tool runs, with the declared names and the closest match, and every tool's input schema
  says `additionalProperties: false`.
- **Typed results.** `take_audit`, `lint_take`, `pass_status`, `physics_pass`,
  `digest_take`, `compare_digests` and `rig_audit` declare an `outputSchema` and send
  `structuredContent` with the reply, so a client can check a result's shape. Optional
  fields a call did not set are left out. Python callers still read results by key.
- **`rig_audit` replies with a summary** (the verdict, counts per type, what is missing);
  `detail=True` adds every extra joint and the object names per type. On a full rig the
  default reply had 340 names on every call.
- **`get_physics_settings` replies with `settings`: `{group: {label: value}}`**, the names
  `set_physics_setting` takes. `group="AutoPhysics"` keeps one group; `detail=True` returns
  the panel's rows as before.
- **In-app errors lead with the real exception.** The runtime tries `eval` before `exec`,
  so every in-app traceback began with an unrelated `SyntaxError: invalid syntax`. That
  probe is dropped from the error text.
- **Contacts for one foot no longer cover the whole take.** After an edit every contact
  has to be set again, but one `setup_contacts` call for one point marked the whole step
  current and the export gate opened. The ledger now tracks which points have a contact.
  `pass_status` keeps `contacts` missing until every one of them has been set again since
  the edit, and names the ones left out. Calls add up, so the points can be set over
  several calls, and a second edit does not forget what the first left owing.
  `setup_contacts({"hand_MainPoint_l": []})` releases a point that no longer touches
  anything: fulcrum and hold weights go to 0 on every frame, and it is not asked for again.
  A point the open scene does not have is dropped from the record. `setup_contacts` no
  longer counts as an edit itself (the physics pass and the audit still have to be newer
  than it), but a call that fails partway does, so a half-applied change never passes.
- **The server follows Cascadeur to a new port.** The bootstrap takes the first free port
  from 8765 and the server read it once, at its own start. After Cascadeur restarted on
  another port every tool said "not reachable" until the MCP server was restarted too
  (live, 2026-12-03: asking 8766 while Cascadeur listened on 8765). A refused connection
  now re-reads `server.json` and retries once on the new port. A URL set with
  `MARIONETTE_URL` is never changed.
- **Tool schemas are about 11 KB smaller**: pydantic's generated `title` fields are
  removed from the schemas a client receives.
- **Requires `mcp>=1.22,<2`** (was `>=1.0.0`): older 1.x releases fail to import with
  current pydantic. Tested on 1.22.0 and 1.30.0.
- **Packaging.** The version is read from `marionette_mcp.__version__` alone; the licence
  is declared as an SPDX expression; the sdist carries the source, tests and reference
  docs only (362 KB; the proof and research folders had made it 24 MB). The release
  workflow publishes with PyPI Trusted Publishing and no stored token, after running the
  tests and `scripts/check_dist.py` (version matches the tag, the wheel has its data files,
  no file names a home directory). CI builds and installs the wheel on every push.

### Added

- `server.json` and an `mcp-name` marker in the README, ready for a listing in the MCP
  registry after the first PyPI release. Nothing is listed yet.
- A shorter README: what it is, requirements, a quickstart that matches how the package
  is installed today, limits. Its links are absolute, so they work on PyPI. Migration
  notes moved to `docs/migration.md`.
- `docs/tools.md`, the tool reference, generated from the registered tools by
  `python -m marionette_mcp.tools_doc`. A test fails when it or the README's tool count
  falls behind the code.
- `block_walk_cycle(style="tutorial")` ends the ball's contact span where the back foot
  goes onto its toe tip (was 4 frames later at 32 frames): live, `lint_take` read the
  ball 7 cm off its glide on the rest of the span. A test lints both styles at 24 to 64
  frames with the tool's own spans.
- `block_walk_cycle` (toolset `blocking`): one call keys a whole walk cycle on the spot,
  sized to the open rig, with its finger keys, foot contacts and AutoPhysics priority
  frames. It is the walk that passed every hard check by hand on the Cascy sample, with the
  hips and shoulders turning the right way round (the hand-run takes had the leading hip
  and shoulder going backward). `poppet_mcp.walk` holds the recipe as pure functions.
- `drag_controller(point, to | delta, frame)`: poses with AutoPosing the way an animator
  does, by selecting the point's AutoPosing controller and dragging it in the viewport with
  events made inside Cascadeur (the real mouse and keyboard are not used). The whole body
  follows. Replies with how close the point landed and which other points moved. In the
  core toolset in place of `run_autoposing`, which moves to `raw`. Cascadeur can be behind
  other windows while it runs; only a minimised window or an open Cascadeur dialog stops it, and the reply says which.
  The drag camera is chosen so no other controller sits under the click, and nothing is
  dragged unless the click selected exactly the point's own controller.
- `drag_controller(hold=[...], keep_pose=True)`, `lock_controllers` and `autoposing_locks`:
  AutoPosing locks from script. A locked point stays put while others are dragged
  (`hold=["hand_MainPoint_l"]` makes a one-arm reach), and Cascadeur's "preserve current
  pose?" prompt is answered for you. Locks and controller ids are read from the saved
  `.casc` (new dependency on Python before 3.14: `zstandard`). The ids are read from the
  file as it is, so a drag works with autosave off; an unsaved scene is refused instead of
  dragged blind. A point that stops short lists the locked points holding it back, and the
  tool saves once per drag instead of after every step.
- `cascadeur-bench judge --blind`: a control for the judge. The same stills are shown as
  rows A and B, the AI on top in every second read, with nothing that says which row is the
  tutorial; scores are turned back into tutorial and AI afterwards (`judge_blind.json`). The
  named judge is told which row a professional made, and eight different walks all scored
  20 to 21 against the tutorial's 28: this tells a gap in the motion from one in the labels.
- The bench renders a take again when some frames come out at another size than the rest,
  and stops the score if they still do. Live, frames 0-6 of one render came out as a small
  viewport box: the judge page showed the take as a speck and no video was written.
- Camera preset `three_quarter_right_high` (looking down about 22 degrees), now the walk
  task's camera: the tutorial's playback looks down on the character, our renders were
  from chest height.
- The blind judge splits its gap into the motion's share (`content_gap`) and what the
  bottom row gains for being at the bottom (`row_position_points`), with a `verdict` and
  `better_was_bottom_row`. Live on Opus 5.5, the bottom row won every read of three walks
  (4 points of position against 0.5 of content on one), so a mean gap alone hid that the
  judge could not tell the rows apart.
- `cascadeur-bench judge` is blind by default. The same stills are shown as rows A and B,
  the AI on top in every second read, with nothing that says which row is the tutorial;
  scores are turned back into tutorial and AI afterwards (`judge_blind.json`, with the gap
  inside each read). The old judge was told which row a professional made and is kept as
  `--named`: live, the tutorial scored 28 to 30 named and 16 to 19 blind beside the same two
  walks, the walks 19 to 21 named and 17 blind, and the tutorial beside itself 19 and 19.
- `block_walk_cycle` places each foot by what touches the floor: the heel rides the floor
  from the heel strike until the foot is flat, the ball while the heel lifts, the toe tip
  for the last key, and the ankle goes where that puts it. The ankle itself used to be
  keyed on the floor's line, which made the heel skate at the strike, the ball skate about
  7 cm during the push-off, and left the heel 2.5 cm over the floor at the contact
  (measured live at 32 frames a cycle). The poses at the contact are unchanged; the floor
  now travels 68.8 cm a step on Cascy (it was 56), and the reply's `size` reports
  `floor_step_cm` and `floor_cm_per_frame`. The ball's contact span starts when the foot
  is flat.
- `block_walk_cycle` defaults to 32 frames, the official tutorial's pace at 30 fps (a step
  every 16 frames). It was 48, a slow stroll 1.5 times slower than the tutorial, from the
  same misreading of the tutorial's cycle as the benchmark's.
- Foot slip on a walk in place is read where the foot touches the floor: at the heel
  (`foot_Self0Point`, now sampled with the main points) and at the ball, each while it is
  within 1 cm of the floor under it, and the belt's speed is read while a foot is flat.
  It was read at the ankle, which is never on the floor: live, ankles keyed exactly on the
  belt's line scored 1.97 cm or 0.68 cm depending on a 0.02 cm difference at a height
  threshold, while the ball of the foot skated about 7 cm under them unmeasured. The
  recorded Bezier take that read 3 cm at the ankle reads 5.7 cm at the ball.
- `block_walk_cycle(style="tutorial")`: the official tutorial's foot timing, measured on
  every frame of its video, instead of the textbook heel strike (still the default). The
  foot lands flat, the back heel stays down until just after the other foot lands and its
  toe leaves about a fifth of a cycle later, so the swing is shorter and its passing and
  reach keys come later. Contact spans that run past the loop's end go on from frame 0.
  Under the eased in-between model its feet stay within 0.8 cm of the floor's glide at 24
  to 64 frames.
- `block_walk_cycle`'s arms drag behind the legs: they reach the end of their swing four
  frames after the heel strike at 32 frames (was on it), after the chest's twist. The forward
  swing is smaller (upper arm 25 degrees forward, 35 back, was 35 both ways) and the elbow
  bends 30 degrees at the front (was 48, which held the forearm level), from the tutorial's
  stills.
- `block_walk_cycle` without `rest_file` sizes the walk from a shipped rest when the open
  rig's bone lengths match it (Cascy, UE5 Quinn), and refuses a rig that is not standing at
  frame 0. Frame 0 of a scene that already has the walk is its contact pose; a second run
  measured the ankle height off a foot on its heel. Its reply now warns when a contact
  point has no FulcrumPoint behaviour, and lists contact names it mapped to the rig's.
- `block_walk_cycle` keys the two frames before each contact (17 keys at 32 frames, was
  13), and the frame after it on walks slow enough to have one before the settle key.
  Cascadeur's Bezier in-betweens ease everything to a stop at the clip's first and last
  key: live, with the last keys at 28 and 32, the ball of the pushing-off foot fell 1.5 to
  2.7 cm behind the floor on frames 29 to 31 (3.68 cm of slip), while the other step's
  ball, mid-clip, stayed within 0.45 cm. A cubic spline through the keys with zero speed
  at both ends reproduces that take to 0.1 cm and is now a test: it predicts under 0.7 cm
  with the new keys at 24 to 64 frames. The posing guide says the same for any loop.
- Benchmark: `reference_match_video` sets the take's render beside the tutorial's video
  as two videos (motion in the picture against motion in the picture), lined up the same
  way. The match reads the take's body speed against the tutorial's picture motion; the
  two are kept side by side until live takes show which follows the tutorial.
- Benchmark: a walk's timing is judged against its stride. When the task marks the
  tutorial's left heel strike, the match lines the take's left heel strike up on it, as
  the stills already are, instead of searching for the shift that fits the motion curves
  best. A walk's two steps are mirror images, so the search fit about as well at two
  shifts and picked whichever hid a timing difference: live, E17 and E18 matched at 0.84
  after the search and at -0.47 and -0.53 with their heel strikes lined up. The tutorial's
  slow moments come 4 to 7 frames after each landing, in a long double support (measured
  frame by frame: it lands toes low, keeps the back heel down until the other foot has
  landed and lifts the toe about a fifth of a cycle later); ours come on the heel strike,
  with almost no double support. The search's result
  is kept in `curve_search`. Key poses of a loop are counted once per pose (the
  tutorial's seam hold was listed at 0.0 and 0.935 of the cycle, ours at 0 and 1), and the
  yardstick is recomputed from the saved digests with the next pass lined up by its cut.
- Benchmark: the sliding-feet hard check of a walk in place reads the heel and the ball
  as the digest does, with the floor speed measured under a flat foot. It still read the
  ankles with its own estimate: live, on a walk whose heel rode the floor within 0.12 cm
  it put the floor at 3.4 cm a frame (it was 4.3) and reported 11 cm of slide.
- Benchmark: the walk tutorial's cycle is 32 frames at 30 fps, not 48 (its editor selects
  frames 32-64 as one cycle, and the playback repeats every 1.056 s). The walk task is now
  frames 0-32 with `reference.loop_s = 1.056`. One pass of a loop no longer counts its
  repeated last frame (0-48 was cut as 49 frames; that 1.63 s cut of the walk held three
  steps against every take's two, which is why the match against the tutorial sat at the
  level of a take that is not a walk). `prepare` also cuts the tutorial's next pass and
  stores `tutorial_against_itself`; the match's bars are set by that yardstick (the
  tutorial's own next pass missed the fixed 2-frame key bar), and `prepare` warns when
  the next pass does not line up near phase 0, which is what a wrong loop length looks like.
- Benchmark, from the first sealed runs with the walk tool: the stride and hip bob are
  measured only for walks (a weight shift loops too and was being compared with the walk
  tutorial's stride); the agent report lists `other_files_read`, files the agent read that
  are not its own renders (live, a Cascadeur primer in the user's skills folder); and a
  task whose tutorial shows its result only as a screen capture says so with
  `reference.not_judged`, which the blind judge refuses instead of scoring the cursor.
- `lint_take` tells a walk on the spot by itself when `in_place` is left out: every
  planted point gliding the same way while the body stays put. It reports
  `in_place_detected`. Live, `lint_take()` with no arguments flagged the treadmill glide of
  every planted foot on two walks as 42 to 75 cm of sliding.
- `lint_take` runs with no arguments: the clip's whole range, and the contact spans the
  scene's feet, balls and hands already have (listed in `contacts_read_from_scene`).
- The guides and `physics_pass` say that `fulcrum_motion_cleaning` must not be run on a
  walk in place: it pins the gliding feet to the world (live: feet moved up to 39 cm and
  the loop broke).
- Cascy's rest pose ships: `block_poses(rest_file="cascy")` poses the Cascy sample from its
  true rest pose even when frame 0 already has keys. `scene_info` reports `scene_path`, the
  file the reply is about (the pinned scene, which need not be the tab on screen).
- Server `instructions`: an onboarding manual sent in the MCP handshake (what AutoPosing,
  AutoPhysics and cleanup do, the order to work in, rules against stiff motion).
- `cascadeur_guide(topic)` and `cascadeur://guide`, `cascadeur://guide/{topic}` resources:
  explainers for workflow, AutoPosing, contacts, AutoPhysics, collision, IK/FK key types,
  timing, the csc API and troubleshooting.
- `search_cascadeur_api` and `get_cascadeur_api`: search Cascadeur's shipped `.pyi` stubs
  and bundled scripts on this PC, then read exact signatures (`CASCADEUR_DIR` overrides
  the install location).
- `digest_video`, `digest_take` and `compare_digests`, plus the `reference` guide: read a
  reference video, image sequence, mocap or take whole (one numbered sheet, one timing
  chart), plan the move from it, and score a take against it.
- `cascadeur-bench`: the tutorial benchmark. Tasks are Cascadeur's official tutorials; a
  run has headless Claude animate a copy of the scene through this server, then scores
  hard checks, the match against the tutorial's own result, a tutorial-vs-AI sheet, and an
  optional vision review against a rubric.
- `cascadeur-bench parity`: tutorial-parity checks T1-T8, one capability each (reach,
  crouch, grounded physics, jump arc, in-between, penetration cleaning, unbaking, video
  mocap), with pass bars in centimetres. Unbaking and video mocap need a Cascadeur
  sign-in, so signed out they are `skipped` and don't count against the score.
- The three benchmark tasks are filled in from the tutorials themselves (frame ranges,
  cameras, briefs, the times of the finished animation). Looping results are cut to one
  pass and compared phase-free (`compare_digests(cyclic=True)`).
- `digest_take` reads a walk or run on the spot correctly: the steady backward glide of
  the planted feet is detected and removed before supports are read (`in_place`), so the
  chart shows alternating feet instead of one long flight. The benchmark's `in_place`
  check counts only slipping against that glide.
- `cascadeur-bench` prints its report on a Windows cp1252 console (the sparkline characters
  crashed the first full run after scoring, which skipped the judge), and the walk task's
  reference cut starts at 942.0 s, past the fade from the editor.
- Parity T5 (two-pose in-between) keys a sound end pose, the whole start pose moved 40 cm
  forward, and asks for a step: a foot lifts, one foot stays near the floor, the pelvis stays
  near standing height. Its first form moved four points, left the rest of the body behind,
  and the in-betweening answered that broken pose with a jump.
- The benchmark prompt tells the agent to save its scene in place.
- Benchmark files are named for what they are: runs go to `runs/<date>/<task>-<time>/`,
  the agent's scene is `<task>-ai-take.casc`, and parity scenes are `parity-T1-reach-<time>.casc`
  (the time keeps tabs from two runs apart). Parity closes its own tabs when a check ends.
- `cascadeur_guide("posing")`: the `block_poses` pose spec (it was only written down in
  `posing.py`, which a model working through the server cannot read), what makes a pose read
  as alive, a walk cycle in numbers, and how to close a loop before the last physics pass.
  The `block_poses` docstring lists every pose key too.
- `save_scene(project=..., take=...)` files a scene as
  `Documents/Cascadeur/poppet-projects/<project>/<take>-v01.casc`. Routine saves replace the
  latest version and `new_version=True` starts the next; names that say nothing (`scene`,
  `test`, `untitled`) are refused. The reply names matching folders for the take's renders
  and exports. Autosaves of unsaved tabs go to one folder per day, named after the tab.
- `cascadeur_preflight` reports the running Cascadeur's version and warns when it is older
  than 2026.3 (two installs can sit side by side).
- Toolsets: only the `core` set (~35 tools) is on at start; `list_toolsets` and
  `enable_toolset` turn on the rest and notify the client (`tools.listChanged`).
  `CASCADEUR_MCP_TOOLSETS=all` restores every tool at start.

- `import_ue_clip`: imports an Unreal-exported clip upright onto a Cascadeur Unreal
  rig (declares the file Y-up so Cascadeur does not turn it twice) and checks it
  against an Unreal readback of the same clip.
- `unbake_take`: runs Cascadeur's Animation Unbaking on a baked take, seeding keys on
  fast-swing frames, and reports drift per joint.
- `retime_keys`: moves key frames through a time warp, keeping each key's pose.
- `export_ue_clip`: joints-only FBX export for Unreal.
- `review_sheet` and the `game_topdown` camera preset.
- Pass gate: `take_audit` (floor penetration of feet, hands, head, pelvis and the blade;
  skating planted feet; hold-then-jump STEP sections; unkeyed last frame) and
  `pass_status`. `export_fbx` and `export_ue_clip` refuse until `setup_contacts`, a full
  `physics_pass` and a passing `take_audit` have run after the last animation edit, unless
  `skip_pass_reason` is given (the reply repeats it). The ledger is
  `%LOCALAPPDATA%\poppet\pass-ledger.json`; `POPPET_LEDGER=off` turns it off.

### Changed

- `keys_report` returns a summary by default; `detail=True` gives the old output.
- `unbake_take` smooths the STEP sections the unbaker leaves between adjacent keys; a later
  retime spread them into hold-then-snap jumps.
- Autosave skips read-only scene files instead of leaving Cascadeur's temp copy
  next to them.
- `cascadeur_preflight` reports an expired login as a warning, not a problem: import,
  physics, renders and export work signed out. It counts login errors only since
  Cascadeur's last start and reports the version Cascadeur logged then.
- `review_sheet` takes `game_preset`; the new `third_person` preset frames a chase camera.
- `retime_keys` takes `drop_colliding` to keep one key per target frame when a
  compression lands neighbouring keys on the same frame.
- `lint_take` ignores airborne phases that miss the ballistic peak by less than
  `min_arc_error_cm` (3 cm by default) and no longer returns an infinite ratio.

### Fixed

- `import_ue_clip` imported nothing from clips whose skeleton hangs under `SKM_Manny`
  (the stock `UE5_Manny.casc` names that node `SKM_Manny_Simple`) and still reported
  success. It now renames the rig's node to the file's for the import, then back, and
  raises when the scene ends up with one frame.
- With a tab pinned by `use_scene`, the pass ledger recorded contacts, physics and the
  audit under the tab name and edits under the file path, so a finished pass could never
  be exported. Every entry now uses the file path.
- `set_autophysics_frames` and other `set_point_physics` calls no longer count as an
  animation edit, which made priority frames invalidate the contacts.
- `physics_pass` confirms `fulcrum_motion_cleaning` from Cascadeur's log; only the three
  required steps decide whether the pass counts.
- `unbake_take` also smooths a FIXED section the unbaker leaves behind, which made
  `retime_keys` refuse the take.

### Fixed

- `cascadeur-bench`: the judge was told "a planted foot slips at most 0 cm" for a take
  that slipped 0.94 cm under the 1 cm bar; it now gets the measured slip. Each run's scene
  is named for its run (`walk_cycle-0452-ai-take.casc`) and scored by file path, so two
  runs open at once can't be mixed up.
- `digest_take` sampled the rig's `EdgeView_...MainPoint<->...` helper objects and failed
  ("has no Position channel"). It now takes point controllers only, hands, feet and pelvis
  first.
- The benchmark agent can no longer use Bash, PowerShell, Grep or skills that the user's
  own settings allow: a run measures the MCP alone.
- Guides: `View.Inbetweening_Run` is for motion that travels. On a walk in place it keeps
  the keys but plants the stance foot near each key (hold, snap, overshoot, measured on
  Cascy); an in-place cycle stays on Bezier. The posing guide lists what made the walk read.
- Benchmark judge, third pass (the paired pages were checked against measurements on six
  walk takes): the judge now reads the pages three times and keeps the middle score on
  every line (`--judge-reads`, `totals` and `ai_spread` in `judge.json`), because one take
  scored 14 and 18 on two single reads. `score` measures the size of a looping walk
  (`gait`: stride, hip bob, swing lift, beside the tutorial's from `[reference.gait]` where
  a task has them) and the judge is given those numbers with the worst slip and the loop
  check: at 400 px a 7.7 cm hip bob is 18 px, and it was read as "flat". The walk task
  pairs on the tutorial's left heel strike, read off its stills
  (`left_heel_strike_frac = 0.209`).
- `posing` guide: what a walk's arms and hands need, from four takes that changed only the
  upper body (straight back swing behind the hip, lag in the timing, relaxed fingers, how
  much chest twist shows, and the physics pass moving the stance feet after arm changes).
- `posing` guide: the walk advice no longer says a bigger bob and stride make a walk read.
  The tutorial's walk is small (62 cm stride, under 3 cm of hip bob); what it has is a
  back-foot kick after toe-off, arms that never stop, a stance knee that gives, and a chest
  that twists against the hips. The table's ranges now start at the tutorial's size, and
  the guide says to check contact frames in the shot's camera for a hand over the hip.
- The walk task carries the tutorial's own size, measured from silhouettes of its stills
  (`[reference.gait]`: stride 62 cm, hip bob 2.6 cm). It is smaller than our takes were
  (73 cm, 7.7 cm): size is not what the tutorial's walk has over ours. `gait` also has
  `step_mismatch_cm` (one step against the other, mirrored), and the judge is told when the
  steps are mirror images: it called exact mirror keys "asymmetric" in a three-quarter view.
  `judge.json` carries `judge_version`: one take went from 18 to 21 on that fact alone, so
  scores made under different versions of the judge's prompt are not comparable.
- Benchmark judge pages, second pass (found by checking the judge's remarks against
  measured data: it said "the loop pops" on a loop that closes to 0.00 cm):
  - The AI row is labelled with its own frame numbers. It carried the tutorial's
    percentages while showing frames shifted by the phase match, so "AI 0%" was frame 17.
  - A looping take is paired with the tutorial on the left heel strike when the task gives
    `reference.left_heel_strike_frac`; otherwise the judge is told the rows are only
    roughly in step. The motion-curve shift gave 0.09 to 0.99 for takes of one walk.
  - Reference stills are saved at up to 1280 px (`digest_video(still_width=...)`, was 480).
  - Three guide lines cross each row at fixed heights, to make a hip bob visible.
  - New camera preset `three_quarter_right`; the walk task uses it, because
    `three_quarter` showed the take mirrored against the tutorial.
- Benchmark judge: it now reads `judge_page-NN.png` pages (6 moments each, at most 1560 px
  wide, each row cropped to where its figure moves) instead of the one-strip
  `side_by_side.png`. The strip was 7200 px wide for a walk; a vision model scales that
  down until a figure is about 30 px tall, and the judge called a 13.5 degree lean "bolt
  upright". Scores from the strip are not comparable with scores from the pages.
- `digest_take(in_place=True)` and the benchmark's sliding check on a walk in place, fixed
  against foot tracks sampled from three live takes (kept as a test fixture):
  - A foot is planted while it is low and not swinging forward. Before, it also had to
    move at the belt's speed, and a take whose stance foot is held and then snapped back
    (what Cascadeur's AI in-between does to a treadmill walk) read as airborne on 26 of 49
    frames.
  - The belt's speed is each foot's net travel over its time on the ground, from the
    ankles. The old median of frame-to-frame moves came out 0 for a take whose feet are
    held most of the time, and that take passed the sliding check with 21 cm of slide.
  - The digest reports `in_place.worst_slip` (how far the worst planted foot strays from
    a steady glide) and says so in the chart.
- `lint_take(in_place=True)` checks a walk or run on the spot against the planted foot's
  steady glide. Without it the glide itself was reported as a 42 cm slide; the plain
  message now points to the flag.
  In place, an ankle contact is measured at its heel (`foot_Self0Point`) when the rig has
  one: the heel rides the floor from the heel strike on, and an ankle keyed exactly on
  the glide meant a heel that skated.
- `get_scene_info` describes the pinned scene when one is pinned (it described the tab on
  screen while the data tools worked on the pinned one). The `autophysics` guide says what
  Secondary motion does not do: on densely keyed arms it changed nothing measurable.
- `pose_fingers` and `capture_finger_rest` did nothing on Cascadeur's own Cascy sample: they
  looked for Unreal's finger names (`index_01_Box_l`) and Cascy's are `f_index1_Box_l`. They
  now find the rig's finger controllers under either naming, say what the rig calls its
  boxes when they find none, and on a rig that is not Unreal-named apply the angles on top
  of the hand at `base_frame` instead of Unreal's rest pose (`rest_file="auto"`).
  Checked live on Cascy: all 30 finger controllers resolve. The reply now warns when the
  angles were added to `base_frame`'s hand (a second call stacks the curl once that frame is
  keyed), and the docstring gives the curl that reads as relaxed on Cascy.
  Cascy's rest hand now ships (`cascy_fingers_rest.json`, captured from the untouched
  sample), so on Cascy every `pose_fingers` key is absolute.
- `use_scene` takes the scene file's full path as well as a tab name. Two open files with
  one name (two run folders, both `walk_cycle-ai-take.casc`) matched "2 open scenes" by name
  and none by path; the error now lists their paths and says to pass one.
- `physics_pass` says when it ran on contacts that are older than the last edit
  (`contacts_stale`), instead of leaving that for `pass_status` after a wasted pass.
- `execute_csc_code` says that nothing but `csc` and `scene` is imported for the script.
- `ik_fk` guide, corrected from a live test: the per-frame `Timeline.Change to FK key`
  changes every layer too, not only the selected controllers; one layer is changed through
  the layer editor (`change_section`), shown in the guide. On keys 2 to 6 frames apart FK
  and IK arm keys differ by at most 0.6 cm, and after an AutoPhysics pass the key type
  changes nothing, because the pass stores every frame.
- `set_point_physics` / `set_autophysics_frames`: the keys they add at the edges of a frame
  run no longer mark the take as edited (`pass_status` said "contacts older than the last
  edit" right after `setup_contacts`), and no key is added past the last frame of the clip.
- `take_audit`: a "blade goes below the floor" problem now says it is an imagined sword along
  the weapon joint and points to `weapon_joint=None` for a character with empty hands.
- Signing in to Cascadeur is optional. `cascadeur_preflight` is `ready` when signed out and
  says, under `warnings`, that only Animation Unbaking and video mocap need a sign-in. The
  guides and `unbake_take` say the same.
- Tabs are no longer closed from a script by default. `remove_application_scene` crashed
  Cascadeur 2026.2.3 three times in one night (access violation in `Qt6Core.dll`), for the
  visible tab and for a hidden one. `close_spare_tabs` now saves every scene and lists the
  spare tabs. `POPPET_CLOSE_TABS=1` turns closing back on: one tab per call, never the
  visible one.
- `reset_frames` on `set_pose_keys` / `block_poses` is the clip length in frames and the clip
  always ends on a keyed frame. `reset_frames=48` with a key on frame 48 used to fail
  ("flat_map::at key not found"), and `reset_frames=49` left a 50-frame clip with a spare
  unkeyed frame.
- Saving a scene under a new name (`save_scene(project=..., take=...)` or a new `path`)
  moves the `use_scene` pin and the scene's pass record to the renamed tab. Before, the pin
  matched no open scene and the physics pass was recorded under the new file while the
  contacts stayed under the old one.
- `setup_contacts` accepts Cascadeur's and Unreal's point names (`toe_` / `ball_`,
  `forearm_` / `lowerarm_`) and maps them to the open rig.
- A failed `set_pose_keys` names the step that failed (keying a point, keying the layers,
  updating the rig, interpolation), not just the last point it touched.
- `set_pose_keys` and `block_poses` grow the clip before keying a frame past its end. On a
  1-frame scene they used to fail with "the modify callback failed".
- The API search reads the most recently installed Cascadeur when two versions sit side
  by side (2026.2 under `%LOCALAPPDATA%`, 2026.3 under `Program Files`). It used to read the
  first one found, which was the old one. `CASCADEUR_DIR` still pins it.
- A failed scene edit now returns Cascadeur's actual error and, for pose keys, the point
  and frame being written, instead of pointing at Cascadeur's event log.
- `physics_pass` defaults to the full pass (`autophysics_on`, `autophysics_snap`,
  `collision_cleaning`). The old default never switched AutoPhysics on, so Snap logged "No
  working Autophysics", waited 30 s and never counted as a pass. `autophysics_on` now
  toggles back when AutoPhysics was already on, and a Snap that finds it off switches it on
  and snaps again (`recovered`).
- The pass ledger keyed a pinned scene (`use_scene`) by tab name and edits by file path,
  so physics, contacts and audits never counted and export stayed blocked. Every ledger
  read and write now resolves the tab to one key.
- `read_telemetry` returned nothing for point controllers (they have no local channel); it
  now falls back to world values, takes `local`, and reports `spaces`.
- Autosave no longer saves (and renames) an empty, never-saved tab.
- `add_box_obstacle` and `run_action` say when Cascadeur doesn't register a collision
  action (unknown with the Collision panel closed); the catalogue no longer lists
  `Collision.Add kinematic mesh` as verified, and lists the actions found unregistered.
- Guides: the "on interval" key-type actions change every layer in the timeline
  selection, not only the selected controllers; GR and fulcrum key actions added.

## [1.1.1] — 2026-11-08

### Fixed

- Position writes now use the documented world-space channel by default, so
  native Point controllers work. Set `local=True` to request a joint's local
  position. Motion sampling preserves actionable channel errors when Cascadeur
  would otherwise swallow the callback exception.
- AutoPhysics no longer reports convergence from unchanged frame/key counts.
  The native snap action has no completion signal: the tool returns an explicit
  unverified request status and does not block Cascadeur's main thread to poll it.
  The legacy timeout argument remains accepted but is ignored.

## [1.1.0] — 2026-11-08

### Added

- `sample_motion`: bounded transform sampling for named objects over an inclusive
  frame range, without changing the playhead. Returns evaluated or local
  positions, xyzw rotations and scale in native scene units. Reports unavailable
  optional channels and rejects missing or ambiguous object names.

## [1.0.0] — 2026-10-26

Rebuilt on Cascadeur 2026.2's built-in MCP script server. The Cascadeur-side
install is gone: no `user_scripts` copy, no `settings.json` Python overrides, no
menu commands, no request files, no `Process Pending` clicks, no event hooks, and
no window-focus requirement. `cascadeur-mcp` now ships its in-app runtime to
Cascadeur as source text on the first tool call.

### Changed — breaking

- **Target is now Cascadeur 2026.2.3.** Cascadeur 2025.3.x support ends at
  cascadeur-mcp 0.6.0 (see the `v0.6.0` tag). The old file-queue transport is removed.
- **Transport:** stdio MCP → loopback HTTP → Cascadeur's built-in script server
  (`Scripts → MCP → Start script server`, `127.0.0.1:8765`). The first call
  bootstraps `poppet_rt` inside Cascadeur; the module is version-stamped and is
  re-shipped automatically after a Cascadeur restart or a cascadeur-mcp upgrade.
- **Uninstall from 0.6:** delete `user_scripts/cascadeur-mcp` and
  `user_scripts/poppet_events` from Cascadeur's user data directory, and wire the
  client config with `uvx cascadeur-mcp` (no Cascadeur-side step).
- **New environment variables:** `POPPET_URL` (default
  `http://127.0.0.1:8765`) and `POPPET_TIMEOUT` (default 35s).

### Changed

- Published as **cascadeur-mcp** (PyPI distribution and `cascadeur-mcp` /
  `cascadeur-bootstrap` console scripts). The Python module remains `poppet_mcp`;
  `poppet-mcp` / `poppet-bootstrap` stay as aliases, and the `POPPET_*` env vars
  keep their names for compatibility.

### Added

- `cascadeur-autostart` (optional): installs a small `user_scripts/poppet_autostart`
  event package that starts the script server + keeper at Cascadeur launch — true
  zero-touch (no console paste), verified on a cold 2026.2.3 launch. Uninstall with
  `cascadeur-autostart --uninstall`; the core integration stays install-free.
- `duplicate_object` now uses Cascadeur's bundled duplicate command (two dispatches:
  select, then duplicate), fixing the 2026.2.3 clipboard-paste failure for geometry
  objects.
- Independent validation: public implementations re-cloned at their current HEADs and
  compared (`docs/research/independent-validation.md`).

- `cascadeur-bootstrap` — writes cascadeur-mcp's Cascadeur-side bootstrap and prints the
  one-line Python Console command. The bootstrap starts Cascadeur's built-in script
  server on a free port and installs a 10 ms PySide keeper timer that keeps the
  embedded interpreter cycling the GIL and drives `scene_idle`, fixing the 2026.2.3
  stall where the menu-started server is unreachable while Cascadeur is idle.
- Port auto-discovery: the bootstrap records its port in
  `%LOCALAPPDATA%\cascadeur-mcp\server.json`; `cascadeur-mcp` reads it when `POPPET_URL`
  is unset (new `POPPET_SERVER_PORT` env var for the preferred port).
- `get_script_server_status` — one-call diagnosis of the link between cascadeur-mcp and
  Cascadeur (connectivity, script-server version, loaded runtime version,
  embedded Python, whether a scene is open).
- `run_script` — raw escape hatch that submits Python straight to Cascadeur's
  script server and returns its native response (`ok`, `value`, `messages`,
  `error`), including full in-app tracebacks on failure.
- `scripts/live_check.py` — end-to-end verification against a running Cascadeur.
- `tests/native_server_harness.py` — runs Cascadeur's **shipped** script server
  offline with fake `csc`/`events` modules, so the wire protocol is tested
  against the real server code in CI without a GUI.
- `docs/research/` — competitive landscape and 2025.3.3 → 2026.2.3 Python API
  compatibility audit.

### Fixed

- Dependency: pin `mcp>=1.0.0,<2`. The MCP SDK 2.x renamed `FastMCP` to
  `MCPServer`, so an unpinned fresh install could not import the server
  (`ModuleNotFoundError: mcp.server.fastmcp`). Found by installing the
  released wheel into a clean venv during release verification.

- Live-verified 1.0 against Cascadeur 2026.2.3 with the Cascy sample scene: 43/44
  tool steps passed end-to-end (`docs/verification/live-verify.json`) and the full
  MCP stdio path passed with 45 tools registered. The one failure,
  `duplicate_object`, is documented as a known 2026.2.3 issue.
- 2026.2.3 compatibility pass over every handler, driven by the shipped `.pyi`
  stubs (see `docs/research/python-api-diff.md`): handler fixes for layer
  visibility/locking, object hierarchy, object delete/duplicate, scene save,
  viewport screenshot (`take_image` arity), and set-typed API arguments.
- Every mutating handler now routes through a checked `scene.modify*` wrapper and
  raises when Cascadeur returns `False` (callback failed, traceback only in
  Cascadeur's event log) instead of reporting false success.
- `set_controller_position` / `set_controller_rotation` — the MCP layer forwards a
  nested `{"transform": {...}}` envelope that the migrated handler did not read;
  both keyframing tools now accept it (and the legacy flat keys).
- `get_active_layer` / `set_active_layer` redefined on the timeline layer
  selection (`Scene.get_layers_selector` / `Session.take_layers_selector`).
  2026.2 has no separate "active layer" API; responses carry
  `"semantics": "timeline-layer-selection"`.
- `save_scene` now uses the working `csc.view.Scene.save` path and the client waits
  for the file, instead of trusting `DataSourceManager.save_scene_as` (which returns
  without writing on 2026.2.3).
- `screenshot_viewport` now reports the asynchronous render and the client polls for
  the PNG, instead of failing because the file lands ~150 ms later.
- `set_current_frame` uses the live-verified direct
  `csc.domain.Scene.set_current_frame(frame)` call (the 2025.3 modify-session
  indirection silently did nothing on 2026.2.3).
- `csc://schema` now reflects the live 2026.2.3 API surfaced from the running
  Cascadeur instance rather than a cached 2025.3.x dump.

## [0.6.0] — 2026-05-25

### Fixed

- **`model.layers_editor()` everywhere** — `session.layers_editor()` doesn't
  exist; all 8 dispatcher sites that called it (`layer_add`, `layer_delete`,
  `bake_range`, `keyframe_add`, `keyframe_remove`, `active_layer_set`,
  `layer_visible_set`, `layer_locked_set`) were throwing `AttributeError` and
  returning errors silently. Fixed to use `model.layers_editor()` (the correct
  parameter in the `modify_with_session` callback).
- **Two-step keyframe write** — `keyframe_set` and `set_controller_scale`
  failed on scenes with only a T-pose (1 frame) because writing to frame N>0
  requires the animation data arrays to be extended first.  Added a
  `modify_with_session` pre-pass that calls
  `layers_editor.set_fixed_interpolation_or_key_if_need(layer_id, frame, True)`
  on every layer before the `modify_update` write step.
- **Quaternion rotation readback** — `csc.math.Quaternion.x/y/z/w` are
  callable methods, not properties. `telemetry_read` and `object_transform_get`
  were calling `float(q.x)` on the bound-method object, which raised
  `TypeError` and fell through to the `rotation_euler` fallback.  Fixed with a
  `callable()` guard; both now return `rotation: [qx, qy, qz, qw]`.
- **Layer names in `list_layers`** — `csc.layers.Header.name` is a plain
  string property, not a method. The previous `h.name() if callable(...)` path
  always evaluated to `str(h)` → `"<csc.layers.Header object at 0x…>"`.  Fixed
  to read `getattr(h, "name", None)` directly.
- **`screenshot_viewport` path now optional** — dispatcher auto-generates a
  temp path (`poppet_screenshot_<ts>.png`) when none is supplied.  MCP tool
  signature updated to `path: str | None = None`.

### Changed

- `.gitignore` — added `_test_*.pkl` to ignore live-test pickle artifacts.

## [0.5.0] — 2026-05-24

### Added

- **`selection_extend(object_names)` / `selection_subtract(object_names)`** —
  set-union and set-difference operations on the current selection. Lets
  Claude build a complex selection incrementally (e.g., add both feet to
  whatever's already selected, then subtract a stray IK helper).
- **`read_telemetry_range(controller_ids, frame_start, frame_end, step, local)`** —
  bulk-read controller transforms across an inclusive frame range with a
  configurable step. Walks the update graph once instead of once per frame,
  so it's much faster than N×M telemetry_read calls for dense reads.
- **`.gitattributes`** — pins LF line endings for all source files; ends the
  recurring CRLF conversion warnings on Windows checkouts.
- **`CONTRIBUTING.md`** — how to clone, install, add a tool (dispatcher +
  MCP wrapper + tests + docs), Python 3.8 compat rules for cascadeur_side/,
  branch + PR conventions, release process.
- **`.github/ISSUE_TEMPLATE/{bug_report,feature_request}.md`** — bug + feature
  request templates with the diagnostic fields (install_check output,
  dispatcher log) prefilled.
- **`.github/pull_request_template.md`** — Summary + Test plan + Related
  issues skeleton with the standard verification checklist.

### Changed

- MCP tool count: **40 → 43**.
- Dispatcher count: **41 → 44**.

## [0.4.0] — 2026-05-24

### Added

- **`set_controller_scale(controller_id, frame, sx, sy, sz, local)`** —
  writes to Local Scale / Scale node at the given frame. Mirrors
  set_controller_position; useful for stretchy IK / non-uniform scale targets.
- **Proper `add_keyframe` / `remove_keyframe` dispatchers.** v0.1's MCP
  tools routed through keyframe_set with placeholder transform dicts that
  the dispatcher didn't understand. v0.4 adds dedicated `keyframe_add` /
  `keyframe_remove` dispatchers using `session.layers_editor()
  .set_fixed_interpolation_or_key_if_need(...)` and `.unset_section(...)`,
  patterns from `commands/animation_scripts/{keyframe_reduction,reverse_animation}.py`.
  The MCP tools (`add_keyframe`, `remove_keyframe`) now actually work.
- **Release automation** — `.github/workflows/release.yml` builds + publishes
  on tag push (Trusted Publishing or `PYPI_API_TOKEN`), attaches dist
  artifacts to the GitHub release with the matching CHANGELOG section as
  notes.
- **`scripts/install_check.py`** — diagnostic that walks the Cascadeur-side
  install + settings.json keys + MCP server importability + queue dirs.
- **`Makefile`** — convenience targets for install/dev/test/lint/format/
  build/smoke/clean/release-test/release-prod.
- README badges (CI, license, python, Cascadeur version) +
  **`docs/mcp_client_configs.md`** with copy-paste config for Claude Code,
  Claude Desktop, Cursor/Windsurf, env vars, local dev install, smoke test.

### Fixed

- MCP-level `add_keyframe(layer_id, frame)` and `remove_keyframe(layer_id, frame)`
  were silently no-ops in v0.1-0.3 because the dispatcher path didn't honor
  the `transform={"add": True}` / `{"remove": True}` shape. Now they route
  through real `keyframe_add` / `keyframe_remove` dispatchers.

### Changed

- MCP tool count: **39 → 40** (set_controller_scale added; add/remove_keyframe
  already counted).
- Dispatcher count: **38 → 41**.

## [0.3.0] — 2026-05-24

### Added

- **`selection_filter(pattern, mode)`** — replace the current selection with
  every object whose name matches `pattern`. Modes: `contains` (default),
  `prefix`, `suffix`, `regex`. Returns count + first 50 matched names.
- **`get_active_layer()` / `set_active_layer(layer_id)`** — read and switch
  the currently-active editing layer. Tries multiple API method names
  (`current_layer_id`, `active_layer_id`, `selected_layer_id`,
  `set_current_layer`, `set_active_layer`, `set_selected_layer`) and
  reports which one resolved.
- **`scripts/demo_v03_layer_ops.py`** — 2-stage batch demo of layer
  add/delete/undo/redo/bake_range, with the second stage parameterized off
  the first stage's responses (so it doesn't need a hand-typed layer id).
- **`scripts/demo_import_fbx_roundtrip.py`** — export → re-import test
  with configurable `--target {scene,animation}`.
- USAGE.md cookbook sections for layer ops, undo, selection filtering,
  scene snapshots, and viewport screenshots.

### Changed

- MCP tool count: **36 → 39**.
- USAGE.md "First contact" updated to describe auto-drain on focus + drain
  dialog as the preferred drain paths (manual Process Pending now last
  resort, not the default).

## [0.2.0] — 2026-05-24

### Added

- **Auto-drain via Cascadeur events.** New `cascadeur_side/poppet_events/`
  package wires `scene_activated` and `scene_opened` handlers that call
  `process_pending.run(scene)` whenever the Cascadeur window regains focus.
  Removes the per-call manual "Process Pending" click for most workflows.
  `install.ps1`/`install.sh` register the events package via
  `Python.Events` in `settings.json`.
- **`Commands → cascadeur-mcp → Status / Drain Dialog`** — opens a `csc.view.DialogManager`
  dialog showing queue depth + a one-click drain button + an "Open Queue Dir"
  shortcut. Useful when running without the events handler or for debugging.
- **11 new dispatcher tools** (also exposed as MCP tools):
  - `save_scene(path)`, `load_scene(path)`, `new_scene()` — DataSourceManager
    + SceneManager. Tries multiple API call shapes to handle Cascadeur drift.
  - `get_object_hierarchy()` — walks parent/child via `model_viewer`.
  - `get_object_transform(name, frame, local)` — Position + Rotation + Scale
    on one object at a frame.
  - `list_object_attributes(name)` — discovers settable node names on a
    controller's root_group (so the LLM doesn't have to guess).
  - `set_layer_visible(layer_id, visible)`, `set_layer_locked(layer_id, locked)`.
  - `delete_object(name)`, `duplicate_object(name)` — `model_editor` first,
    `Scene.Edit.*` action ID fallback.
  - `screenshot_viewport(path)` — `csc.tools.RenderToFile.editor.take_image`
    with `Viewport.*` action ID fallback.
  - `add_layer(name, parent_id?)` / `delete_layer(layer_id)` — wraps
    `session.layers_editor().create_layer/delete_layer`.
  - `undo()` / `redo()` — wraps `Scene.Undo` / `Scene.Redo` action IDs.
  - `bake_range(layer_id, frame_start, frame_end)` — bulk-bake per-frame
    keys via `set_fixed_interpolation_or_key_if_need`, pattern from
    `commands/animation_scripts/reverse_animation.py`.
- **CI** — `.github/workflows/ci.yml`: ruff lint, syntax check on
  `cascadeur_side/` under real Python 3.8 (matches Cascadeur's embedded
  interpreter), pytest matrix (ubuntu + windows × py3.11 + py3.12), MCP
  stdio smoke (`scripts/mcp_smoke_test.py`).
- **`USAGE.md`** — cookbook of common workflows (spec §4 sparse-control loop,
  telemetry reads, batch controller moves, escape hatch via `execute_csc_code`,
  schema fetch) + a controller-naming reference for the bundled Cascy biped.
- **`TROUBLESHOOTING.md`** — settings.json `.bak` restore, "menu missing"
  checklist, tool-call timeout fallback, FBX export sanity, auto-nudge
  failure modes, stale-schema refresh path.
- **`tests/` (73 tests, 1 skipped)** — framing, dispatch routing, vec/quat
  helpers, `CascadeurConnection` file-sync client, all v0.2 dispatchers.

### Changed

- **`set_current_frame` works now.** Rewrote `_d_frame_set` to use
  `scene.modify_update_with_session(label, mod)` with
  `session.set_current_frame(N)` inside the callback. Pattern lifted from
  bundled `commands/export_to_roblox.py:169`. The bare
  `scene.set_current_frame` / `session.set_current_frame` outside a session
  is silently no-op in Cascadeur 2025.3.3.
- `import_fbx` MCP tool now accepts `target = "scene" | "animation"` (was
  hard-coded to "scene").
- MCP tool count: **20 → 36** + 1 resource (`csc://schema`).

### Fixed

- Cascadeur API drift defense — every new dispatcher tries multiple
  method-name variants (`save_scene`/`save`, `create_application_scene`/
  `create_scene`/`new_scene`, `get_parent_id`/`get_parent`, etc.) and
  reports which one worked so future Cascadeur updates surface as
  structured errors instead of crashes.

## [0.1.0] — 2026-05-21

### Added

- Initial release: file-sync architecture (request/response JSON files in
  `%LOCALAPPDATA%\cascadeur-mcp\`), 19 dispatchers, 20 MCP tools, FastMCP
  stdio server, `Commands → cascadeur-mcp → Process Pending` drain command,
  `Commands → cascadeur-mcp → Refresh Schema`, `csc://schema` MCP resource,
  best-effort Windows-API auto-nudge (`_nudge.py`), `install.ps1` +
  `install.sh`, demo scripts (`demo_batch_spec4.py`, `demo_mcp_client.py`,
  `mcp_smoke_test.py`, `poc_client.py`).
- Verified end-to-end against Cascadeur 2025.3.3 + the bundled Cascy
  sample character: spec §4 sparse-control loop completes and exports a
  2.88 MB binary FBX.
