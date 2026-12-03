"""Server instructions sent to the MCP client in the initialize handshake.

This is the model's onboarding manual: what Cascadeur is, the order to work in, and
where the deeper knowledge lives. Keep it short and static (no timestamps or other
changing text), so clients can cache it.
"""

INSTRUCTIONS = """\
marionette-mcp drives a running Cascadeur (physics-aware 3D character animation) on this PC.

Cascadeur does the hard parts with three engines. Direct them; don't replace them:
- AutoPosing: a neural net builds a natural full-body pose from a few main points when
  an animator drags them in the viewport. drag_controller does that drag for you;
  set_controller_position does not (it only bends the elbow). Read
  cascadeur_guide("autoposing") before posing.
- AutoPhysics: makes motion physically believable (balance, momentum, jump arcs) using
  the contacts you declare. physics_pass runs it, snaps it and cleans collisions.
- Cleanup: fulcrum motion cleaning (foot sliding) and collision penetration cleaning.

Work in this order:
1. cascadeur_preflight. File the scene before big edits: save_scene(project=..., take=...)
   names it for what it is, and new_version=True keeps the old one as the way back.
2. Start from real motion when you can (imported clip, mocap, motion generation). Given a
   reference video, images or mocap, digest it whole first (digest_video, digest_take)
   and plan every key pose and contact before touching a key.
3. Block a few whole-body key poses, then fill between them with Cascadeur's AI
   (View.Inbetweening_Run on an interval with 2+ keys; it keeps your keys. Motion
   generation, View.Inbetweening_RunMotionGeneration, moves them). A walk or run in
   place is the exception: the AI fill plants feet in the world, so leave it on Bezier.
   Don't key every
   controller on every frame; that is what makes motion stiff. Before block_poses, read
   cascadeur_guide("posing"): the spine twist, the lean and the arm swing are optional
   keys of a pose, and a pose without them is an upright statue with hanging arms.
4. Timing: BEZIER for motion, STEP only to review poses; FK keys for swinging limbs.
5. setup_contacts for every hand/foot that carries weight, then lint_take.
6. physics_pass, then render_frames with a contact sheet and look at it. A loop must
   close before the last physics_pass; never re-key after it (see "posing"). With a
   reference, digest_take your result and compare_digests against the reference.
7. take_audit, then export.

Before using a feature you don't fully understand, read cascadeur_guide(topic):
workflow, reference, autoposing, posing, contacts, autophysics, collision, ik_fk, timing,
api, troubleshooting. Before execute_csc_code, look the API up with search_cascadeur_api and
get_cascadeur_api; never guess method names.

Units: centimetres, Y up, the character faces +Z at rest, its left is +X.

Every tool is available from the start; your client may load a tool's definition only
when you need it. list_toolsets maps them by job (core, blocking, physics, takes, layers,
selection, scene, review, unreal, raw).
"""
