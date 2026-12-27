"""The ``alphabeta`` engine: alpha-beta search with a pluggable evaluation function.

Create an instance (saved as ``saved_engines/<name>.json``) from the project
folder with either of::

    python3 laserchess/engines/alphabeta.py [--name NAME] [options]
    python3 -m laserchess.engines.alphabeta [--name NAME] [options]

``--name`` is what the web page, leaderboard and tournament call the instance.
It uses lowercase letters, digits and hyphens; without it, ``alphabeta``,
``alphabeta-2``... is used. ``--help`` lists everything.

Parameters:

``--depth N``
    Most plies to search (default 6, at least 1).
``--time-limit SECONDS``
    Most time to spend on a move (default 2.0).
``--evaluator NAME``
    Evaluation function: ``standard`` (default), ``material``, ``beam-pressure``
    or one registered with ``--import``.
``--seed N``
    Makes the choice between equally scored moves repeatable. It does not count
    towards which engine this is. Without it, web games differ each time and
    tournaments derive a seed for each game from ``--seed``.
``--evaluator-params JSON``
    Weights for the evaluator, e.g. ``'{"mobility": 0}'``. ``standard`` and
    ``material`` take ``material``, ``threat_to_move``, ``threat_waiting``,
    ``coverage``, ``mobility``, ``royal_value`` and ``piece_values``;
    ``beam-pressure`` takes none.

Example::

    python3 laserchess/engines/alphabeta.py --name quick --depth 4 --time-limit 0.5 --evaluator material

The same can be done with ``POST /engines`` (or the Engines page)::

    {"name": "my-alphabeta", "engine": "alphabeta", "options": {}}
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:  # run as a file: make ``laserchess`` importable
    import sys
    from pathlib import Path

    sys.path[0] = str(Path(__file__).resolve().parents[2])

import math
import random
import time
from typing import Any

from laserchess.engine import Game
from laserchess.engines.base import Engine, EngineError
from laserchess.engines.evaluation import EVALUATORS, Evaluator, FunctionEvaluator, create_evaluator
from laserchess.engines.fingerprint import fingerprint

WIN = 1_000_000.0
EXACT, LOWER, UPPER = 0, 1, 2


class SearchTimeout(Exception):
    """Raised internally when the time limit is reached mid-search."""


def _action_key(action: dict[str, Any]) -> tuple:
    return (
        action["type"],
        action["piece_id"],
        action.get("x"),
        action.get("y"),
        action.get("direction"),
        action.get("target_id"),
    )


class AlphaBetaEngine(Engine):
    """Minimax search with alpha-beta pruning.

    * Iterative deepening up to ``depth`` plies, stopping at ``time_limit``
      seconds; the best move of the deepest completed iteration is played.
    * Transposition table, killer moves and history heuristic for ordering.
    * Draws follow the game's own rules, including positions already played.
    * Moves that score equally well are chosen between at random (``seed``).
    * With three or more players, the search is "paranoid": every opponent is
      assumed to play against the engine's player.

    The evaluation function is chosen with the ``evaluator`` option (a name
    from the evaluator registry) and configured with ``evaluator_params``. From
    Python you can also pass an :class:`Evaluator` instance or a plain
    ``fn(game, player) -> float`` as ``evaluator``.
    """

    name = "alphabeta"
    description = "Alpha-beta search with iterative deepening and a selectable evaluation function."
    options = {"depth": 6, "time_limit": 2.0, "evaluator": "standard", "evaluator_params": {}, "seed": None}

    def __init__(self, **options: Any):
        custom = options.get("evaluator")
        if isinstance(custom, Evaluator) or (callable(custom) and not isinstance(custom, (str, type))):
            options = {key: value for key, value in options.items() if key != "evaluator"}
        else:
            custom = None
        super().__init__(**options)
        if self.options["depth"] < 1:
            raise EngineError("depth must be at least 1.")
        if self.options["time_limit"] <= 0:
            raise EngineError("time_limit must be positive.")
        if custom is None:
            self.evaluator = create_evaluator(self.options["evaluator"], self.options["evaluator_params"])
        else:
            if self.options["evaluator_params"]:
                raise EngineError("evaluator_params only applies to evaluators selected by name.")
            self.evaluator = custom if isinstance(custom, Evaluator) else FunctionEvaluator(
                custom, getattr(custom, "__name__", "custom")
            )
            self.options["evaluator"] = self.evaluator.name or "custom"
        self.rng = random.Random(self.options["seed"])

    @classmethod
    def option_choices(cls) -> dict[str, list[Any]]:
        return {"evaluator": sorted(EVALUATORS)}

    def identity(self) -> dict[str, Any]:
        identity = super().identity()
        evaluator = self.evaluator
        # Resolved parameters, so a changed default counts as a different engine.
        identity["options"] = {**identity["options"], "evaluator_params": dict(evaluator.params)}
        identity["version"] += "." + fingerprint(*evaluator.code())
        return identity

    # ------------------------------------------------------------------ search

    def choose_action(self, game: Game) -> dict[str, Any]:
        started = time.monotonic()
        self.deadline = started + self.options["time_limit"]
        self.root = game.current_player
        self.nodes = 0
        self.table: dict[tuple, tuple[int, float, int, dict[str, Any] | None]] = {}
        self.killers: dict[int, list[tuple]] = {}
        self.history: dict[tuple, int] = {}
        self.evaluator.prepare(game)

        actions = game.legal_actions()
        best, best_score, completed = None, -math.inf, 0
        if len(actions) > 1:
            for depth in range(1, self.options["depth"] + 1):
                self.partial: tuple[list[dict[str, Any]], float] | None = None
                try:
                    equal, best_score = self._root(game, depth, actions, best)
                    best = self.rng.choice(equal)
                    completed = depth
                except SearchTimeout:
                    # Moves are searched best-first, so a move that beat the
                    # previous best in the unfinished iteration is still usable.
                    if self.partial is not None and self.partial[1] > best_score:
                        equal, best_score = self.partial
                        best = self.rng.choice(equal)
                    break
                if abs(best_score) >= WIN / 2:
                    break  # forced win or loss found; deeper search won't change it
        if best is None:  # one legal action, or no time to score any
            best, best_score = self.rng.choice(actions), 0.0
        self.stats = {
            "depth": completed,
            "nodes": self.nodes,
            "score": best_score,
            "seconds": round(time.monotonic() - started, 3),
            "evaluator": self.evaluator.name,
        }
        return best

    def _ordered(self, actions: list[dict[str, Any]], ply: int, first: dict[str, Any] | None) -> list[dict[str, Any]]:
        killers = self.killers.get(ply, ())
        history = self.history
        first_key = _action_key(first) if first is not None else None

        def priority(action: dict[str, Any]) -> tuple[int, int]:
            key = _action_key(action)
            if key == first_key:
                return (0, 0)
            if key in killers:
                return (1, 0)
            return (2, -history.get(key, 0))

        return sorted(actions, key=priority)

    def _root(
        self, game: Game, depth: int, actions: list[dict[str, Any]], previous_best: dict[str, Any] | None
    ) -> tuple[list[dict[str, Any]], float]:
        """Every action with the best score, and that score."""
        equal: list[dict[str, Any]] = []
        best_score = -math.inf
        for action in self._ordered(actions, 0, previous_best):
            # Just below the best, so that another action with the same score is not cut off.
            alpha = math.nextafter(best_score, -math.inf)
            game.make_move(action)
            try:
                score = self._search(game, depth - 1, alpha, math.inf, 1)
            finally:
                game.unmake_move()
            if score > best_score:
                equal, best_score = [action], score
            elif score == best_score:
                equal.append(action)
            self.partial = (equal, best_score)
        self.table[self._table_key(game)] = (depth, best_score, EXACT, equal[0])
        return equal, best_score

    @staticmethod
    def _table_key(game: Game) -> tuple:
        # The draw rules make a position's value depend on more than its pieces.
        return game.state_key(), game.quiet_moves, game.repetitions

    def _search(self, game: Game, depth: int, alpha: float, beta: float, ply: int) -> float:
        self.nodes += 1
        if not self.nodes & 511 and time.monotonic() > self.deadline:
            raise SearchTimeout
        if game.game_over:
            if game.winner is None:
                return 0.0
            return WIN - ply if game.winner == self.root else -WIN + ply
        if depth <= 0:
            return self.evaluator.evaluate(game, self.root)

        key = self._table_key(game)
        entry = self.table.get(key)
        table_move = None
        if entry is not None:
            entry_depth, value, flag, table_move = entry
            if entry_depth >= depth:
                if flag == EXACT:
                    return value
                if flag == LOWER:
                    alpha = max(alpha, value)
                elif flag == UPPER:
                    beta = min(beta, value)
                if alpha >= beta:
                    return value

        actions = game.legal_actions()
        if not actions:
            return self.evaluator.evaluate(game, self.root)

        maximizing = game.current_player == self.root
        original_alpha, original_beta = alpha, beta
        best_value = -float("inf") if maximizing else float("inf")
        best_move = None
        for action in self._ordered(actions, ply, table_move):
            game.make_move(action)
            try:
                value = self._search(game, depth - 1, alpha, beta, ply + 1)
            finally:
                game.unmake_move()
            if maximizing:
                if value > best_value:
                    best_value, best_move = value, action
                alpha = max(alpha, value)
            else:
                if value < best_value:
                    best_value, best_move = value, action
                beta = min(beta, value)
            if alpha >= beta:
                action_key = _action_key(action)
                killers = self.killers.setdefault(ply, [])
                if action_key not in killers:
                    killers.insert(0, action_key)
                    del killers[2:]
                self.history[action_key] = self.history.get(action_key, 0) + depth * depth
                break

        if best_value <= original_alpha:
            flag = UPPER
        elif best_value >= original_beta:
            flag = LOWER
        else:
            flag = EXACT
        self.table[key] = (depth, best_value, flag, best_move)
        return best_value


if __name__ == "__main__":
    from laserchess.engines.cli import main

    raise SystemExit(main("alphabeta"))
