"""The ``random`` engine: plays a uniformly random legal action.

Create an instance (saved as ``saved_engines/<name>.json``) from the project
folder with either of::

    python3 laserchess/engines/random_mover.py [--name NAME] [options]
    python3 -m laserchess.engines.random_mover [--name NAME] [options]

``--name`` is what the web page, leaderboard and tournament call the instance.
It uses lowercase letters, digits and hyphens; without it, ``random``,
``random-2``... is used. ``--help`` lists everything.

Parameters:

``--seed N``
    Number that makes the random choices repeatable (default: different each
    time). It does not affect strength, so engines differing only in seed count
    as the same engine.

Example::

    python3 laserchess/engines/random_mover.py --name dice --seed 7

The same can be done with ``POST /engines`` (or the Engines page)::

    {"name": "my-random", "engine": "random", "options": {}}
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


class RandomEngine(Engine):
    """Picks a uniformly random legal action."""

    name = "random"
    description = "Plays a uniformly random legal action."
    options = {"seed": None}

    def __init__(self, **options: Any):
        super().__init__(**options)
        self.rng = random.Random(self.options["seed"])

    def choose_action(self, game: Game) -> dict[str, Any]:
        return self.rng.choice(game.legal_actions())


if __name__ == "__main__":
    from laserchess.engines.cli import main

    raise SystemExit(main("random"))
