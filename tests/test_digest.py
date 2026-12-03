"""Reference and take digests: the whole motion as one chart, and comparing two of them."""

from __future__ import annotations

import json
import math
import shutil
import subprocess

import pytest

from marionette_mcp import digest as dg

FPS = 30.0


def _jump(shift: int = 0, frames: int = 31) -> tuple[dict[str, list[list[float]]], list[int]]:
    """Feet planted 0-10, airborne 11-19, landed 20-30 (shifted by ``shift`` frames)."""
    tracks: dict[str, list[list[float]]] = {
        "foot_MainPoint_l": [],
        "foot_MainPoint_r": [],
        "Center of Mass": [],
        "pelvis_MainPoint": [],
    }
    for f in range(frames):
        t = f - shift
        if 11 <= t <= 19:
            lift = 40 * math.sin(math.pi * (t - 10) / 10)
        else:
            lift = 0.0
        crouch = -15 * math.exp(-((t - 8) ** 2) / 6) - 12 * math.exp(-((t - 22) ** 2) / 6)
        z = 2.0 * max(0, t - 10) if t <= 20 else 20.0
        tracks["foot_MainPoint_l"].append([10.0, 8.0 + lift, z])
        tracks["foot_MainPoint_r"].append([-10.0, 8.0 + lift, z])
        tracks["Center of Mass"].append([0.0, 95.0 + crouch + lift, z])
        tracks["pelvis_MainPoint"].append([0.0, 100.0 + crouch + lift, z])
    return tracks, list(range(frames))


def _digest(shift: int = 0) -> dict:
    tracks, frames = _jump(shift)
    return dg.digest_tracks(
        tracks,
        frames,
        FPS,
        contact_points=["foot_MainPoint_l", "foot_MainPoint_r"],
        com="Center of Mass",
        root="pelvis_MainPoint",
    )


def test_sparkline_and_resample():
    assert dg.sparkline([0, 1, 2, 3, 4, 5, 6, 7]) == "▁▂▃▄▅▆▇█"
    assert dg.sparkline([3, 3, 3]) == "▁▁▁"
    assert dg.resample([0.0, 10.0], 5) == [0.0, 2.5, 5.0, 7.5, 10.0]


def test_spans_are_inclusive_runs():
    flags = [True, True, False, True, False, False, True]
    assert dg.spans(flags, list(range(7))) == [[0, 1], [3, 3], [6, 6]]


def test_jump_digest_finds_the_airborne_phase_and_the_apex():
    d = _digest()
    assert d["airborne"], d["chart"]
    first, last = d["airborne"][0]
    assert 10 <= first <= 12 and 18 <= last <= 20
    assert d["supports"][0]["support"] == "both feet"
    h = d["com_height_cm"]
    assert 14 <= h.index(max(h)) <= 16  # apex mid-flight
    assert 0 in d["key_pose_candidates"] and 30 in d["key_pose_candidates"]
    assert d["root_travel_cm"]["z"] == pytest.approx(20.0)
    assert "airborne" in d["chart"] and "CoM height" in d["chart"]


def test_side_and_limb_grouping():
    labels = dg.support_labels({"foot_l": [True, False, False], "foot_r": [True, True, False]}, 3)
    assert labels == ["both feet", "R foot", "airborne"]
    groups = dg._group_by_limb(["foot_MainPoint_l", "toe_MainPoint_l", "hand_MainPoint_r"])
    assert groups == {
        "foot_l": ["foot_MainPoint_l", "toe_MainPoint_l"],
        "hand_r": ["hand_MainPoint_r"],
    }


def test_a_take_matches_itself_and_a_late_take_fails_timing():
    ref = _digest()
    same = dg.compare(ref, _digest())
    assert same["passed"] is True, same
    late = dg.compare(ref, _digest(shift=4))
    assert late["checks"]["key_poses_within_2_frames"] is False
    assert late["support_agreement"] < same["support_agreement"]


def test_a_loop_matches_whatever_frame_it_starts_on():
    """A cycle that starts a quarter of the way in is the same cycle, once the phase is lined up."""
    n = 48

    def cycle(start: int) -> dict:
        speed = [10 + 8 * math.sin(4 * math.pi * (f + start) / n) for f in range(n)]
        support = ["L foot" if ((f + start) % n) < n // 2 else "R foot" for f in range(n)]
        com = [95 + 3 * math.cos(4 * math.pi * (f + start) / n) for f in range(n)]
        return {
            "duration_s": n / FPS,
            "frames": [0, n - 1],
            "body_speed_cm_s": speed,
            "per_frame_support": support,
            "com_height_cm": com,
        }

    ref, take = cycle(0), cycle(12)
    plain = dg.compare(ref, take)
    looped = dg.compare(ref, take, cyclic=True)
    assert plain["passed"] is False
    assert looped["passed"] is True, looped
    assert looped["support_agreement"] >= 0.95
    assert looped["phase_shift_frac"] == pytest.approx(1 - 12 / n, abs=0.03) or looped[
        "phase_shift_frac"
    ] == pytest.approx(0.25, abs=0.03)


def test_image_folder_digest(tmp_path):
    from PIL import Image, ImageDraw

    clip = tmp_path / "clip"
    clip.mkdir()
    # A square that holds, moves fast, then holds again.
    xs = [10] * 8 + [10 + 12 * i for i in range(1, 9)] + [106] * 8
    for i, x in enumerate(xs):
        img = Image.new("RGB", (160, 90), (30, 30, 30))
        ImageDraw.Draw(img).rectangle([x, 30, x + 20, 50], fill=(240, 240, 240))
        img.save(clip / f"f{i:03d}.png")
    out = dg.digest_video(str(clip), frames=6, columns=3, out_dir=str(tmp_path / "out"))
    assert (tmp_path / "out" / "sheet.png").exists()
    assert len(out["stills"]) == 6
    peak = out["peak_times_s"]
    assert peak and all(8 / 24 - 0.1 <= t <= 16 / 24 + 0.1 for t in peak)
    saved = json.loads((tmp_path / "out" / "digest.json").read_text(encoding="utf-8"))
    assert saved["kind"] == "video" and saved["motion_energy"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_video_digest(tmp_path):
    video = tmp_path / "ref.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=320x180:rate=30",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
    )
    out = dg.digest_video(str(video), frames=8, out_dir=str(tmp_path / "out"))
    assert out["duration_s"] == pytest.approx(2.0, abs=0.1)
    assert out["source_fps"] == pytest.approx(30.0)
    assert len(out["stills"]) == 8
    assert (tmp_path / "out" / "sheet.png").exists()
    assert "Clip 2" in out["chart"]


def test_digest_take_samples_main_points(monkeypatch, tmp_path):
    tracks, frames = _jump()
    objects = [{"name": n} for n in tracks] + [{"name": "hand_MainPoint_r"}, {"name": "Box"}]
    hand = [[30.0, 100.0, 0.0] for _ in frames]

    def scall(command, **params):
        assert command == "objects_list"
        return {"objects": objects}

    def sample(points, start, end, step):
        data = dict(tracks, hand_MainPoint_r=hand)
        return {p: data[p] for p in points}

    monkeypatch.setattr(dg, "_scall", scall)
    monkeypatch.setattr(dg, "_sample", sample)
    out = dg.digest_take(0, 30, out_dir=str(tmp_path))
    assert out["airborne"]
    assert out["contacts"]["foot_l"] and out["contacts"]["hand_r"] == []  # the hand stays up
    saved = json.loads((tmp_path / "digest.json").read_text(encoding="utf-8"))
    assert len(saved["per_frame_support"]) == 31
    compared = dg.compare_digests(str(tmp_path / "digest.json"), str(tmp_path / "digest.json"))
    assert compared["passed"] is True


def test_main_points_are_the_rigs_point_controllers_only():
    assert dg.is_main_point("hand_MainPoint_r") and dg.is_main_point("pelvis_MainPoint")
    assert not dg.is_main_point("EdgeView_pelvis_MainPoint<->stomach_MainPoint")
    assert not dg.is_main_point("hand_r")


def test_default_points_skip_helpers_and_keep_hands_and_feet(monkeypatch):
    spine = [f"spine{i}_MainPoint" for i in range(40)]
    names = [
        "EdgeView_pelvis_MainPoint<->stomach_MainPoint",
        *spine,
        "foot_MainPoint_l",
        "hand_MainPoint_r",
        "pelvis_MainPoint",
        "Center of Mass",
    ]
    monkeypatch.setattr(dg, "_scall", lambda command: {"objects": [{"name": n} for n in names]})
    points, contacts, com, root = dg._default_points()
    assert len(points) == dg.MAX_POINTS and not any("EdgeView" in p for p in points)
    assert points[:3] == ["foot_MainPoint_l", "hand_MainPoint_r", "pelvis_MainPoint"]
    assert contacts == ["foot_MainPoint_l", "hand_MainPoint_r"] and com == "Center of Mass"
    assert root == "pelvis_MainPoint"


def test_default_points_take_the_heels_with_them(monkeypatch):
    # The heel is not a main point, but it is what lands first.
    names = ["foot_MainPoint_l", "foot_Self0Point_l", "toe_MainPoint_l", "pelvis_MainPoint"]
    names += ["EdgeView_foot_Self0Point_l<->toe_MainPoint_l", "toe_DirectionPoint_l"]
    monkeypatch.setattr(dg, "_scall", lambda command: {"objects": [{"name": n} for n in names]})
    points, contacts, _, _ = dg._default_points()
    assert contacts == ["foot_MainPoint_l", "foot_Self0Point_l", "toe_MainPoint_l"]
    assert set(contacts) <= set(points)
    assert dg.sole_points(contacts) == ["foot_Self0Point_l", "toe_MainPoint_l"]


def _rolling_walk(ankle_on_the_belt: bool, n: int = 32, belt: float = 4.0) -> dict:
    """A walk in place whose feet roll: heel strike toes up, flat, then onto the ball.

    Either the part on the floor rides the belt (the heel, then the ball) and the ankle
    travels over it, or the ankle is put on the belt's line and the heel and ball skate.
    """
    heel, ball = (-3.1, -9.3), (14.6, -8.8)  # from the ankle: (forward, up), Cascy's foot
    half = n // 2

    def turned(v, deg):
        c, sn = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        return (v[0] * c - v[1] * sn, v[0] * sn + v[1] * c)

    def foot(x: float, phase: int) -> dict[str, list]:
        out: dict[str, list] = {"foot": [], "heel": [], "toe": []}
        for f in range(n):
            t = (f - phase) % n
            line = 30.0 - belt * t  # where a flat foot's ankle would be on the belt
            if t <= 3:  # heel strike: toes up, rolling flat
                pitch, pin = 30.0 * (1 - t / 3), heel
            elif t <= 9:
                pitch, pin = 0.0, None
            elif t <= half:  # the heel lifts, the ball stays
                pitch, pin = -35.0 * (t - 9) / (half - 9), ball
            else:  # swing: up, forward, and coming down toes up
                k = (t - half) / half
                pitch, pin = -35.0 + 65.0 * k, None
            if t > half:
                k = (t - half) / half
                start = 30.0 - belt * half + ball[0] - turned(ball, -35.0)[0]
                end = 30.0 + heel[0] - turned(heel, 30.0)[0]
                ankle = [
                    start + (end - start) * k,
                    9.3 + 6.8 * (1 - k) + 12 * math.sin(math.pi * k),
                ]
            elif pin is None or ankle_on_the_belt:
                ankle = [line, 9.3 + (pin[1] - turned(pin, pitch)[1] if pin else 0.0)]
            else:
                r = turned(pin, pitch)
                ankle = [line + pin[0] - r[0], 9.3 + pin[1] - r[1]]
            for name, v in (("foot", (0.0, 0.0)), ("heel", heel), ("toe", ball)):
                r = turned(v, pitch)
                out[name].append([x, ankle[1] + r[1], ankle[0] + r[0]])
        return out

    tracks = {"pelvis_MainPoint": [[0.0, 95.0, 0.0]] * n}
    for side, x, phase in (("l", 10.0, 0), ("r", -10.0, half)):
        f = foot(x, phase)
        tracks[f"foot_MainPoint_{side}"] = f["foot"]
        tracks[f"foot_Self0Point_{side}"] = f["heel"]
        tracks[f"toe_MainPoint_{side}"] = f["toe"]
    return tracks


def test_slip_in_place_is_read_at_the_heel_and_the_ball_not_at_the_ankle():
    # Live at 32 frames a cycle: ankles keyed exactly on the belt's line scored 1.97 cm of
    # slip or 0.68 depending on whether frame 0 fell within 3.00 cm of the ankle's lowest
    # height, while the ball of the foot skated about 7 cm under it unmeasured.
    frames = list(range(32))
    rolling = _rolling_walk(ankle_on_the_belt=False)
    feet = [p for p in rolling if p != "pelvis_MainPoint"]
    assert dg.estimate_belt(rolling, feet) == pytest.approx([0.0, -4.0])
    good = dg.digest_tracks(rolling, frames, FPS, contact_points=feet, in_place=True)
    assert "airborne" not in good["per_frame_support"]
    assert good["in_place"]["cm_s"] == pytest.approx(120.0)
    assert "worst_slip" not in good["in_place"] or good["in_place"]["worst_slip"]["cm"] < 0.3
    # The ankle of that walk does not ride the belt, and is not asked to.
    ankle = dg.belt_slides(rolling["foot_MainPoint_l"], [0.0, -4.0], frames)
    assert ankle and ankle[0]["slide_cm"] > 4

    skating = _rolling_walk(ankle_on_the_belt=True)
    assert dg.estimate_belt(skating, feet) == pytest.approx([0.0, -4.0])  # read while flat
    bad = dg.digest_tracks(skating, frames, FPS, contact_points=feet, in_place=True)
    worst = bad["in_place"]["worst_slip"]
    assert worst["cm"] > 3 and worst["point"].startswith(("toe_MainPoint", "foot_Self0Point"))


def _treadmill(stance_speed=lambda t: 2.5, n: int = 48) -> dict[str, list[list[float]]]:
    """A walk on the spot: each foot glides back for half the cycle, then swings forward."""
    half = n // 2

    def foot(x: float, offset: int, height: float) -> list[list[float]]:
        out = []
        for f in range(n):
            t = (f + offset) % n
            if t < half:
                z = 30.0 - sum(stance_speed(i) for i in range(t))
                y = height
            else:
                back = 30.0 - sum(stance_speed(i) for i in range(half))
                z = back + (30.0 - back) * (t - half) / half
                y = height + 10 * math.sin(math.pi * (t - half) / half)
            out.append([x, y, z])
        return out

    return {
        "foot_MainPoint_l": foot(10.0, 0, 8.0),
        "toe_MainPoint_l": foot(10.0, 0, 2.0),
        "foot_MainPoint_r": foot(-10.0, half, 8.0),
        "toe_MainPoint_r": foot(-10.0, half, 2.0),
        "pelvis_MainPoint": [[0.0, 95.0 + math.cos(4 * math.pi * f / n), 0.0] for f in range(n)],
    }


def test_a_walk_in_place_reads_as_alternating_feet_not_as_flight():
    tracks = _treadmill()
    feet = [p for p in tracks if p != "pelvis_MainPoint"]
    frames = list(range(48))
    assert dg.estimate_belt(tracks, feet) == pytest.approx([0.0, -2.5])

    blind = dg.digest_tracks(tracks, frames, FPS, contact_points=feet, in_place=False)
    assert blind["per_frame_support"].count("airborne") > 40

    seen = dg.digest_tracks(tracks, frames, FPS, contact_points=feet, in_place=None)
    assert seen["in_place"]["cm_s"] == pytest.approx(75.0)
    support = seen["per_frame_support"]
    assert support.count("L foot") > 15 and support.count("R foot") > 15
    assert "In place" in seen["chart"]


def test_a_keyed_walk_in_place_with_an_uneven_glide_still_reads_as_steps():
    # Keys every 6 frames with uneven spacing, as a hand-keyed walk has: the planted foot
    # glides at 50, 100, 75 and 75 cm/s between them (median 75).
    tracks = _treadmill(stance_speed=lambda t: (5 / 3, 10 / 3, 2.5, 2.5)[t // 6])
    feet = [p for p in tracks if p != "pelvis_MainPoint"]
    seen = dg.digest_tracks(tracks, list(range(48)), FPS, contact_points=feet, in_place=True)
    assert seen["in_place"]["cm_s"] == pytest.approx(75.0)
    support = seen["per_frame_support"]
    assert support.count("airborne") <= 4
    assert support.count("L foot") > 15 and support.count("R foot") > 15


def _live_walks():
    import json
    from pathlib import Path

    path = Path(__file__).parent / "data" / "walk_in_place_tracks.json"
    return json.loads(path.read_text(encoding="utf-8"))["takes"]


@pytest.mark.parametrize(
    ("take", "belt_z", "slip_low", "slip_high"),
    [
        # Cascadeur's AI in-between on a treadmill walk: the stance foot holds, then snaps.
        ("ai_inbetween_9keys", -2.32, 16.0, 18.5),
        ("ai_inbetween_5keys", -2.58, 18.5, 23.0),
        # The same kind of keys left on Bezier: the ankle glides evenly (3 cm of slip when
        # the slip was read at the ankle), but the ball of the foot skates under it while
        # the heel lifts, and the ball is what is on the floor.
        ("bezier_11keys", -2.74, 4.5, 6.5),
    ],
)
def test_real_in_place_walks_read_as_steps_with_their_slip(take, belt_z, slip_low, slip_high):
    # Tracks sampled live from Cascy. Before: 26 of 49 frames "airborne" on the first, and
    # the second passed the sliding check with a glide of 0 because its toes pivot in place.
    tracks = _live_walks()[take]
    points = list(tracks)
    assert dg.estimate_belt(tracks, points) == pytest.approx([0.0, belt_z], abs=0.03)
    d = dg.digest_tracks(tracks, list(range(49)), FPS, contact_points=points, in_place=True)
    support = d["per_frame_support"]
    assert "airborne" not in support  # one foot is always down in a walk
    assert support.count("L foot") >= 12 and support.count("R foot") >= 12
    # Left stance first, then right: frame 12 and frame 36 are the passing poses.
    assert support[12] == "L foot" and support[36] == "R foot"
    assert slip_low < d["in_place"]["worst_slip"]["cm"] < slip_high
    assert "Worst slip against a steady glide" in d["chart"]


def test_a_walk_that_travels_is_not_taken_for_one_in_place():
    tracks, frames = _jump()
    feet = ["foot_MainPoint_l", "foot_MainPoint_r"]
    d = dg.digest_tracks(tracks, frames, FPS, contact_points=feet, in_place=None)
    assert "in_place" not in d


def test_the_frame_a_heel_lands_on_is_not_read_as_slip():
    # Offline at 48 frames a cycle the heel was 0.8 cm over the floor one frame before its
    # strike, still travelling forward, and read as 4.5 cm of slip; at 32 frames it was
    # 1.2 cm over and read as none. The ends of a stretch on the floor are left out.
    belt = [0.0, -4.0]
    landing = [[0.0, 0.8, 30.0]] + [[0.0, 0.0, 34.0 - 4.0 * f] for f in range(1, 12)]
    frames = list(range(12))
    assert dg.belt_slides(landing, belt, frames, 0.0, 1.0, 0.0)[0]["slide_cm"] == 4.0
    assert dg.belt_slides(landing, belt, frames, 0.0, 1.0, 0.0, trim=1) == []
    # a foot that skids inside its stance is still caught
    skid = [[0.0, 0.0, 30.0 - 4.0 * f - (3.0 if f >= 6 else 0.0)] for f in frames]
    assert dg.belt_slides(skid, belt, frames, 0.0, 1.0, 0.0, trim=1)[0]["slide_cm"] == 3.0


def test_compare_takes_a_known_shift_for_a_loop():
    ref = {"duration_s": 1.0, "motion_energy": [math.sin(6.283 * i / 50) ** 2 for i in range(50)]}
    take = dict(ref, motion_energy=ref["motion_energy"][10:] + ref["motion_energy"][:10])
    found = dg.compare(ref, take, cyclic=True)
    # sin^2 repeats every half cycle: the search can't tell 0.8 from 0.3
    assert found["phase_shift_frac"] in (0.3, 0.8)
    assert dg.compare(ref, take, cyclic=True, shift_frac=0.8)["phase_shift_frac"] == 0.8
    held = dg.compare(ref, take, cyclic=True, shift_frac=0.8)
    assert held["motion_curve_correlation"] > 0.99


def test_a_loops_seam_pose_counts_once():
    # Live: the walk tutorial lists its seam hold at 0.0 and 0.935 of the cycle, a take keyed
    # on frames 0 and 32 lists its contact at 0 and 1; one take key was near both, and the
    # two offsets differed by the gap (3.6 and 5.7 frames).
    assert dg._one_per_pose([0.0, 0.561, 0.935]) == [0.5610, 0.9675]
    assert dg._one_per_pose([0.0, 0.531, 1.0]) == [0.0, 0.531]
    ref = {"duration_s": 1.0, "hold_times_s": [0.0, 0.561, 0.935], "motion_energy": [1.0, 2.0] * 8}
    take = {
        "duration_s": 1.0,
        "frames": [0, 32],
        "key_pose_candidates": [0, 17, 32],
        "body_speed_cm_s": [1.0, 2.0] * 8,
    }
    found = dg.compare(ref, take, cyclic=True, shift_frac=0.0)
    assert len(found["key_pose_offsets_frames"]) == 2
