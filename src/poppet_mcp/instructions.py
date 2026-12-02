"""Server instructions sent to the MCP client in the initialize handshake.

This is the model's onboarding manual: what Cascadeur is, the order to work in, and
where the deeper knowledge lives. Keep it short and static (no timestamps or other
changing text), so clients can cache it.
"""

INSTRUCTIONS = """\
cascadeur-mcp drives a running Cascadeur (physics-aware 3D character animation) on this PC.

Cascadeur does the hard parts with three engines. Direct them; don't replace them:
- AutoPosing: a neural net builds a natural full-body pose from a few main points
  (pelvis, chest, head, hands, feet). Place those, then run_autoposing.
- AutoPhysics: makes motion physically believable (balance, momentum, jump arcs) using
  the contacts you declare. physics_pass runs it, snaps it and cleans collisions.
- Cleanup: fulcrum motion cleaning (foot sliding) and collision penetration cleaning.

Work in this order:
1. cascadeur_preflight. Save a copy of the scene before big edits.
2. Start from real motion when you can (imported clip, mocap, motion generation).
3. Block a few key poses with main points + AutoPosing. Don't key every controller on
   every frame and don't solve the whole body yourself; that is what makes motion stiff.
4. Timing: BEZIER for motion, STEP only to review poses; FK keys for swinging limbs.
5. setup_contacts for every hand/foot that carries weight, then lint_take.
6. physics_pass, then render_frames with a contact sheet and look at it.
7. take_audit, then export.

Before using a feature you don't fully understand, read cascadeur_guide(topic):
workflow, autoposing, contacts, autophysics, collision, ik_fk, timing, api,
troubleshooting. Before execute_csc_code, look the API up with search_cascadeur_api and
get_cascadeur_api; never guess method names.

Units: centimetres, Y up, the character faces +Z at rest, its left is +X.

Only a core set of tools is shown at first. list_toolsets shows the rest (blocking,
physics, takes, layers, selection, scene, review, unreal, raw); enable_toolset(name)
turns a set on.
"""
