"""The ``greedy`` engine: one-ply search on the difference in piece count.

Create an instance (saved as ``saved_engines/<name>.json``) from the project
folder with either of::

    python3 laserchess/engines/greedy.py [--name NAME] [options]
    python3 -m laserchess.engines.greedy [--name NAME] [options]

``--name`` is what the web page, leaderboard and tournament call the instance.
It uses lowercase letters, digits and hyphens; without it, ``greedy``,
``greedy-2``... is used. ``--help`` lists everything.

Parameters:

``--seed N``
    Number that makes the random choices repeatable (default: different each
    time). It does not affect strength, so engines differing only in seed count
    as the same engine.

Example::

    python3 laserchess/engines/greedy.py --name grabber

The same can be done with ``POST /engines`` (or the Engines page)::

    {"name": "my-greedy", "engine": "greedy", "options": {}}
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:  # run as a file: make ``laserchess`` importable
    import sys
    from pathlib import Path

    sys.path[0] = str(Path(__file__).resolve().parents[2])

import random
from typing import Any

from laserchess.engine import Game
from laserchess.engines.base import Engine


class GreedyEngine(Engine):
    """Looks one action ahead and maximises a simple material score.

    Winning ends the search immediately; otherwise the score is the number of
    pieces the engine owns minus the number of opposing pieces. Ties are broken
    randomly so the engine does not play identical games.
    """

    name = "greedy"
    description = "One-ply search: takes wins, then maximises piece count difference."
    options = {"seed": None}

    def __init__(self, **options: Any):
        super().__init__(**options)
        self.rng = random.Random(self.options["seed"])

    def choose_action(self, game: Game) -> dict[str, Any]:
        me = game.current_player
        best_score, best_actions = float("-inf"), []
        for action in game.legal_actions():
            trial = game.copy()
            trial.apply_action(action)
            score = self.evaluate(trial, me)
            if score > best_score:
                best_score, best_actions = score, [action]
            elif score == best_score:
                best_actions.append(action)
        return self.rng.choice(best_actions)

    @staticmethod
    def evaluate(game: Game, player: str) -> float:
        if game.game_over:
            if game.winner == player:
                return float("inf")
            return float("-inf") if game.winner is not None else 0.0
        return float(sum(1 if piece.owner == player else -1 for piece in game.pieces.values()))


if __name__ == "__main__":
    from laserchess.engines.cli import main

    raise SystemExit(main("greedy"))
