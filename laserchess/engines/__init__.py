"""Computer engines and the registry the server uses to look them up.

Each engine type has its own file (``random_mover.py``, ``greedy.py``,
``alphabeta.py``), which also creates instances of it when run; see
:mod:`laserchess.saved_engines`. To add a type, write such a file and import and
register its class at the bottom of this one.
"""

from __future__ import annotations

import warnings
from typing import Any

from .base import Engine, EngineError

# ``python3 -m laserchess.engines.<file>`` imports this package, and so the file, before running it.
warnings.filterwarnings("ignore", r"'laserchess\.engines\.\w+' found in sys\.modules", RuntimeWarning)

ENGINES: dict[str, type[Engine]] = {}


def register(cls: type[Engine]) -> type[Engine]:
    """Register an engine class under its ``name``. Usable as a decorator."""
    if not (isinstance(cls, type) and issubclass(cls, Engine)):
        raise TypeError("Only Engine subclasses can be registered.")
    if not cls.name:
        raise ValueError(f"{cls.__name__} must define a non-empty 'name'.")
    if cls.name in ENGINES and ENGINES[cls.name] is not cls:
        raise ValueError(f"An engine named {cls.name!r} is already registered.")
    ENGINES[cls.name] = cls
    return cls


def create_engine(name: Any, options: Any = None) -> Engine:
    """Instantiate a registered engine, raising EngineError for bad input."""
    if not isinstance(name, str) or name not in ENGINES:
        raise EngineError(f"Unknown engine: {name!r}. Available: {', '.join(sorted(ENGINES))}.")
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise EngineError("Engine options must be a JSON object.")
    try:
        return ENGINES[name](**options)
    except EngineError:
        raise
    except Exception as error:
        raise EngineError(f"Could not configure engine {name!r}: {error}") from error


def list_engines() -> list[dict[str, Any]]:
    return [ENGINES[name].info() for name in sorted(ENGINES)]


from .alphabeta import AlphaBetaEngine  # noqa: E402
from .evaluation import (  # noqa: E402
    EVALUATORS,
    Evaluator,
    create_evaluator,
    list_evaluators,
    register_evaluator,
)
from .greedy import GreedyEngine  # noqa: E402
from .random_mover import RandomEngine  # noqa: E402

register(RandomEngine)
register(GreedyEngine)
register(AlphaBetaEngine)

__all__ = [
    "AlphaBetaEngine",
    "ENGINES",
    "EVALUATORS",
    "Evaluator",
    "create_evaluator",
    "list_evaluators",
    "register_evaluator",
    "Engine",
    "EngineError",
    "GreedyEngine",
    "RandomEngine",
    "create_engine",
    "list_engines",
    "register",
]
