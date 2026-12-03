"""AutoPosing state read from a saved scene file.

Cascadeur's Python API cannot say which AutoPosing points are locked, or which
controller (a ``csc.domain.Tool_object_id``) belongs to which rig point. Both are in the
scene file: a ``.casc`` is a zip whose ``tool/auto_posing.json`` lists every AutoPosing
point with its rig object id, its controller id and the frames it is locked on. So the
way to read locks is to save and read the file.

The members are Zstandard-compressed (zip method 93). Python 3.14's ``zipfile`` reads
that itself; older Pythons need the ``zstandard`` package.
"""

from __future__ import annotations

import json
import struct
import zipfile
from typing import Any

MEMBER = "tool/auto_posing.json"
_ZSTD = 93


def _zstd_decompress(data: bytes) -> bytes:
    try:
        from compression import zstd  # Python 3.14+

        return zstd.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard
    except ImportError as exc:
        raise RuntimeError(
            "reading AutoPosing locks from a .casc needs Python 3.14 or the 'zstandard' "
            "package (pip install zstandard)"
        ) from exc
    return zstandard.ZstdDecompressor().decompressobj().decompress(data)


def read_member(path: str, member: str = MEMBER) -> bytes:
    """The bytes of one member of a ``.casc`` file."""
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo(member)
        if info.compress_type != _ZSTD:
            return zf.read(member)
        if hasattr(zipfile, "ZIP_ZSTANDARD"):
            return zf.read(member)
    with open(path, "rb") as fh:
        fh.seek(info.header_offset)
        header = fh.read(30)
        if header[:4] != b"PK\x03\x04":
            raise RuntimeError(f"{path}: {member} has no local zip header")
        name_len, extra_len = struct.unpack("<HH", header[26:30])
        fh.seek(info.header_offset + 30 + name_len + extra_len)
        return _zstd_decompress(fh.read(info.compress_size))


def _norm(value: Any) -> str | None:
    """An id as plain lower-case text, whatever wrapper the file put around it."""
    while isinstance(value, dict) and len(value) == 1:
        value = next(iter(value.values()))
    if isinstance(value, (str, int)):
        return str(value).strip("{}").lower()
    return None


def _key(d: dict, *wanted: str) -> Any:
    low = {k.lower().replace("_", ""): v for k, v in d.items()}
    for w in wanted:
        if w in low:
            return low[w]
    return None


def _frames(value: Any) -> list[int]:
    """Locked frames as a sorted list; the file may hold numbers or ``[first, last]`` pairs."""
    out: set[int] = set()
    for item in value or []:
        if isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            out.add(int(item))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            out.update(range(int(item[0]), int(item[1]) + 1))
        elif isinstance(item, dict):
            first, last = _key(item, "first", "begin", "start"), _key(item, "last", "end")
            if first is not None and last is not None:
                out.update(range(int(first), int(last) + 1))
    return sorted(out)


def parse_points(data: Any) -> list[dict[str, Any]]:
    """Every AutoPosing point in the JSON: ``object`` (rig object id), ``tool``, ``locked``."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            obj = _norm(_key(node, "modelobjectid"))
            tool = _norm(_key(node, "toolobjectid"))
            if obj and tool:
                found.append(
                    {"object": obj, "tool": tool, "locked": _frames(_key(node, "lockedframes"))}
                )
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found


def autoposing_points(path: str) -> list[dict[str, Any]]:
    """The AutoPosing points of a saved scene: rig object id, controller id, locked frames."""
    return parse_points(json.loads(read_member(path).decode("utf-8")))


def by_name(points: list[dict[str, Any]], objects: list[dict[str, Any]]) -> dict[str, dict]:
    """Key the points by rig point name, using ``list_objects``' ``{id, name}`` rows."""
    names = {_norm(o.get("id")): o.get("name") for o in objects if o.get("name")}
    return {
        names[p["object"]]: {"tool": p["tool"], "locked": p["locked"]}
        for p in points
        if p["object"] in names
    }
