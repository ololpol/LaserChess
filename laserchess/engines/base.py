"""Base class that every computer engine inherits from."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any, ClassVar

from ..engine import Game, GameError
from .fingerprint import fingerprint


class EngineError(GameError):
    """Raised when an engine is misconfigured or fails to produce a legal action."""


MOVE_TIMEOUT = 60.0  # an engine that takes longer than this has failed to answer


class EngineTimeout(BaseException):
    """An engine did not answer in time.

    Not an ``Exception``, so that an engine's own error handling cannot swallow it.
    """


def move_timeout(options: dict[str, Any]) -> float:
    """How long to wait for a move: generous for engines configured to think for long."""
    limit = options.get("time_limit")
    return max(MOVE_TIMEOUT, 2 * limit) if isinstance(limit, (int, float)) else MOVE_TIMEOUT


def validate_options(defaults: dict[str, Any], given: dict[str, Any], label: str) -> dict[str, Any]:
    """Merge ``given`` into ``defaults``, type-checking each value against its default.

    A default of ``None`` accepts any value; ints are accepted (and converted)
    where a float is expected; bools are never accepted as numbers.
    """
    unknown = set(given) - set(defaults)
    if unknown:
        raise EngineError(f"Unknown option(s) for {label}: {', '.join(sorted(unknown))}.")
    resolved = {key: deepcopy(value) for key, value in defaults.items()}
    for key, value in given.items():
        default = defaults[key]
        expected = type(default)
        if default is None:
            ok = True
        elif type(value) is bool and expected is not bool:
            ok = False
        elif expected is float:
            ok = type(value) in (int, float)
        else:
            ok = type(value) is expected
        if not ok:
            raise EngineError(f"Option {key!r} for {label} must be of type {expected.__name__}.")
        if expected is float and not math.isfinite(value):
            raise EngineError(f"Option {key!r} for {label} must be a finite number.")
        resolved[key] = float(value) if expected is float else value
    return resolved


class Engine(ABC):
    """A computer player for any setup the :class:`~laserchess.engine.Game` accepts.

    Subclasses must set ``name`` (the identifier clients request it by) and
    implement :meth:`choose_action`. They may also declare tunable ``options``
    as ``{option_name: default_value}``; values supplied by a client are
    type-checked against the defaults and exposed as ``self.options``.

    Engines never touch the live game. :meth:`choose_action` receives a private
    copy, so it is free to call ``game.copy()``, ``legal_actions()`` and
    ``apply_action()`` to search ahead. The returned action is validated by the
    real game before it is applied.

    Because setups are configurable, an engine that only understands some
    variants should override :meth:`supports` to reject the rest.
    """

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    options: ClassVar[dict[str, Any]] = {}
    #: Options that do not affect playing strength, so do not separate engines on the leaderboard.
    irrelevant_options: ClassVar[tuple[str, ...]] = ("seed",)

    def __init__(self, **options: Any):
        self.options = validate_options(type(self).options, options, f"engine {self.name!r}")
        #: Optional statistics about the last search (depth, nodes, score...).
        #: Returned by the engine-move endpoint as ``stats`` when set.
        self.stats: dict[str, Any] | None = None
        #: Name of the saved engine this instance was made from, if any.
        self.label: str | None = None

    def supports(self, game: Game) -> bool:
        """Return whether this engine can play the given setup. Defaults to all setups."""
        return True

    @abstractmethod
    def choose_action(self, game: Game) -> dict[str, Any]:
        """Return one action for ``game.current_player``.

        The action must use the same format as ``Game.legal_actions()``, e.g.
        ``{"type": "move", "piece_id": "red-king", "x": 1, "y": 0}``.
        ``game`` is a private copy and may be mutated freely.
        """

    def select(self, game: Game) -> dict[str, Any]:
        """Run the engine safely against a live game and return a legal action.

        Called by the server; subclasses should not normally override it.
        """
        if game.game_over:
            raise EngineError("The game is over.")
        if not self.supports(game):
            raise EngineError(f"Engine {self.name!r} does not support this game setup.")
        legal = game.legal_actions()
        if not legal:
            raise EngineError(f"{game.current_player} has no legal actions.")
        action = self.choose_action(game.copy())
        if action not in legal:
            raise EngineError(f"Engine {self.name!r} returned an illegal action: {action!r}.")
        return action

    def identity(self) -> dict[str, Any]:
        """What counts as the same engine on the leaderboard.

        By default: the name, the resolved options and a fingerprint of the code.
        Override it if something else decides how strong an instance is.
        """
        options = {key: value for key, value in self.options.items() if key not in self.irrelevant_options}
        code = [cls for cls in type(self).__mro__ if issubclass(cls, Engine) and cls is not Engine]
        return {"engine": self.name, "options": options, "version": fingerprint(*code)}

    @classmethod
    def option_choices(cls) -> dict[str, list[Any]]:
        """Optional allowed values per option, shown as drop-downs in the UI."""
        return {}

    @classmethod
    def info(cls) -> dict[str, Any]:
        """JSON-serialisable description used by ``GET /engines``."""
        return {
            "name": cls.name,
            "description": cls.description,
            "options": deepcopy(cls.options),
            "choices": cls.option_choices(),
        }
