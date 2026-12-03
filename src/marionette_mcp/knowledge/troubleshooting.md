# When things go wrong

| Symptom | Likely cause | Do this |
|---|---|---|
| Tool times out | Cascadeur busy, a modal dialog, or long main-thread work | `list_dialogs` → `answer_dialog`; split the work; `get_script_server_status` |
| Every call fails after a restart | Script server not started | Re-run the bootstrap line or install autostart (`marionette-autostart --install`) |
| Action "ran" but nothing changed | Unverified action ID, missing selection, or wrong frame | Check the log lines `run_action` returns; select first; set the frame |
| Character floats or falls | No contacts, or contacts not keyed at span edges | `setup_contacts`, read back the spans |
<<<<<<< HEAD
| Feet slide | Contact spans missing or too short; IK/FK wrong on the planted leg | `lint_take`, fix spans, `fulcrum_motion_cleaning` |
| Moved a hand, only the arm moved | `set_controller_position` moves a rig point, not an AutoPosing controller | Use `drag_controller`; see `cascadeur_guide("autoposing")` |
=======
| Feet slide | Contact spans missing or too short; IK/FK wrong on the planted leg | `lint_take`, fix spans, `fulcrum_motion_cleaning` (not on a walk in place: there, fix the keys so the heel and then the ball ride the floor) |
| Moved a hand, only the arm moved | AutoPosing can't be driven from a script yet | Pose whole bodies, then `View.Inbetweening_RunMotionGeneration`; see `cascadeur_guide("autoposing")` |
>>>>>>> claude/marionette-benchmark
| Pose explodes after AutoPosing | Too many locks or a huge move | `undo`, lock fewer points, smaller steps |
| Stiff, robotic motion | Every point keyed; LINEAR interpolation; IK on swinging limbs | Fewer keys, BEZIER, FK on free limbs, physics pass |
| Physics made it worse | Impossible blocking or missing contacts | `undo`, `lint_take`, fix, rerun once |
| Cascadeur crashed | Long script, native video export, closing a tab from `execute_csc_code`, or a known shutdown crash in Qt | Reopen the last saved copy; tell the user which step was running |
| Unbaking or video mocap does nothing | They call Cascadeur's account server, and this setup runs signed out | Expected; `cascadeur_preflight` shows `signed_in`. Use imported clips or motion generation instead |

Never close a tab from `execute_csc_code`: it crashed Cascadeur 2026.2.3 every time it was
tried. `close_spare_tabs` saves everything and lists the spare tabs; ask the user to close
them by hand when there are many.

Before risky steps: `save_scene(project=..., take=..., new_version=True)`. After a crash, say which tool and arguments were
running when it happened, so it can be reproduced.
