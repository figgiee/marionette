"""AutoPosing locks and controller ids read from a .casc file."""

from __future__ import annotations

import json
import struct
import zipfile
import zlib

import pytest

from marionette_mcp import autoposing_file as af

try:
    from compression import zstd as _zstd  # Python 3.14+

    compress = _zstd.compress
except ImportError:
    zstandard = pytest.importorskip("zstandard")
    compress = zstandard.ZstdCompressor().compress

# The shape the live file has: Data.cores[0].points, each with the rig object's id, the
# controller's id and the frames it is locked on (Cascy, 2026.2.3).
DOC = {
    "Data": {
        "cores": [
            {
                "points": [
                    {
                        "modelObjectId": "AAAA-hand-r",
                        "toolObjectId": "5cc2230e",
                        "lockedFrames": [30],
                    },
                    {
                        "modelObjectId": "aaaa-hand-l",
                        "toolObjectId": "ebdfce50",
                        "lockedFrames": [],
                    },
                    {
                        "modelObjectId": {"id": "{aaaa-foot-l}"},
                        "toolObjectId": {"id": "79996d7d"},
                        "lockedFrames": [[0, 3], 10],
                    },
                ]
            }
        ]
    }
}
OBJECTS = [
    {"id": "aaaa-hand-r", "name": "hand_MainPoint_r", "type": "Point"},
    {"id": "aaaa-hand-l", "name": "hand_MainPoint_l", "type": "Point"},
    {"id": "aaaa-foot-l", "name": "foot_MainPoint_l", "type": "Point"},
    {"id": "aaaa-joint", "name": "hand_r", "type": "Joint"},
]


def zstd_zip(path, member, payload):
    """A zip with one Zstandard member (method 93), written by hand: zipfile cannot before 3.14."""
    data = compress(payload)
    name = member.encode()
    crc = zlib.crc32(payload)
    local = struct.pack(
        "<4sHHHHHIIIHH",
        b"PK\x03\x04",
        63,
        0,
        93,
        0,
        0x21,
        crc,
        len(data),
        len(payload),
        len(name),
        0,
    )
    sizes = (crc, len(data), len(payload), len(name))
    central = struct.pack(
        "<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 63, 63, 0, 93, 0, 0x21, *sizes, 0, 0, 0, 0, 0, 0
    )
    body = local + name + data
    end = struct.pack(
        "<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(central) + len(name), len(body), 0
    )
    path.write_bytes(body + central + name + end)


def test_reads_a_zstandard_member_the_way_cascadeur_writes_it(tmp_path):
    scene = tmp_path / "cascy-reach.casc"
    zstd_zip(scene, af.MEMBER, json.dumps(DOC).encode())
    assert zipfile.ZipFile(scene).getinfo(af.MEMBER).compress_type == 93
    points = af.autoposing_points(str(scene))
    assert [p["tool"] for p in points] == ["5cc2230e", "ebdfce50", "79996d7d"]


def test_reads_a_plain_member_too(tmp_path):
    scene = tmp_path / "plain.casc"
    with zipfile.ZipFile(scene, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(af.MEMBER, json.dumps(DOC))
    assert len(af.autoposing_points(str(scene))) == 3


def test_points_are_keyed_by_rig_point_name_with_their_locked_frames():
    named = af.by_name(af.parse_points(DOC), OBJECTS)
    assert named == {
        "hand_MainPoint_r": {"tool": "5cc2230e", "locked": [30]},
        "hand_MainPoint_l": {"tool": "ebdfce50", "locked": []},
        "foot_MainPoint_l": {"tool": "79996d7d", "locked": [0, 1, 2, 3, 10]},
    }


def test_a_file_without_the_member_says_so(tmp_path):
    scene = tmp_path / "empty.casc"
    with zipfile.ZipFile(scene, "w") as zf:
        zf.writestr("other.json", "{}")
    with pytest.raises(KeyError):
        af.autoposing_points(str(scene))


def test_the_file_as_cascadeur_2026_2_3_writes_it():
    # Copied from a live Cascy file: Header and Data at the root, the points under
    # Data.cores[0].points next to the direction controllers and fingers, and no
    # lockedFrames key at all on a point that is not locked.
    live = {
        "Header": {},
        "Data": {
            "version": 1,
            "cores": [
                {
                    "name": "core",
                    "directionControllers": [],
                    "fingers": [],
                    "points": [
                        {
                            "modelObjectId": "2564e629-2fcf-409c-b4d8-8c55edf1f4b2",
                            "toolObjectId": "ebdfce50-faca-4d5f-ad11-20d886ee58c3",
                            "lockedFrames": [30],
                            "isVisible": True,
                        },
                        {
                            "modelObjectId": "e7c25b48-f84e-4546-ade9-febb6314c2f9",
                            "toolObjectId": "3268a30d-aa21-4bc9-a9c3-038689962aea",
                            "isVisible": True,
                        },
                    ],
                }
            ],
        },
    }
    objects = [
        {"id": "2564e629-2fcf-409c-b4d8-8c55edf1f4b2", "name": "hand_MainPoint_l"},
        {"id": "e7c25b48-f84e-4546-ade9-febb6314c2f9", "name": "stomach_MainPoint"},
    ]
    assert af.by_name(af.parse_points(live), objects) == {
        "hand_MainPoint_l": {"tool": "ebdfce50-faca-4d5f-ad11-20d886ee58c3", "locked": [30]},
        "stomach_MainPoint": {"tool": "3268a30d-aa21-4bc9-a9c3-038689962aea", "locked": []},
    }
