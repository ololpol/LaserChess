"""Evaluation functions for search engines such as :mod:`.alphabeta`.

An evaluator scores a *non-terminal* position from one player's point of view:
positive is good for that player. Wins and losses are scored by the search
itself, so evaluators never need to handle ``game.game_over``. Keep scores well
inside ``±100_000``; search reserves larger values for decided games.

Two ways to write one:

1. **Parameterised class** - subclass :class:`Evaluator`, declare ``params``
   with defaults, and read ``self.params`` in :meth:`Evaluator.evaluate`. The
   same class can then be instantiated with different weights, e.g. from the
   UI or the tournament script.

2. **Plain function** - any ``fn(game, player) -> float``. Decorate it with
   :func:`register_evaluator` to use it by name, or pass it directly as
   ``AlphaBetaEngine(evaluator=fn)``.

Both forms can be registered and then selected by name through the engine's
``evaluator`` option.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any, Callable, ClassVar

from ..engine import Game, PieceType
from .base import EngineError, validate_options

EvaluationFunction = Callable[[Game, str], float]

EVALUATORS: dict[str, type["Evaluator"]] = {}


class Evaluator(ABC):
    """Base class for evaluation functions."""

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    params: ClassVar[dict[str, Any]] = {}
    #: One line per parameter, shown when creating an engine. Set it after the class
    #: body: text inside the class would change the evaluator's leaderboard identity.
    param_help: ClassVar[dict[str, str]] = {}

    def __init__(self, **params: Any):
        self.params = validate_options(type(self).params, params, f"evaluator {self.name!r}")

    def prepare(self, game: Game) -> None:
        """Called once at the start of each search, before any :meth:`evaluate`.

        Override to precompute anything that depends only on the setup, such as
        piece values. ``game`` is the root position of the search.
        """

    @abstractmethod
    def evaluate(self, game: Game, player: str) -> float:
        """Score a non-terminal position from ``player``'s point of view."""

    def code(self) -> list[Any]:
        """The classes and functions that decide the score, for leaderboard identity."""
        return [cls for cls in type(self).__mro__ if issubclass(cls, Evaluator) and cls is not Evaluator]

    @classmethod
    def info(cls) -> dict[str, Any]:
        return {
            "name": cls.name,
            "description": cls.description,
            "params": deepcopy(cls.params),
            "param_help": dict(cls.param_help),
        }


class FunctionEvaluator(Evaluator):
    """Adapts a plain ``fn(game, player) -> float`` to the Evaluator interface."""

    def __init__(self, function: EvaluationFunction, name: str = "custom", **params: Any):
        self.name = name  # instance attribute so unregistered functions still have a label
        super().__init__(**params)
        self.function = function

    def evaluate(self, game: Game, player: str) -> float:
        return self.function(game, player)

    def code(self) -> list[Any]:
        own = [cls for cls in super().code() if cls is not FunctionEvaluator and "_generated" not in vars(cls)]
        return [*own, self.function]


def register_evaluator(obj: Any = None, *, name: str | None = None) -> Any:
    """Register an :class:`Evaluator` subclass or a plain evaluation function.

    Usable as ``@register_evaluator``, ``@register_evaluator(name="x")`` or
    ``register_evaluator(MyEvaluator)``. Functions are registered under their
    ``__name__`` unless ``name`` is given; their docstring becomes the
    description.
    """

    def decorate(target: Any) -> Any:
        if isinstance(target, type) and issubclass(target, Evaluator):
            cls = target
            if name is not None:
                cls.name = name
        elif callable(target):
            function = target
            label = name or function.__name__

            def __init__(self: FunctionEvaluator, **params: Any) -> None:
                FunctionEvaluator.__init__(self, function, label, **params)

            cls = type(
                f"{label.title().replace('-', '').replace('_', '')}Evaluator",
                (FunctionEvaluator,),
                {"name": label, "description": (function.__doc__ or "").strip(), "__init__": __init__, "_generated": True},
            )
        else:
            raise TypeError("register_evaluator expects an Evaluator subclass or a function.")
        if not cls.name:
            raise ValueError(f"{cls.__name__} must define a non-empty 'name'.")
        if cls.name in EVALUATORS and EVALUATORS[cls.name] is not cls:
            raise ValueError(f"An evaluator named {cls.name!r} is already registered.")
        EVALUATORS[cls.name] = cls
        return target

    return decorate(obj) if obj is not None else decorate


def create_evaluator(name: Any, params: Any = None) -> Evaluator:
    if not isinstance(name, str) or name not in EVALUATORS:
        raise EngineError(f"Unknown evaluator: {name!r}. Available: {', '.join(sorted(EVALUATORS))}.")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise EngineError("evaluator_params must be an object.")
    try:
        return EVALUATORS[name](**params)
    except EngineError:
        raise
    except Exception as error:
        raise EngineError(f"Could not configure evaluator {name!r}: {error}") from error


def list_evaluators() -> list[dict[str, Any]]:
    return [EVALUATORS[name].info() for name in sorted(EVALUATORS)]


# --------------------------------------------------------------------------
# Helpers shared by the built-in evaluators
# --------------------------------------------------------------------------


def derived_piece_value(kind: PieceType, royal: bool, royal_value: float) -> float:
    """Estimate a piece's worth from its configured abilities.

    Works for any setup: lasers are valuable, reflecting and protected faces
    add value, and royal pieces are worth ``royal_value``.
    """
    if royal:
        return royal_value
    value = 1.0
    if kind.can_fire:
        value += 3.0
    if kind.ray_map is not None:
        value += 0.5 * sum(output is not None for output in kind.ray_map)
    protected = kind.destroy_on_hit
    protected_faces = (0 if protected else 4) if isinstance(protected, bool) else sum(not hit for hit in protected)
    value += 0.25 * protected_faces
    if kind.can_swap:
        value += 0.5
    return value


# --------------------------------------------------------------------------
# Built-in evaluators
# --------------------------------------------------------------------------


@register_evaluator
class StandardEvaluator(Evaluator):
    """Weighted sum of material, laser threats, beam coverage and mobility.

    * ``material``: own piece value minus opponents' piece value.
    * ``threat_to_move``: value of pieces the side to move's lasers currently
      hit. Any action fires those lasers, so these are near-certain losses for
      the victim unless the action itself breaks the beam.
    * ``threat_waiting``: the same for lasers of players not to move, which
      the victim may still be able to defend against.
    * ``coverage``: number of squares crossed by own beams minus opponents'.
    * ``mobility``: own number of actions minus the opponents' average. This
      is the most expensive term; set it to 0 to skip it.
    * ``royal_value``: value of royal pieces; ``piece_values`` overrides the
      derived value of any piece type by name.
    """

    name = "standard"
    description = "Material, laser threats, beam coverage and mobility, with tunable weights."
    params = {
        "material": 1.0,
        "threat_to_move": 0.8,
        "threat_waiting": 0.3,
        "coverage": 0.02,
        "mobility": 0.02,
        "royal_value": 20.0,
        "piece_values": {},
    }

    def __init__(self, **params: Any):
        super().__init__(**params)
        if self.params["royal_value"] < 0:
            raise EngineError("royal_value must not be negative.")
        overrides = self.params["piece_values"]
        if any(
            type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in overrides.values()
        ):
            raise EngineError("piece_values must map piece type names to numbers that are not negative.")

    def prepare(self, game: Game) -> None:
        overrides = self.params["piece_values"]
        royal = set(game.royal_piece_types)
        self.values = {
            name: float(overrides.get(name, derived_piece_value(kind, name in royal, self.params["royal_value"])))
            for name, kind in game.piece_types.items()
        }
        self.lasers = {name for name, kind in game.piece_types.items() if kind.can_fire}

    def evaluate(self, game: Game, player: str) -> float:
        p = self.params
        values = self.values
        score = 0.0
        if p["material"]:
            material = 0.0
            for piece in game.pieces.values():
                material += values[piece.kind] if piece.owner == player else -values[piece.kind]
            score += p["material"] * material

        if p["threat_to_move"] or p["threat_waiting"] or p["coverage"]:
            for piece in list(game.pieces.values()):
                if piece.kind not in self.lasers:
                    continue
                trace = game.trace_laser(piece.id)
                weight = p["threat_to_move"] if piece.owner == game.current_player else p["threat_waiting"]
                for victim_id in trace["destroyed"]:
                    victim = game.pieces[victim_id]
                    score += weight * (-values[victim.kind] if victim.owner == player else values[victim.kind])
                score += p["coverage"] * (len(trace["cells"]) if piece.owner == player else -len(trace["cells"]))

        if p["mobility"]:
            opponents = [other for other in game.players if other != player]
            own = len(game.actions_for(player))
            others = sum(len(game.actions_for(other)) for other in opponents) / len(opponents)
            score += p["mobility"] * (own - others)
        return score


StandardEvaluator.param_help = {
    "material": "Weight of the pieces on the board: the value of yours minus the value of your opponents'.",
    "threat_to_move": "Weight of pieces in the lasers of the player about to move. These are very likely to be lost.",
    "threat_waiting": "Weight of pieces in the lasers of players not about to move. These can still be defended.",
    "coverage": "Points per square your beams cross, minus those your opponents' beams cross.",
    "mobility": "Points per action available to you, minus the opponents' average. Slows the search; 0 skips it.",
    "royal_value": "What a royal piece (the king) is worth, compared with other pieces.",
    "piece_values": "Set the worth of particular piece types, replacing the value worked out from their abilities.",
}


@register_evaluator
class MaterialEvaluator(StandardEvaluator):
    """Only counts material: the StandardEvaluator with every other weight at 0."""

    name = "material"
    description = "Counts piece values only (derived from each piece's abilities)."
    params = {**StandardEvaluator.params, "threat_to_move": 0.0, "threat_waiting": 0.0, "coverage": 0.0, "mobility": 0.0}


@register_evaluator(name="beam-pressure")
def beam_pressure(game: Game, player: str) -> float:
    """Counts pieces and rewards beams that end close to enemy royal pieces.

    An example of a completely different, unparameterised evaluator written as
    a plain function: it ignores piece values and threats and instead measures
    how near each player's beams pass to the opposing royal pieces.
    """
    royal = set(game.royal_piece_types)
    score = 0.0
    royals: dict[str, list[tuple[int, int]]] = {}
    for piece in game.pieces.values():
        score += 1.0 if piece.owner == player else -1.0
        if piece.kind in royal:
            royals.setdefault(piece.owner, []).append((piece.x, piece.y))
    for piece in list(game.pieces.values()):
        if not game.piece_types[piece.kind].can_fire:
            continue
        cells = game.trace_laser(piece.id)["cells"]
        if not cells:
            continue
        targets = [cell for owner, positions in royals.items() if owner != piece.owner for cell in positions]
        if not targets:
            continue
        closest = min(abs(x - tx) + abs(y - ty) for x, y in cells for tx, ty in targets)
        pressure = 2.0 / (1 + closest)
        score += pressure if piece.owner == player else -pressure
    return score
