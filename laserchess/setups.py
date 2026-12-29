"""Named board setups.

``SETUPS`` maps a name to ``{"description": ..., "setup": ...}``. Use
:func:`get_setup` to get a fresh copy of a setup by name, e.g. for
``Game(get_setup("candidate-142"))``, ``POST /games`` or the tournament's
``--setup NAME`` option.

The symmetric boards come from the sample-board experiment: random
layouts where each player has every piece type and blue's pieces are red's
rotated 180 degrees, screened for forced wins within 3 plies and ranked by
alpha-beta self-play (``standard`` and ``material`` evaluators, two random
opening plies). Their stats count wins for the player who moved first and
second. With 48-120 games per board they are rough guides only. The boards were
selected under an earlier, incorrect mirror rule; the stats below were
re-measured with the same protocol after it was fixed (2026-12-15).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Sequence

DEFAULT_SETUP = "balanced-10x8"

PIECE_TYPES: dict[str, Any] = {
    "king": {"destroy_on_hit": True},
    "mirror": {"rotate": True, "ray_map": [3, 2, None, None], "destroy_on_hit": [False, False, True, True]},
    "laser": {"moves": [], "fire": True, "rotate": True},
    "defender": {"rotate": True, "ray_map": [None, None, None, None], "destroy_on_hit": [False, True, True, True]},
    "double_mirror": {"rotate": True, "ray_map": [1, 0, 3, 2], "destroy_on_hit": False},
    "switch": {"rotate": True, "ray_map": [1, 0, 3, 2], "destroy_on_hit": False, "swap": True},
    "splitter": {"rotate": True, "ray_map": [[1, 0], [0, 1], [3, 2], [2, 3]], "destroy_on_hit": False},
}


def _symmetric(
    width: int,
    height: int,
    red: list[tuple[str, int, int, int]],
    description: str,
    red_only: Sequence[tuple[int, int]] = (),
) -> dict[str, Any]:
    """Build a red/blue setup where blue's pieces are red's rotated 180 degrees.

    ``red`` lists ``(kind, x, y, orientation)``. Ids are ``<owner>-<kind>``,
    numbered (``red-mirror-1``) when a player has several of a kind.

    ``red_only`` lists squares ``(x, y)`` that only red's pieces may enter
    (``allowed_owners``); the same squares rotated 180 degrees become blue-only.
    Beams pass through them as through any empty square.
    """
    pieces = []
    for owner in ("red", "blue"):
        seen: dict[str, int] = {}
        for kind, x, y, orientation in red:
            if owner == "blue":
                x, y, orientation = width - 1 - x, height - 1 - y, (orientation + 2) % 4
            seen[kind] = seen.get(kind, 0) + 1
            several = sum(other == kind for other, *_ in red) > 1
            piece_id = f"{owner}-{kind.replace('_', '-')}" + (f"-{seen[kind]}" if several else "")
            pieces.append(
                {"id": piece_id, "kind": kind, "owner": owner, "x": x, "y": y, "orientation": orientation}
            )
    spaces = [{"x": x, "y": y, "allowed_owners": ["red"]} for x, y in red_only] + [
        {"x": width - 1 - x, "y": height - 1 - y, "allowed_owners": ["blue"]} for x, y in red_only
    ]
    return {
        "description": description,
        "setup": {
            "width": width,
            "height": height,
            "players": ["red", "blue"],
            "piece_types": PIECE_TYPES,
            "royal_piece_types": ["king"],
            "pieces": pieces,
            **({"spaces": spaces} if spaces else {}),
        },
    }


# Red's pieces on boards that are reused with restricted squares.
BALANCED_10X8: list[tuple[str, int, int, int]] = [
    ("laser", 0, 7, 0),
    ("king", 7, 6, 0),
    ("defender", 6, 6, 2),
    ("defender", 6, 5, 2),
    ("mirror", 3, 7, 1),
    ("double_mirror", 1, 6, 3),
    ("switch", 5, 6, 3),
    ("splitter", 1, 7, 0),
    ("mirror", 8, 7, 0),
    ("mirror", 4, 6, 0),
]

CANDIDATE_142: list[tuple[str, int, int, int]] = [
    ("laser", 0, 7, 1),
    ("king", 4, 6, 0),
    ("defender", 4, 5, 2),
    ("defender", 3, 5, 2),
    ("mirror", 5, 6, 0),
    ("double_mirror", 1, 6, 1),
    ("switch", 9, 5, 0),
    ("splitter", 7, 5, 0),
    ("mirror", 1, 4, 3),
    ("mirror", 2, 4, 3),
]

COMPACT_8X8: list[tuple[str, int, int, int]] = [
    ("laser", 0, 7, 0),
    ("king", 3, 6, 0),
    ("defender", 3, 5, 2),
    ("defender", 4, 6, 2),
    ("mirror", 2, 7, 2),
    ("double_mirror", 1, 4, 1),
    ("switch", 3, 4, 2),
    ("splitter", 4, 4, 0),
    ("mirror", 3, 7, 0),
    ("mirror", 5, 7, 0),
]


SETUPS: dict[str, dict[str, Any]] = {
    "balanced-10x8": _symmetric(
        width=10,
        height=8,
        description=(
            "The default sample board; evenly balanced and fairly decisive. "
            "Experiment candidate #122: first player 41 wins, second player 43 wins, 36 draws in 120 self-play games."
        ),
        red=BALANCED_10X8,
    ),
    "candidate-129": _symmetric(
        width=10,
        height=8,
        description=(
            "Round-3 finalist. Very drawish. "
            "Experiment candidate #129: first player 16 wins, second player 11 wins, 93 draws in 120 self-play games."
        ),
        red=[
            ("laser", 0, 7, 1),
            ("king", 3, 6, 0),
            ("defender", 4, 6, 2),
            ("defender", 2, 5, 2),
            ("mirror", 3, 4, 1),
            ("double_mirror", 2, 6, 1),
            ("switch", 2, 7, 3),
            ("splitter", 2, 4, 2),
            ("mirror", 1, 6, 0),
            ("mirror", 6, 4, 1),
        ],
    ),
    "candidate-142": _symmetric(
        width=10,
        height=8,
        description=(
            "Round-3 finalist. Fairly even. "
            "Experiment candidate #142: first player 24 wins, second player 26 wins, 70 draws in 120 self-play games."
        ),
        red=CANDIDATE_142,
    ),
    "candidate-126": _symmetric(
        width=10,
        height=8,
        description=(
            "Round-2 board with an even split and decisive games. "
            "Experiment candidate #126: first player 15 wins, second player 16 wins, 17 draws in 48 self-play games."
        ),
        red=[
            ("laser", 0, 7, 0),
            ("king", 7, 6, 0),
            ("defender", 8, 6, 2),
            ("defender", 7, 5, 2),
            ("mirror", 7, 7, 1),
            ("double_mirror", 2, 5, 3),
            ("switch", 1, 6, 1),
            ("splitter", 5, 5, 3),
            ("mirror", 6, 4, 3),
            ("mirror", 6, 6, 3),
        ],
    ),
    "compact-8x8": _symmetric(
        width=8,
        height=8,
        description=(
            "The best 8x8 layout (round 2). Smaller and faster, but drawish. "
            "Experiment candidate #229: first player 8 wins, second player 7 wins, 33 draws in 48 self-play games."
        ),
        red=COMPACT_8X8,
    ),
    "guarded-kings-10x8": _symmetric(
        width=10,
        height=8,
        description=(
            "The default layout, but the five empty squares around each king can be entered only by that "
            "king's side, so enemies cannot park a mirror or swap a piece next to it. Lasers still pass through. "
            "More drawish than the default: first player 7 wins, second player 15 wins, 18 draws in 40 self-play "
            "games (depth 4, 0.25 s; the default scored 14 / 17 / 9 in the same test)."
        ),
        red=BALANCED_10X8,
        red_only=[(7, 5), (8, 5), (8, 6), (6, 7), (7, 7)],
    ),
    "home-ranks-8x8": _symmetric(
        width=8,
        height=8,
        description=(
            "The compact 8x8 layout where each side's back rank belongs to it: red's bottom row and "
            "blue's top row can only be entered by their owner's pieces. Very drawish: first player 2 wins, "
            "second player 2 wins, 36 draws in 40 self-play games (depth 4, 0.25 s; compact-8x8 scored 6 / 5 / 29)."
        ),
        red=COMPACT_8X8,
        red_only=[(x, 7) for x in range(8)],
    ),
    "one-way-lanes-10x8": _symmetric(
        width=10,
        height=8,
        description=(
            "Candidate-142 with one-way crossings: the left half of row 4 is red-only and the right half of "
            "row 3 blue-only, so red crosses the middle on the left and blue on the right. Long games, more decisive "
            "than candidate-142: first player 14 wins, second player 11 wins, 15 draws in 40 self-play games "
            "(depth 4, 0.25 s; candidate-142 scored 8 / 11 / 21)."
        ),
        red=CANDIDATE_142,
        red_only=[(x, 4) for x in range(5)],
    ),
    "original-8x8": {
        "description": (
            "The first sample board (8x8, not symmetric). It favours the first player, so it is unsuitable "
            "for comparing engines: first player 13 wins, second player 6 wins, 29 draws in 48 self-play games."
        ),
        "setup": {
            "width": 8,
            "height": 8,
            "players": ["red", "blue"],
            "piece_types": PIECE_TYPES,
            "royal_piece_types": ["king"],
            "pieces": [
            {"id": "red-king", "kind": "king", "owner": "red", "x": 0, "y": 1},
            {"id": "red-laser", "kind": "laser", "owner": "red", "x": 0, "y": 7, "orientation": 1},
            {"id": "red-mirror", "kind": "mirror", "owner": "red", "x": 2, "y": 6, "orientation": 0},
            {"id": "red-defender", "kind": "defender", "owner": "red", "x": 1, "y": 3},
            {"id": "red-double-mirror", "kind": "double_mirror", "owner": "red", "x": 3, "y": 6},
            {"id": "red-splitter", "kind": "splitter", "owner": "red", "x": 4, "y": 3},
            {"id": "blue-king", "kind": "king", "owner": "blue", "x": 7, "y": 6, "orientation": 2},
            {"id": "blue-laser", "kind": "laser", "owner": "blue", "x": 7, "y": 0, "orientation": 3},
            {"id": "blue-mirror", "kind": "mirror", "owner": "blue", "x": 5, "y": 1, "orientation": 2},
            {"id": "blue-switch", "kind": "switch", "owner": "blue", "x": 6, "y": 5},
            ],
        },
    },
}


def get_setup(name: str = DEFAULT_SETUP) -> dict[str, Any]:
    """Return a fresh, independently mutable copy of a named setup."""
    if name not in SETUPS:
        raise KeyError(f"Unknown setup {name!r}. Available: {', '.join(SETUPS)}.")
    return deepcopy(SETUPS[name]["setup"])


def list_setups() -> list[dict[str, Any]]:
    """Names, descriptions and sizes of the named setups."""
    return [
        {
            "name": name,
            "description": entry["description"],
            "width": entry["setup"]["width"],
            "height": entry["setup"]["height"],
        }
        for name, entry in SETUPS.items()
    ]
