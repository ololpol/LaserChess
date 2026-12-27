"""Standings computed from stored matches and ratings.

Records (wins, scores, speeds) are a pure function of the matches, so they can
be filtered, and deleting matches simply changes them. Ratings are Elo ratings
kept up to date as matches are recorded (see ``elo``); they are passed in.

:func:`ratings` and :func:`rating_margins` fit ratings to a set of results all
at once. The leaderboard no longer uses them; the evaluator experiment does.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from . import elo

BASE_RATING = 1500.0
PRIOR_GAMES = 2.0  # imaginary draws against a 1500 opponent, so few games cannot give wild ratings
RECENT_MATCHES = 40
_SCALE = math.log(10) / 400


def _expected(mine: float, theirs: float) -> float:
    return 1 / (1 + 10 ** ((theirs - mine) / 400))


def ratings(pairs: dict[tuple[str, str], list[int]]) -> dict[str, float]:
    """Elo-scale ratings that best explain all results at once, whatever order they came in.

    ``pairs`` maps ``(engine, opponent)`` to ``[wins, draws, losses]`` and has
    both directions. A draw counts as half a win.
    """
    opponents: dict[str, list[tuple[str, int]]] = {}
    points: dict[str, float] = {}
    for (engine, opponent), (wins, draws, losses) in sorted(pairs.items()):
        opponents.setdefault(engine, []).append((opponent, wins + draws + losses))
        points[engine] = points.get(engine, 0.0) + wins + 0.5 * draws
    rating = dict.fromkeys(opponents, BASE_RATING)
    for _ in range(500):
        largest = 0.0
        for engine, games in opponents.items():
            anchor = _expected(rating[engine], BASE_RATING)
            surplus = points[engine] + PRIOR_GAMES * (0.5 - anchor)
            information = PRIOR_GAMES * anchor * (1 - anchor)
            for opponent, count in games:
                expected = _expected(rating[engine], rating[opponent])
                surplus -= count * expected
                information += count * expected * (1 - expected)
            step = max(-200.0, min(200.0, surplus / (_SCALE * information)))
            rating[engine] += step
            largest = max(largest, abs(step))
        # Moving everyone together only affects the prior, and converges far too slowly by itself.
        anchors = [_expected(value, BASE_RATING) for value in rating.values()]
        if anchors:
            shift = sum(0.5 - p for p in anchors) / (_SCALE * sum(p * (1 - p) for p in anchors))
            shift = max(-100.0, min(100.0, shift))
            for engine in rating:
                rating[engine] += shift
            largest = max(largest, abs(shift))
        if largest < 0.01:
            break
    return rating


def rating_margins(pairs: dict[tuple[str, str], list[int]], rating: dict[str, float]) -> dict[str, float]:
    """95% half-widths of the ratings, relative to the average engine.

    From the curvature of the fit in :func:`ratings`. A draw is treated like the
    other results and games as independent, which errs on the wide side for draws.
    """
    names = sorted(rating)
    size = len(names)
    if not size:
        return {}
    index = {name: n for n, name in enumerate(names)}
    information = [[0.0] * size for _ in range(size)]
    for name, n in index.items():
        anchor = _expected(rating[name], BASE_RATING)
        information[n][n] += PRIOR_GAMES * anchor * (1 - anchor) * _SCALE**2
    for (engine, opponent), record in pairs.items():
        expected = _expected(rating[engine], rating[opponent])
        weight = sum(record) * expected * (1 - expected) * _SCALE**2
        information[index[engine]][index[engine]] += weight
        information[index[engine]][index[opponent]] -= weight
    # Invert by Gauss-Jordan; the matrix is positive definite thanks to the prior.
    rows = [row + [float(n == m) for m in range(size)] for n, row in enumerate(information)]
    for column in range(size):
        rows[column] = [value / rows[column][column] for value in rows[column]]
        for other in range(size):
            factor = rows[other][column]
            if other != column and factor:
                rows[other] = [value - factor * pivot for value, pivot in zip(rows[other], rows[column])]
    covariance = [row[size:] for row in rows]
    totals = [sum(row) for row in covariance]
    everything = sum(totals) / size**2
    return {
        name: 1.96 * math.sqrt(max(0.0, covariance[n][n] - 2 * totals[n] / size + everything))
        for name, n in index.items()
    }


def elo_difference(score: float) -> float:
    """Elo difference implied by a score fraction (clamped to avoid infinities)."""
    score = min(max(score, 0.01), 0.99)
    return -400 * math.log10(1 / score - 1)


def paired_interval(scores: list[float]) -> tuple[float, float]:
    """A 95% interval for a mean score from independent observations between 0 and 1.

    For tournaments an observation is the mean of an opening's two games, so the
    advantage an opening gives one side cancels out. An imaginary win and loss
    are added, so that a few identical results do not look certain.
    """
    padded = [*scores, 0.0, 1.0]
    mean = sum(padded) / len(padded)
    variance = sum((score - mean) ** 2 for score in padded) / (len(padded) - 1)
    half = 1.96 * math.sqrt(variance / len(padded))
    return max(0.0, mean - half), min(1.0, mean + half)


def wilson(points: float, games: int) -> list[float] | None:
    """A 95% interval for a score. Conservative when there are draws."""
    if not games:
        return None
    z = 1.96
    share = points / games
    scale = 1 + z * z / games
    middle = (share + z * z / (2 * games)) / scale
    spread = z * math.sqrt(share * (1 - share) / games + z * z / (4 * games * games)) / scale
    return [max(0.0, middle - spread), min(1.0, middle + spread)]


def _options_for(matches: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    for match in matches:
        if key == "board":
            value, name = match["board"]["id"], match["board"]["name"]
        else:
            value = name = match[key]
        counts[value] += 1
        names.pop(value, None)  # keeps the most recently used at the end
        names[value] = name
    return [{"id": value, "name": names[value], "matches": counts[value]} for value in reversed(list(names))]


def compute(
    matches: list[dict[str, Any]],
    engines: dict[str, dict[str, Any]],
    catalogue: list[dict[str, Any]],
    board: str | None = None,
    source: str | None = None,
    run: str | None = None,
    elo_ratings: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """The whole leaderboard page. ``matches`` is oldest first.

    ``elo_ratings`` are the stored ratings (see ``elo``). They cover every match,
    so filters change the records shown but not the ratings. Players' accounts
    and engines are rated together, so a game between a player and an engine
    moves both their ratings.
    """
    elo_ratings = elo_ratings or {}
    chosen = [
        match
        for match in matches
        if (board is None or match["board"]["id"] == board)
        and (source is None or match["source"] == source)
        and (run is None or match["run"] == run)
    ]
    rows: dict[str, dict[str, Any]] = {}

    def row_for(identifier: str, known: dict[str, Any]) -> dict[str, Any]:
        if identifier not in rows:
            rows[identifier] = {
                "id": identifier,
                "account": known.get("account"),  # a player's account name; None for an engine
                "engine": "" if "account" in known else known.get("engine", "unknown"),
                "options": known.get("options", {}),
                "version": known.get("version", ""),
                "label": "",
                "labels": [],
                "games": 0, "wins": 0, "draws": 0, "losses": 0, "self_play": 0,
                "as_first": [0, 0, 0],
                "as_second": [0, 0, 0],
                "turns": 0,
                "endings": Counter(),
                "last_played": None,
                "totals": Counter(),
            }
        return rows[identifier]

    pairs: dict[tuple[str, str], list[int]] = {}
    endings: Counter[str] = Counter()
    first_side = [0, 0, 0]
    for match in chosen:
        sides = match["engines"]
        mirror = sides[0]["id"] == sides[1]["id"]
        endings[match["reason"]] += 1
        first_side[1 if match["winner"] is None else 0 if match["winner"] == 0 else 2] += 1
        for seat, side in enumerate(sides):
            row = row_for(side["id"], engines.get(side["id"], {}))
            if side["label"]:
                if side["label"] not in row["labels"]:
                    row["labels"].append(side["label"])
                row["label"] = side["label"]
            row["last_played"] = match["played"]
            row["totals"].update(side["performance"])
            if mirror:
                # An engine against itself says nothing about its strength.
                row["self_play"] += seat == 0
                continue
            outcome = 1 if match["winner"] is None else 0 if match["winner"] == seat else 2
            row["games"] += 1
            row[("wins", "draws", "losses")[outcome]] += 1
            row["as_first" if seat == 0 else "as_second"][outcome] += 1
            row["turns"] += match["turns"]
            row["endings"][match["reason"]] += 1
            pairs.setdefault((side["id"], sides[1 - seat]["id"]), [0, 0, 0])[outcome] += 1

    played = len(rows)
    for known in catalogue:
        row_for(known["id"], known)

    for identifier, row in rows.items():
        games, totals, turns = row["games"], row.pop("totals"), row.pop("turns")
        points = row["wins"] + 0.5 * row["draws"]
        rated = elo_ratings.get(identifier)
        row["rating"] = round(rated["rating"], 1) if rated else None
        row["rated_games"] = int(rated["games"]) if rated else 0
        row["score"] = points / games if games else None
        row["interval"] = wilson(points, games)
        row["provisional"] = 0 < row["rated_games"] < elo.NEW_GAMES
        row["average_turns"] = turns / games if games else None
        row["endings"] = dict(row["endings"])
        row["seconds_per_move"] = totals["seconds"] / totals["moves"] if totals["moves"] else None
        row["nodes_per_second"] = totals["nodes"] / totals["node_seconds"] if totals["node_seconds"] else None
        row["average_depth"] = totals["depth_total"] / totals["depth_moves"] if totals["depth_moves"] else None
    standings = sorted(
        rows.values(),
        key=lambda row: (row["rating"] is None, -(row["rating"] or 0), row["engine"],
                         str(row["options"].get("evaluator", "")), row["id"]),
    )
    return {
        "engines": standings,
        "pairs": [
            {"engine": engine, "opponent": opponent, "wins": record[0], "draws": record[1], "losses": record[2]}
            for (engine, opponent), record in sorted(pairs.items())
        ],
        "totals": {
            "matches": len(chosen),
            "all_matches": len(matches),
            "engines": played,
            "draws": first_side[1],
            "first_side": first_side,
            "endings": dict(endings.most_common()),
        },
        "recent": [
            {
                **{key: match[key] for key in
                   ("id", "game_id", "played", "winner", "reason", "turns", "board", "source", "run")},
                "engines": [{"id": side["id"], "label": side["label"]} for side in match["engines"]],
            }
            for match in reversed(chosen[-RECENT_MATCHES:])
        ],
        "filters": {key: _options_for(matches, key) for key in ("board", "source", "run")},
    }
