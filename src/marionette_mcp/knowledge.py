"""The knowledge layer: a guide to Cascadeur's concepts and a search over its own API.

Two sources, both local:

- ``knowledge/*.md``: short explainers shipped with marionette-mcp (workflow, AutoPosing,
  contacts, AutoPhysics, collision, IK/FK, timing, the csc API, troubleshooting). Served by
  the ``cascadeur_guide`` tool and the ``cascadeur://guide/{topic}`` resources.
- The Cascadeur install on this PC: the ``.pyi`` stubs Cascadeur ships in
  ``resources/scripts/stubs`` (new in 2026.2) and Nekki's bundled Python in
  ``resources/scripts/python``. Searched by ``search_cascadeur_api`` and read by
  ``get_cascadeur_api``. Nothing from the install is copied into this package; it is read
  where it is, so it always matches the installed Cascadeur version, and Cascadeur does not
  need to be running.

The pattern is discover, inspect, call: search for the feature, read the exact signature,
then write ``execute_csc_code``.
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from marionette_mcp.server import mcp

KNOWLEDGE_DIR = Path(__file__).with_name("knowledge")

INSTALL_ENV = "CASCADEUR_DIR"
STUBS_SUBDIR = Path("resources") / "scripts" / "stubs"
SCRIPTS_SUBDIR = Path("resources") / "scripts" / "python"

MAX_SCRIPT_FILES = 5000
MAX_LINE_CHARS = 240


# ----------------------------------------------------------------------------
# Guide
# ----------------------------------------------------------------------------


def guide_topics() -> dict[str, str]:
    """Topic name -> its title line, for every explainer shipped with the package."""
    topics: dict[str, str] = {}
    for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
        first = path.read_text(encoding="utf-8").splitlines()[0] if path.stat().st_size else ""
        topics[path.stem] = first.lstrip("# ").strip()
    return topics


def read_guide(topic: str) -> str:
    """The explainer for ``topic``; raises ``KeyError`` with the valid topics otherwise."""
    name = topic.strip().lower().replace("-", "_").replace(" ", "_").removesuffix(".md")
    aliases = {
        "ik": "ik_fk",
        "fk": "ik_fk",
        "fulcrum": "contacts",
        "fulcrums": "contacts",
        "physics": "autophysics",
        "poses": "posing",
        "block_poses": "posing",
        "walk": "posing",
        "collisions": "collision",
        "mocap": "reference",
        "video": "reference",
        "references": "reference",
    }
    name = aliases.get(name, name)
    path = KNOWLEDGE_DIR / f"{name}.md"
    if not path.is_file():
        raise KeyError(f"No guide topic {topic!r}. Topics: {', '.join(guide_topics())}")
    return path.read_text(encoding="utf-8")


@mcp.tool()
def cascadeur_guide(topic: str | None = None) -> dict:
    """How Cascadeur works and how to use it well. Read before using a feature you don't know.

    Without ``topic``: the list of topics. Topics: ``workflow`` (the animator's loop and
    the golden rules), ``autoposing``, ``posing`` (the ``block_poses`` pose spec, a walk
    cycle in numbers, closing a loop), ``contacts`` (fulcrum points, fixation),
    ``autophysics``, ``collision``, ``ik_fk`` (key types and arcs), ``timing`` (animation
    principles), ``api`` (the csc Python API and crash-safe scripting), ``troubleshooting``.
    """
    if not topic:
        return {
            "topics": guide_topics(),
            "hint": "Call cascadeur_guide(topic) for one. Start with 'workflow'.",
        }
    try:
        return {"topic": topic, "text": read_guide(topic)}
    except KeyError as exc:
        return {"error": str(exc.args[0]), "topics": list(guide_topics())}


@mcp.resource("cascadeur://guide")
def guide_index_resource() -> str:
    """The Cascadeur workflow guide, with the list of deeper topics."""
    topics = "\n".join(f"- cascadeur://guide/{k}: {v}" for k, v in guide_topics().items())
    return read_guide("workflow") + "\n\n## More topics\n\n" + topics + "\n"


@mcp.resource("cascadeur://guide/{topic}")
def guide_topic_resource(topic: str) -> str:
    """One Cascadeur guide topic (autoposing, contacts, autophysics, collision, ik_fk, ...)."""
    return read_guide(topic)


# ----------------------------------------------------------------------------
# The Cascadeur install
# ----------------------------------------------------------------------------


def install_candidates() -> list[Path]:
    """Where Cascadeur may be installed. ``CASCADEUR_DIR``, when set, is the only answer."""
    if os.environ.get(INSTALL_ENV):
        return [Path(os.environ[INSTALL_ENV])]
    out = [Path(r"C:\Program Files\Cascadeur")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "Cascadeur")
    out.append(Path("/Applications/Cascadeur.app/Contents/Resources"))
    return out


def _installed_at(root: Path) -> float:
    """When this install was written: the newest of its program file and its scripts."""
    times = []
    for item in (root / "cascadeur.exe", root / "resources" / "scripts"):
        try:
            times.append(item.stat().st_mtime)
        except OSError:
            continue
    return max(times, default=0.0)


def find_install() -> Path | None:
    """The Cascadeur install to read: the most recently installed one that has scripts.

    Two versions can sit side by side (2026.2 under ``%LOCALAPPDATA%``, 2026.3 under
    ``Program Files``); the stubs must come from the newer one. ``CASCADEUR_DIR`` pins it.
    """
    found = [r for r in install_candidates() if (r / "resources" / "scripts").is_dir()]
    return max(found, key=_installed_at) if found else None


def _no_install_error() -> dict:
    tried = [str(p) for p in install_candidates()]
    return {
        "error": "Cascadeur install not found.",
        "fix": f"Set {INSTALL_ENV} to the folder that contains resources\\scripts "
        "(for example C:\\Program Files\\Cascadeur) in the MCP server's environment.",
        "tried": tried,
    }


@dataclass(frozen=True)
class ApiEntry:
    qualname: str
    kind: str  # module | class | function | method | attribute
    signature: str
    doc: str
    file: str
    line: int


def _module_name(stubs: Path, path: Path) -> str:
    parts = list(path.relative_to(stubs).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"def {node.name}({ast.unparse(node.args)}){ret}"


def _class_signature(node: ast.ClassDef) -> str:
    bases = ", ".join(ast.unparse(b) for b in node.bases)
    return f"class {node.name}({bases})" if bases else f"class {node.name}"


def _first_line(doc: str | None) -> str:
    return (doc or "").strip().splitlines()[0] if doc and doc.strip() else ""


def _index_file(stubs: Path, path: Path) -> list[ApiEntry]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []
    module = _module_name(stubs, path)
    rel = str(path.relative_to(stubs.parent.parent.parent))
    entries = [
        ApiEntry(module, "module", f"module {module}", _first_line(ast.get_docstring(tree)), rel, 1)
    ]

    def walk(body: list[ast.stmt], prefix: str, in_class: bool) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                q = f"{prefix}.{node.name}"
                entries.append(
                    ApiEntry(
                        q,
                        "class",
                        _class_signature(node),
                        _first_line(ast.get_docstring(node)),
                        rel,
                        node.lineno,
                    )
                )
                walk(node.body, q, True)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f"{prefix}.{node.name}"
                entries.append(
                    ApiEntry(
                        q,
                        "method" if in_class else "function",
                        _signature(node),
                        _first_line(ast.get_docstring(node)),
                        rel,
                        node.lineno,
                    )
                )
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                q = f"{prefix}.{node.target.id}"
                entries.append(
                    ApiEntry(
                        q,
                        "attribute",
                        f"{node.target.id}: {ast.unparse(node.annotation)}",
                        "",
                        rel,
                        node.lineno,
                    )
                )

    walk(tree.body, module, False)
    return entries


@lru_cache(maxsize=4)
def _stub_index(stubs: str, stamp: float) -> tuple[ApiEntry, ...]:
    root = Path(stubs)
    out: list[ApiEntry] = []
    for path in sorted(root.rglob("*.pyi")):
        out += _index_file(root, path)
    return tuple(out)


def stub_index(install: Path) -> tuple[ApiEntry, ...]:
    stubs = install / STUBS_SUBDIR
    if not stubs.is_dir():
        return ()
    return _stub_index(str(stubs), stubs.stat().st_mtime)


# Ranking bonus per kind: a class or function is a better first hit than an enum value.
KIND_BONUS = {"class": 2, "function": 1, "method": 1, "module": 1, "attribute": -3}


def _norm(text: str) -> str:
    """Lowercase and drop underscores, so ``auto_posing`` and ``AutoPosing`` compare equal."""
    return text.lower().replace("_", "")


def _stem(token: str) -> str:
    """Drop a plural ``s``: ``autophysics`` finds ``AutoPhysicTool``, ``layers`` ``layer``."""
    if len(token) >= 4 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(query: str) -> list[str]:
    return [_stem(_norm(t)) for t in re.split(r"[^a-z0-9_]+", query.lower()) if _norm(t)]


SHORT_TOKEN = 3  # tokens this short match whole words only: "pin" must not hit "typing"


def _words(text: str) -> list[str]:
    """Identifier and prose words, split at camelCase, underscores, dots and spaces."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", text)]


def _contains(tok: str, text: str, words: list[str]) -> bool:
    if len(tok) <= SHORT_TOKEN:
        return any(w == tok or _stem(w) == tok for w in words)
    return tok in text


def _score(entry: ApiEntry, tokens: list[str]) -> int:
    name = _norm(entry.qualname)
    leaf = name.rsplit(".", 1)[-1]
    rest = _norm(entry.doc) + " " + _norm(entry.signature)
    leaf_words = _words(entry.qualname.rsplit(".", 1)[-1])
    name_words = _words(entry.qualname)
    rest_words = _words(entry.doc + " " + entry.signature)
    score = 0
    for tok in tokens:
        if tok in (leaf, _stem(leaf)):
            score += 6
        elif _contains(tok, leaf, leaf_words):
            score += 4
        elif _contains(tok, name, name_words):
            score += 2
        elif _contains(tok, rest, rest_words):
            score += 1
        else:
            return 0
    return score + KIND_BONUS.get(entry.kind, 0)


def search_stubs(install: Path, query: str, limit: int) -> list[dict]:
    tokens = _tokens(query)
    if not tokens:
        return []
    scored = [(s, e) for e in stub_index(install) if (s := _score(e, tokens)) > 0]
    scored.sort(key=lambda se: (-se[0], len(se[1].qualname)))
    return [
        {
            "name": e.qualname,
            "kind": e.kind,
            "signature": e.signature,
            "doc": e.doc,
            "where": f"{e.file}:{e.line}",
        }
        for _, e in scored[:limit]
    ]


SCRIPT_CONTEXT = 2  # lines shown above and below a match
SCRIPT_MAX_WINDOW = 14  # a merged run of nearby matches never shows more lines than this


def search_scripts(install: Path, query: str, limit: int) -> list[dict]:
    """Lines in Cascadeur's bundled Python that use every word of ``query``.

    Matches close together in one file are merged into one hit (``match_lines`` lists them),
    so ``limit`` counts distinct places, not near-duplicate windows.
    """
    root = install / SCRIPTS_SUBDIR
    tokens = _tokens(query)
    if not root.is_dir() or not tokens:
        return []
    hits: list[dict] = []
    for count, path in enumerate(sorted(root.rglob("*.py"))):
        if count >= MAX_SCRIPT_FILES:
            break
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        current: dict | None = None
        for i, line in enumerate(lines):
            norm = _norm(line)
            if not all(t in norm for t in tokens):
                continue
            if any(len(t) <= SHORT_TOKEN for t in tokens):
                words = _words(line)
                if not all(_contains(t, norm, words) for t in tokens):
                    continue
            lo, hi = max(0, i - SCRIPT_CONTEXT), min(len(lines), i + SCRIPT_CONTEXT + 1)
            if current and lo <= current["hi"] and hi - current["lo"] <= SCRIPT_MAX_WINDOW:
                current["hi"] = hi
                current["match_lines"].append(i + 1)
                continue
            if len(hits) >= limit:
                break
            current = {"path": path, "lines": lines, "lo": lo, "hi": hi, "match_lines": [i + 1]}
            hits.append(current)
        if len(hits) >= limit:
            break
    return [
        {
            "where": f"{h['path'].relative_to(install)}:{h['match_lines'][0]}",
            "match_lines": h["match_lines"],
            "code": "\n".join(x[:MAX_LINE_CHARS] for x in h["lines"][h["lo"] : h["hi"]]),
        }
        for h in hits
    ]


@mcp.tool()
def search_cascadeur_api(query: str, kind: str = "api", limit: int = 20) -> dict:
    """Search Cascadeur's own Python API before writing ``execute_csc_code``.

    ``kind="api"`` (default) searches the ``.pyi`` stubs that ship with the installed
    Cascadeur: every module, class, method and attribute, with signatures. Every word of
    ``query`` must match (case, underscores and a plural "s" are ignored, so ``autophysics``
    finds ``AutoPhysicTool``) (e.g. ``"fulcrum"``, ``"layers editor key"``, ``"modify session"``).
    ``kind="scripts"`` searches Nekki's own bundled Python for lines using those words: real
    usage examples. ``kind="all"`` does both.

    Next step: ``get_cascadeur_api(name)`` for the full signatures of one class or module.
    Reads files on this PC; Cascadeur does not need to be running.
    """
    install = find_install()
    if install is None:
        return _no_install_error()
    limit = max(1, min(int(limit), 100))
    out: dict = {"query": query, "install": str(install)}
    if kind in ("api", "all"):
        if not (install / STUBS_SUBDIR).is_dir():
            out["api_note"] = (
                f"No stubs at {install / STUBS_SUBDIR}; they ship with "
                "Cascadeur 2026.2+. Use kind='scripts' or the csc://schema resource."
            )
        out["api"] = search_stubs(install, query, limit)
    if kind in ("scripts", "all"):
        out["scripts"] = search_scripts(install, query, limit)
    if kind not in ("api", "scripts", "all"):
        return {"error": f"kind must be 'api', 'scripts' or 'all', not {kind!r}"}
    if not out.get("api") and not out.get("scripts"):
        out["hint"] = (
            "Nothing matched. Try fewer or different words, kind='all', or "
            "list_actions(contains=...): many features exist only as actions."
        )
    return out


@mcp.tool()
def get_cascadeur_api(name: str, limit: int = 80) -> dict:
    """Exact signatures and docstrings for one module, class or function in Cascadeur's API.

    ``name`` is a full or trailing name from ``search_cascadeur_api``, e.g.
    ``"csc.model.ModelEditor"``, ``"ModelEditor"`` or ``"Scene.modify_with_session"``.
    A module or class also lists its members (up to ``limit``).
    """
    install = find_install()
    if install is None:
        return _no_install_error()
    index = stub_index(install)
    if not index:
        return {
            "error": f"No stubs found under {install / STUBS_SUBDIR}.",
            "fix": "Stubs ship with Cascadeur 2026.2+. Use search_cascadeur_api(kind='scripts').",
        }
    want = name.strip()
    matches = [e for e in index if e.qualname == want or e.qualname.endswith("." + want)]
    if not matches:
        near = search_stubs(install, want.replace(".", " "), 10)
        return {
            "error": f"{want!r} is not in the stubs.",
            "did_you_mean": [n["name"] for n in near],
        }
    if len(matches) > 1 and not any(e.qualname == want for e in matches):
        return {
            "ambiguous": [e.qualname for e in matches[:20]],
            "hint": "Call again with one of these full names.",
        }
    entry = next((e for e in matches if e.qualname == want), matches[0])
    result = {
        "name": entry.qualname,
        "kind": entry.kind,
        "signature": entry.signature,
        "doc": _full_doc(install, entry),
        "where": f"{entry.file}:{entry.line}",
    }
    if entry.kind in ("module", "class"):
        prefix = entry.qualname + "."
        members = [
            e
            for e in index
            if e.qualname.startswith(prefix) and "." not in e.qualname[len(prefix) :]
        ]
        result["members"] = [
            {
                "name": e.qualname[len(prefix) :],
                "kind": e.kind,
                "signature": e.signature,
                "doc": e.doc,
            }
            for e in members[:limit]
        ]
        if len(members) > limit:
            result["truncated"] = f"{len(members) - limit} more; raise limit to see them."
    return result


def _full_doc(install: Path, entry: ApiEntry) -> str:
    """The whole docstring of ``entry`` (the index keeps only its first line)."""
    path = install / entry.file
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return entry.doc
    if entry.kind == "module":
        return ast.get_docstring(tree) or ""
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.lineno == entry.line
        ):
            return ast.get_docstring(node) or ""
    return entry.doc
