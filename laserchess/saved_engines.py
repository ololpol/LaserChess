"""Engine instances: one JSON file each in ``saved_engines/``.

``saved_engines/<name>.json`` holds ``{"engine": type, "options": {...},
"created": time}``. These are the engines that the web page, the leaderboard and
tournaments offer. The files are read on every use, so engines created or
removed while the server runs appear without a restart.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from .engines import Engine, EngineError, create_engine
from .matches import engine_id, participant
from .saved_boards import MAX_NAME, list_boards, valid_name
from .setups import SETUPS

LOG = logging.getLogger("laserchess.saved_engines")
ENGINES_DIR = Path(os.environ.get("LASERCHESS_ENGINES_DIR") or Path(__file__).resolve().parent.parent / "saved_engines")
_LOCK = Lock()


class EngineExists(Exception):
    """There is already a saved engine with that name or those settings."""


def path_for(name: Any) -> Path:
    if not valid_name(name):
        raise EngineError(
            f"Engine names use lowercase letters, digits and single hyphens (up to {MAX_NAME} characters, "
            "and not a name the operating system reserves)."
        )
    return ENGINES_DIR / f"{name}.json"


def _read(path: Path) -> dict[str, Any]:
    """One saved engine. If it cannot be used now, ``error`` says why."""
    record: dict[str, Any] = {"name": path.stem, "engine": None, "options": {}, "created": None}
    try:
        document = json.loads(path.read_bytes())
        record.update(engine=document["engine"], options=document["options"], created=document.get("created"))
        engine = create_engine(record["engine"], record["options"])
        record["id"] = engine_id(**participant(engine))
    except FileNotFoundError:
        raise
    except Exception as error:  # hand-edited files can be wrong in any way
        record["error"] = str(error) or type(error).__name__
    return record


def list_saved() -> list[dict[str, Any]]:
    """Every saved engine, by name, including unusable ones (which have ``error``)."""
    records = []
    for path in sorted(ENGINES_DIR.glob("*.json")):
        if not valid_name(path.stem):
            LOG.warning("Ignoring %s: not a usable engine name", path)
            continue
        try:
            records.append(_read(path))
        except FileNotFoundError:
            continue
    return records


def get(name: Any) -> dict[str, Any]:
    """The usable saved engine called ``name``; raises EngineError if there is none."""
    try:
        record = _read(path_for(name))
    except FileNotFoundError:
        raise EngineError(f"There is no saved engine called {name!r}.") from None
    if "error" in record:
        raise EngineError(f"Saved engine {name!r} cannot be used: {record['error']}")
    return record


def build(record: dict[str, Any]) -> Engine:
    """A fresh instance of a saved engine, labelled with its name."""
    engine = create_engine(record["engine"], record["options"])
    engine.label = record["name"]
    return engine


def _check_piece_names(engine: Engine) -> None:
    """A misspelled piece type would silently change nothing, so refuse ones no board has."""
    evaluator = getattr(engine, "evaluator", None)
    named = evaluator.params.get("piece_values") if evaluator is not None else None
    if not named:
        return
    boards = [entry["setup"] for entry in (*SETUPS.values(), *list_boards())]
    known = {kind for setup in boards for kind in setup["piece_types"]}
    unknown = set(named) - known
    if unknown:
        raise EngineError(
            f"Unknown piece type(s) in piece_values: {', '.join(sorted(unknown))}. "
            f"The built-in and saved boards have: {', '.join(sorted(known))}."
        )


def create(name: Any, engine_type: Any, options: Any = None) -> dict[str, Any]:
    """Validate and save a new engine. Without a ``name``, one is chosen.

    Saved engines are never overwritten, and two may not be the same engine to
    the leaderboard.
    """
    engine = create_engine(engine_type, options)
    _check_piece_names(engine)
    identity = engine_id(**participant(engine))
    document = {"engine": engine.name, "options": engine.options, "created": time.time()}
    try:
        content = json.dumps(document, indent=2, allow_nan=False) + "\n"
    except (TypeError, ValueError, RecursionError) as error:
        raise EngineError(f"The options cannot be saved as JSON: {error}") from error
    with _LOCK:
        for other in list_saved():
            if other.get("id") == identity:
                raise EngineExists(
                    f"{other['name']!r} already is this engine (same type, settings and code; the seed does not count)."
                )
        if name is None or name == "":
            name, number = engine.name, 1
            while path_for(name).exists():
                number += 1
                name = f"{engine.name}-{number}"
        path = path_for(name)
        if path.exists():
            raise EngineExists(f"A saved engine called {name!r} already exists.")
        ENGINES_DIR.mkdir(parents=True, exist_ok=True)
        temporary = ENGINES_DIR / f".{uuid4().hex}.tmp"
        try:
            with temporary.open("x", encoding="utf-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(path)  # atomic, so a crash never leaves half an engine
        finally:
            temporary.unlink(missing_ok=True)
        return _read(path)


def delete(name: Any) -> bool:
    """Delete a saved engine. Returns whether it existed."""
    path = path_for(name)
    with _LOCK:
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True


def version() -> str:
    """Changes whenever a saved engine is added, removed or edited."""
    digest = hashlib.sha256()
    for path in sorted(ENGINES_DIR.glob("*.json")):
        try:
            digest.update(path.name.encode("utf-8", "surrogateescape") + b"\0" + path.read_bytes() + b"\0")
        except OSError:
            continue
    return digest.hexdigest()[:12]
