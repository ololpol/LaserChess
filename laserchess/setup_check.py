"""Checks that tell the board editor whether a setup makes a playable game."""

from __future__ import annotations

from typing import Any

from .engine import DIRECTIONS, Game, GameError

MAX_SIDE = 30  # larger boards are impractical to edit and slow to preview


def check_setup(setup: Any) -> dict[str, Any]:
    """Report on a setup without creating a game.

    Returns ``valid`` (it can be loaded and drawn), ``problems`` (reasons it
    should not be started), ``warnings`` (it can be started, but is probably
    unintended) and ``beams`` (what each laser would do if it fired now, from
    :meth:`Game.preview_lasers`).
    """
    if isinstance(setup, dict):
        for side in ("width", "height"):
            value = setup.get(side)
            if type(value) is int and value > MAX_SIDE:
                return _report(False, [f"The editor supports boards up to {MAX_SIDE}x{MAX_SIDE}."])
    try:
        game = Game(setup)
    except GameError as error:
        return _report(False, [str(error)])

    problems: list[str] = []
    warnings: list[str] = []

    royal = " or ".join(kind.replace("_", " ") for kind in game.royal_piece_types)
    if not royal:
        warnings.append("No piece type is royal, so nobody can win.")
    else:
        kept = {piece.owner for piece in game.pieces.values() if piece.kind in game.royal_piece_types}
        for player in game.players:
            if player in kept:
                continue
            if game.game_over:
                problems.append(f"{player} has no {royal}, so the game would be over before it starts.")
            else:
                warnings.append(f"{player} has no {royal}, so does not count towards winning.")

    for player in game.players:
        owned = [piece for piece in game.pieces.values() if piece.owner == player]
        if not owned:
            problems.append(f"{player} has no pieces.")
            continue
        if not game.actions_for(player):
            message = f"{player} has no piece that can move or turn."
            (problems if player == game.current_player else warnings).append(message)
        lasers = [piece for piece in owned if game.piece_types[piece.kind].can_fire]
        if not lasers:
            warnings.append(f"{player} has no laser.")
        for laser in lasers:
            dx, dy = DIRECTIONS[laser.orientation]
            if not (0 <= laser.x + dx < game.width and 0 <= laser.y + dy < game.height):
                warnings.append(f"{player}'s laser at ({laser.x}, {laser.y}) points off the board.")

    beams = game.preview_lasers()
    for beam in beams:
        shooter = beam["origin"]
        for hit in beam["removed"]:
            warnings.append(
                f"{shooter['owner']}'s laser already hits the {hit['owner']} {hit['kind'].replace('_', ' ')} "
                f"at ({hit['x']}, {hit['y']})."
            )
    return _report(True, problems, warnings, beams)


def _report(
    valid: bool,
    problems: list[str],
    warnings: list[str] | None = None,
    beams: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {"valid": valid, "problems": problems, "warnings": warnings or [], "beams": beams or []}
