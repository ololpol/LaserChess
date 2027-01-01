"""Custom pieces and tiles saved from the creator: one JSON file each.

``saved_pieces/<name>.json`` holds ``{"description", "definition", "royal"}``
and ``saved_tiles/<name>.json`` holds ``{"description", "definition"}``. The
definition is what a setup has under ``piece_types`` or ``tile_types``.

This is only a library to build boards from: a board gets its own copy of each
definition it uses, so changing or deleting one here never changes a board or a
game. The files are read on every use, so ones copied in appear without a restart.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .engine import Game, GameError
from .saved_boards import (
    MAX_DESCRIPTION, RESERVED_NAMES, BoardError, delete_file, encode, file_revision, replace_file,
)
from .setups import PIECE_TYPES
from .tiles import BUILT_IN_TILES

LOG = logging.getLogger("laserchess.saved_parts")
ROOT = Path(__file__).resolve().parent.parent
DIRECTORIES = {
    "pieces": Path(os.environ.get("LASERCHESS_PIECES_DIR") or ROOT / "saved_pieces"),
    "tiles": Path(os.environ.get("LASERCHESS_TILES_DIR") or ROOT / "saved_tiles"),
}
MAX_NAME = 32
MAX_BYTES = 100_000
# Underscores, as in the built-in piece types: the pages show them as spaces.
NAME_PATTERN = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")


class PartError(BoardError):
    """A piece or tile cannot be saved, loaded or deleted as requested."""


def valid_name(name: Any) -> bool:
    return (
        isinstance(name, str)
        and len(name) <= MAX_NAME
        and NAME_PATTERN.fullmatch(name) is not None
        and name not in RESERVED_NAMES
    )


def _path(kind: str, name: Any) -> Path:
    if not valid_name(name):
        raise PartError(
            f"Names use lowercase letters, digits and single underscores (up to {MAX_NAME} characters, "
            "and not a name the operating system reserves)."
        )
    return DIRECTORIES[kind] / f"{name}.json"


def _check(kind: str, name: str, definition: Any, royal: Any, piece_types: dict[str, Any]) -> None:
    """Check a definition the way a game would, by setting one up with it."""
    if kind == "tiles" and name in BUILT_IN_TILES:
        raise PartError(f"{name!r} is a built-in tile. Choose another name.")
    if kind == "pieces":
        if name in PIECE_TYPES:
            raise PartError(f"{name!r} is a built-in piece. Choose another name.")
        if type(royal) is not bool:
            raise PartError("royal must be a boolean.")
        piece_types = {name: definition}
    types = {"piece_types": piece_types, "tile_types": {name: definition} if kind == "tiles" else {}}
    Game({"width": 1, "height": 1, "players": ["red", "blue"], **types})


def _read(kind: str, path: Path, piece_types: dict[str, Any]) -> dict[str, Any]:
    try:
        content = path.read_bytes()
        document = json.loads(content)
    except FileNotFoundError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        raise PartError(f"{path.name} cannot be read: {error}") from error
    if not isinstance(document, dict) or not isinstance(document.get("description", ""), str):
        raise PartError(f"{path.name} must be an object with a definition and a text description.")
    encode(document)
    royal = document.get("royal", False)
    _check(kind, path.stem, document.get("definition"), royal, piece_types)
    return {
        "name": path.stem,
        "description": document.get("description", ""),
        "definition": document["definition"],
        **({"royal": royal} if kind == "pieces" else {}),
        "revision": file_revision(content),
    }


def _list(kind: str, piece_types: dict[str, Any]) -> list[dict[str, Any]]:
    parts = []
    for path in sorted(DIRECTORIES[kind].glob("*.json")):
        try:
            if not valid_name(path.stem):
                raise PartError("not a usable name")
            parts.append(_read(kind, path, piece_types))
        except FileNotFoundError:
            continue
        except GameError as error:
            LOG.warning("Ignoring %s: %s", path, error)
    return parts


def known_pieces(saved: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The built-in and saved piece types, which a tile can turn a piece into."""
    saved = _list("pieces", {}) if saved is None else saved
    return {**PIECE_TYPES, **{piece["name"]: piece["definition"] for piece in saved}}


def list_parts() -> dict[str, list[dict[str, Any]]]:
    """Every usable saved piece and tile, by name. Unusable files are logged and left out."""
    pieces = _list("pieces", {})
    return {"pieces": pieces, "tiles": _list("tiles", known_pieces(pieces))}


def save_part(
    kind: str, name: Any, definition: Any, description: Any = "", royal: Any = False, replace: Any = None
) -> dict[str, Any]:
    """Save a piece or tile (``kind`` is "pieces" or "tiles") and return it.

    An existing one is only overwritten when ``replace`` is its current revision;
    otherwise :class:`~laserchess.saved_boards.BoardConflict` carries that revision.
    """
    path = _path(kind, name)
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION:
        raise PartError(f"The description must be text of at most {MAX_DESCRIPTION} characters.")
    document = {"description": description.strip(), "definition": definition}
    if kind == "pieces":
        document["royal"] = royal
    content = encode(document)
    if len(content) > MAX_BYTES:
        raise PartError("The definition is too long.")
    piece_types = known_pieces() if kind == "tiles" else {}
    _check(kind, name, definition, royal, piece_types)
    replace_file(path, content, replace, f"A saved {kind[:-1]} called {name!r} already exists.")
    return _read(kind, path, piece_types)


def delete_part(kind: str, name: Any, revision: Any) -> bool:
    """Delete a piece or tile that is still at ``revision``. Returns whether it existed."""
    return delete_file(_path(kind, name), revision)
