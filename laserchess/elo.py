"""Elo ratings as in rated chess: each match moves its two participants' ratings.

Ratings are stored state, updated when a match is recorded (see ``GameStore``).
They depend on the order matches were played in, and deleting a match does not
undo its effect. :func:`replay` rebuilds them from scratch from the stored
matches, in :func:`replay_order`, which gives the same result every time.

The same rules apply to engines and to players' accounts:

- Everyone starts at ``BASE_RATING``.
- After a match, each side gains ``K * (score - expected)``, where the score is
  1 for a win, 1/2 for a draw and 0 for a loss, and ``expected`` comes from the
  rating difference: ``1 / (1 + 10 ** ((theirs - mine) / 400))``.
- K is ``K_NEW`` for a participant's first ``NEW_GAMES`` rated matches, so new
  entries find their level quickly, and ``K_ESTABLISHED`` afterwards (as FIDE
  does, each side uses its own K).
- A match of an engine or player against itself is not rated.
"""

from __future__ import annotations

from typing import Any, Iterable

BASE_RATING = 1500.0
K_NEW = 40.0
K_ESTABLISHED = 20.0
NEW_GAMES = 20

#: ``{participant id: {"rating": float, "games": rated matches played}}``
Ratings = dict[str, dict[str, float]]


def expected(mine: float, theirs: float) -> float:
    """The score expected against an opponent, from 0 to 1."""
    return 1 / (1 + 10 ** ((theirs - mine) / 400))


def k_factor(games: float) -> float:
    return K_NEW if games < NEW_GAMES else K_ESTABLISHED


def updates(match: dict[str, Any], current: Ratings) -> Ratings:
    """The new entries of the match's two participants; ``current`` is left unchanged.

    ``match`` is a stored match: ``engines`` lists the two sides' ``id`` in
    turn order, and ``winner`` indexes it (``None`` for a draw).
    """
    ids = [side["id"] for side in match["engines"]]
    if ids[0] == ids[1]:
        return {}
    before = [current.get(key, {"rating": BASE_RATING, "games": 0}) for key in ids]
    winner = match["winner"]
    scores = [0.5, 0.5] if winner is None else [float(winner == 0), float(winner == 1)]
    result = {}
    for seat, key in enumerate(ids):
        mine, theirs = before[seat]["rating"], before[1 - seat]["rating"]
        change = k_factor(before[seat]["games"]) * (scores[seat] - expected(mine, theirs))
        result[key] = {"rating": mine + change, "games": before[seat]["games"] + 1}
    return result


def replay_order(match: dict[str, Any]) -> tuple[float, str]:
    """Oldest first; matches from the same moment in order of their ids, which are unique."""
    return match["played"], match["id"]


def replay(matches: Iterable[dict[str, Any]]) -> Ratings:
    """Everyone's ratings after playing ``matches`` in :func:`replay_order`, starting from scratch."""
    ratings: Ratings = {}
    for match in sorted(matches, key=replay_order):
        ratings.update(updates(match, ratings))
    return ratings
