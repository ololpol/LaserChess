"""Boards saved from the editor: one JSON file each in ``saved_boards/``.

``saved_boards/<name>.json`` holds ``{"description": ..., "setup": {...}}``.
The files are read on every use, so boards copied in or edited by hand appear
without a restart. Built-in boards (:mod:`laserchess.setups`) cannot be
replaced and take precedence over a file with the same name.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from .engine import Game, GameError
from .setup_check import MAX_SIDE, check_setup
from .setups import SETUPS

LOG = logging.getLogger("laserchess.saved_boards")
BOARDS_DIR = Path(os.environ.get("LASERCHESS_BOARDS_DIR") or Path(__file__).resolve().parent.parent / "saved_boards")
MAX_NAME = 48
MAX_DESCRIPTION = 500
MAX_NESTING = 20
NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Windows cannot have files with these names, whatever the extension.
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(1, 10))}
_LOCK = Lock()


class BoardError(GameError):
    """A board cannot be saved, loaded or deleted as requested."""


class BoardConflict(Exception):
    """The saved board is not the version the request expected."""

    def __init__(self, message: str, revision: str | None):
        super().__init__(message)
        self.revision = revision


def valid_name(name: Any) -> bool:
    return (
        isinstance(name, str)
        and len(name) <= MAX_NAME
        and NAME_PATTERN.fullmatch(name) is not None
        and name not in RESERVED_NAMES
    )


def _path(name: Any) -> Path:
    if not valid_name(name):
        raise BoardError(
            f"Board names use lowercase letters, digits and single hyphens (up to {MAX_NAME} characters, "
            "and not a name the operating system reserves)."
        )
    return BOARDS_DIR / f"{name}.json"


def file_revision(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:16]


def _current_revision(path: Path) -> str | None:
    try:
        return file_revision(path.read_bytes())
    except FileNotFoundError:
        return None


def _too_deep(value: Any, depth: int = 0) -> bool:
    if depth > MAX_NESTING:
        return True
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return any(_too_deep(child, depth + 1) for child in children)


def encode(document: dict[str, Any]) -> bytes:
    if _too_deep(document):
        raise BoardError("The definition is nested too deeply.")
    try:
        # NaN and Infinity would make the whole board list unreadable for browsers.
        return (json.dumps(document, indent=2, allow_nan=False) + "\n").encode("utf-8")
    except ValueError as error:
        raise BoardError("The definition contains a number that is not valid JSON.") from error


def replace_file(path: Path, content: bytes, replace: Any, conflict: str) -> None:
    """Write a saved file, overwriting an existing one only if ``replace`` is its current revision."""
    with _LOCK:
        current = _current_revision(path)
        if current is not None and replace != current:
            raise BoardConflict(conflict, current)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.parent / f".{uuid4().hex}.tmp"
        try:
            with temporary.open("xb") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(path)  # atomic, so a crash never leaves half a file
        finally:
            temporary.unlink(missing_ok=True)


def delete_file(path: Path, revision: Any) -> bool:
    """Delete a saved file that is still at ``revision``. Returns whether it existed."""
    with _LOCK:
        current = _current_revision(path)
        if current is None:
            return False
        if revision != current:
            raise BoardConflict(f"{path.stem!r} has changed since it was loaded.", current)
        path.unlink()
        return True


def _read(path: Path) -> dict[str, Any]:
    """Load and validate one file, raising BoardError if it is not a usable board."""
    try:
        content = path.read_bytes()
        document = json.loads(content)
    except FileNotFoundError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        raise BoardError(f"{path.name} cannot be read: {error}") from error
    if not isinstance(document, dict) or not isinstance(document.get("description", ""), str):
        raise BoardError(f"{path.name} must be an object with a setup and a text description.")
    encode(document)
    setup = document.get("setup")
    game = Game(setup)
    if max(game.width, game.height) > MAX_SIDE:
        raise BoardError(f"{path.name} is larger than {MAX_SIDE}x{MAX_SIDE}.")
    return {
        "name": path.stem,
        "description": document.get("description", ""),
        "width": game.width,
        "height": game.height,
        "setup": setup,
        "revision": file_revision(content),
    }


def list_boards() -> list[dict[str, Any]]:
    """Every usable saved board, by name. Unusable files are logged and left out."""
    boards = []
    with _LOCK:
        for path in sorted(BOARDS_DIR.glob("*.json")):
            if not valid_name(path.stem) or path.stem in SETUPS:
                LOG.warning("Ignoring %s: not a usable board name", path)
                continue
            try:
                boards.append(_read(path))
            except FileNotFoundError:
                continue
            except GameError as error:
                LOG.warning("Ignoring %s: %s", path, error)
    return boards


def get_board(name: Any) -> dict[str, Any] | None:
    """The saved board called ``name``, or None if there is none."""
    if not valid_name(name) or name in SETUPS:
        return None
    with _LOCK:
        try:
            return _read(_path(name))
        except FileNotFoundError:
            return None


def save_board(name: Any, setup: Any, description: Any = "", replace: Any = None) -> dict[str, Any]:
    """Save a board and return it.

    An existing board is only overwritten when ``replace`` is its current
    revision; otherwise :class:`BoardConflict` carries that revision.
    """
    path = _path(name)
    if name in SETUPS:
        raise BoardError(f"{name!r} is a built-in board. Choose another name.")
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
        raise BoardError(f"The description must be text of at most {MAX_DESCRIPTION} characters.")
    content = encode({"description": description.strip(), "setup": setup})
    report = check_setup(setup)
    if report["problems"]:
        raise BoardError(" ".join(report["problems"]))
    replace_file(path, content, replace, f"A saved board called {name!r} already exists.")
    return _read(path)


def delete_board(name: Any, revision: Any) -> bool:
    """Delete a board that is still at ``revision``. Returns whether it existed."""
    return delete_file(_path(name), revision)
