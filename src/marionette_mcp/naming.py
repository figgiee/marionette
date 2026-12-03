"""File names and folders for saved scenes: say what the file is, and keep it tidy.

Scenes the model saves go to one place, laid out the same way every time::

    <projects>/<project>/<take>-v01.casc
    <projects>/<project>/<take>-v02.casc

``<projects>`` is ``Documents/Cascadeur/marionette-projects`` (``MARIONETTE_PROJECTS_DIR``
overrides). A project is the job (``ada-dash-vault``, ``cascy-walk-cycle``); a take is what
this file is within it (``vault-blocking``, ``walk-after-physics``). Names that say nothing
(``scene``, ``test``, ``untitled``, ``new``) are refused, so a folder never fills up with
files nobody can tell apart.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

PROJECTS_ENV = "MARIONETTE_PROJECTS_DIR"

# Words that describe no scene in particular, alone or with a number ("test2", "scene-3").
GENERIC = {
    "anim",
    "animation",
    "asdf",
    "casc",
    "cascadeur",
    "copy",
    "file",
    "final",
    "new",
    "project",
    "scene",
    "take",
    "temp",
    "test",
    "tmp",
    "untitled",
    "work",
}

_VERSION = re.compile(r"-v(\d{2,})$")


def projects_root() -> Path:
    env = os.environ.get(PROJECTS_ENV)
    if env:
        return Path(env)
    return Path(os.path.expanduser("~")) / "Documents" / "Cascadeur" / "marionette-projects"


def slug(text: str) -> str:
    """``"Ada: Dash Vault!"`` as ``ada-dash-vault``: lowercase words joined by hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")


def is_generic(name: str) -> bool:
    """True when a name says nothing about what the file holds."""
    words = [w for w in slug(name).split("-") if w and not w.isdigit() and not _is_version(w)]
    return not words or all(w in GENERIC for w in words) or len("".join(words)) < 3


def _is_version(word: str) -> bool:
    return bool(re.fullmatch(r"v\d+", word))


def naming_problem(project: str, take: str) -> str | None:
    """Why this project/take pair is not a usable name, or None when it is."""
    if is_generic(project):
        return (
            f"project {project!r} doesn't say what the job is. Name the character and the "
            "move or shot, for example 'cascy-walk-cycle' or 'ada-dash-vault'."
        )
    if is_generic(take):
        return (
            f"take {take!r} doesn't say what this file is. Name the stage or variant, for "
            "example 'blocking', 'after-physics' or 'heavier-landing'."
        )
    return None


def versions(folder: Path, take: str) -> list[int]:
    """Version numbers already saved for ``take`` in ``folder``, lowest first."""
    found = []
    if folder.is_dir():
        for path in folder.glob(f"{slug(take)}-v*.casc"):
            match = _VERSION.search(path.stem)
            if match and path.stem[: match.start()] == slug(take):
                found.append(int(match.group(1)))
    return sorted(found)


def take_path(project: str, take: str, new_version: bool = False) -> Path:
    """Where a take is saved: its latest version, or the next one with ``new_version``.

    The first save of a take is ``-v01``. Saving again replaces the latest version, so
    routine saves don't pile up; ``new_version`` starts ``-v02``, ``-v03`` and so on.
    """
    problem = naming_problem(project, take)
    if problem:
        raise ValueError(problem)
    folder = projects_root() / slug(project)
    have = versions(folder, take)
    number = (have[-1] + 1 if new_version else have[-1]) if have else 1
    return folder / f"{slug(take)}-v{number:02d}.casc"


def name_note(path: str) -> str | None:
    """A nudge for an explicit path whose file name says nothing, or None when it is fine."""
    stem = Path(str(path).replace("\\", "/")).stem
    if is_generic(stem):
        return (
            f"'{stem}' won't mean anything in a week. Prefer save_scene(project=..., take=...), "
            "which files the scene as <project>/<take>-v01.casc."
        )
    return None
