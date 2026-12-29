"""A configurable, turn-based board and ray simulation engine."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4


RayOutput = int | tuple[int, ...] | None


class GameError(ValueError):
    """Raised when a setup or action is invalid."""


@dataclass(frozen=True)
class PieceType:
    name: str
    moves: tuple[tuple[int, int], ...]
    can_rotate: bool
    can_fire: bool
    can_swap: bool
    ray_map: tuple[RayOutput, ...] | None
    destroy_on_hit: bool | tuple[bool, bool, bool, bool]


def _symmetry(kind: PieceType) -> int:
    """How many quarter turns bring a piece back to the same behaviour: 1, 2 or 4."""
    if kind.can_fire:
        return 4  # where it shoots depends on which way it faces
    faces = kind.destroy_on_hit if isinstance(kind.destroy_on_hit, tuple) else (kind.destroy_on_hit,) * 4
    rays = kind.ray_map or (None,) * 4

    def turned(quarters: int) -> list[tuple[bool, frozenset[int]]]:
        behaviour = []
        for side in range(4):
            local = (side - quarters) % 4
            outputs = rays[local]
            if faces[local] or outputs is None:
                outputs = ()  # a destroyed piece passes nothing on
            elif not isinstance(outputs, tuple):
                outputs = (outputs,)
            behaviour.append((faces[local], frozenset((output + quarters) % 4 for output in outputs)))
        return behaviour

    return next((quarters for quarters in (1, 2) if turned(quarters) == turned(0)), 4)


@dataclass
class Piece:
    id: str
    kind: str
    owner: str
    x: int
    y: int
    orientation: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "owner": self.owner,
            "x": self.x,
            "y": self.y,
            "orientation": self.orientation,
        }


def _ray_values(value: Any, label: str) -> tuple[RayOutput, ...]:
    if not isinstance(value, list) or len(value) != 4:
        raise GameError(f"{label} must contain four direction entries.")
    parsed: list[RayOutput] = []
    for item in value:
        if item is None or (type(item) is int and item in range(4)):
            parsed.append(item)
        elif (
            isinstance(item, list)
            and item
            and all(type(direction) is int and direction in range(4) for direction in item)
            and len(set(item)) == len(item)
        ):
            parsed.append(tuple(item))
        else:
            raise GameError(f"{label} entries must be directions 0-3, lists of directions, or null.")
    return tuple(parsed)


def _space_ray_values(value: Any, label: str) -> tuple[int | None, ...]:
    if not isinstance(value, list) or len(value) != 4 or any(
        item is not None and (type(item) is not int or item not in range(4))
        for item in value
    ):
        raise GameError(f"{label} entries must be directions 0-3 or null; spaces cannot split rays.")
    return tuple(value)


def _hit_values(value: Any, label: str) -> bool | tuple[bool, bool, bool, bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, list) and len(value) == 4 and all(isinstance(item, bool) for item in value):
        return tuple(value)
    raise GameError(f"{label} must be a boolean or four booleans, one for each incoming direction.")


DIRECTIONS = ((0, -1), (1, 0), (0, 1), (-1, 0))

REPETITION_LIMIT = 3  # a position that occurs this many times draws the game
# A firing piece's default destroy_on_hit: a beam hitting its front, the face it fires from, is
# absorbed. The entries are indexed by the beam's travel direction, and one hitting the front of
# a north-facing laser travels south.
FIRING_PIECE_DESTROY_ON_HIT = [True, True, False, True]
DEFAULT_QUIET_LIMIT = 30  # so do this many actions in a row (by all players) that destroy nothing

DEFAULT_MOVES = (
    (-1, -1), (0, -1), (1, -1),
    (-1, 0),             (1, 0),
    (-1, 1),  (0, 1),   (1, 1),
)


class Game:
    """Mutable game state loaded from a JSON-compatible setup document.

    Direction values are clockwise: 0=north, 1=east, 2=south, 3=west.

    A game without a winner is drawn when the same position, with the same
    player to move, occurs for the third time, after
    ``draw_after_quiet_moves`` actions in a row (setup key, default 30, counting
    every player's actions) that destroy no piece, or as soon as an action
    destroys the last firing piece on the board ("insufficient-material").
    """

    def __init__(self, setup: dict[str, Any]):
        if not isinstance(setup, dict):
            raise GameError("Setup must be a JSON object.")
        self.id = str(uuid4())
        self.width = self._positive_int(setup.get("width"), "width")
        self.height = self._positive_int(setup.get("height"), "height")
        players = setup.get("players")
        if not isinstance(players, list) or len(players) < 2 or any(
            not isinstance(player, str) or not player for player in players
        ):
            raise GameError("players must be a list of at least two non-empty names.")
        if len(set(players)) != len(players):
            raise GameError("Player names must be unique.")
        self.players = list(players)
        self.current_player = setup.get("first_player", self.players[0])
        if self.current_player not in self.players:
            raise GameError("first_player must name a configured player.")

        definitions = setup.get("piece_types")
        if not isinstance(definitions, dict):
            raise GameError("piece_types must be an object.")
        self.piece_types: dict[str, PieceType] = {}
        for name, definition in definitions.items():
            if not isinstance(name, str) or not name or not isinstance(definition, dict):
                raise GameError("Each piece type must have a name and object definition.")
            moves = definition.get("moves", [list(move) for move in DEFAULT_MOVES])
            if not isinstance(moves, list) or any(
                not isinstance(move, list)
                or len(move) != 2
                or any(type(part) is not int for part in move)
                or move == [0, 0]
                for move in moves
            ):
                raise GameError(f"piece_types.{name}.moves must be a list of non-zero [dx, dy] pairs.")
            for flag in ("rotate", "fire", "swap"):
                if flag in definition and type(definition[flag]) is not bool:
                    raise GameError(f"piece_types.{name}.{flag} must be a boolean.")
            ray_map = definition.get("ray_map")
            can_fire = definition.get("fire", False) is True
            self.piece_types[name] = PieceType(
                name=name,
                moves=tuple((move[0], move[1]) for move in moves),
                can_rotate=definition.get("rotate", False) is True,
                can_fire=can_fire,
                can_swap=definition.get("swap", False) is True,
                ray_map=_ray_values(ray_map, f"piece_types.{name}.ray_map") if ray_map is not None else None,
                destroy_on_hit=_hit_values(
                    definition.get("destroy_on_hit", FIRING_PIECE_DESTROY_ON_HIT if can_fire else True),
                    f"piece_types.{name}.destroy_on_hit",
                ),
            )

        self.spaces: dict[tuple[int, int], dict[str, Any]] = {}
        configured_spaces = setup.get("spaces", [])
        if not isinstance(configured_spaces, list):
            raise GameError("spaces must be a list.")
        for space in configured_spaces:
            if not isinstance(space, dict):
                raise GameError("Each space must be an object.")
            x, y = self._coordinate(space.get("x"), space.get("y"))
            if (x, y) in self.spaces:
                raise GameError(f"Duplicate space at ({x}, {y}).")
            for flag in ("blocks_movement", "destroy_on_hit"):
                if flag in space and type(space[flag]) is not bool:
                    raise GameError(f"Space at ({x}, {y}) {flag} must be a boolean.")
            ray_map = space.get("ray_map")
            allowed_owners = space.get("allowed_owners")
            if allowed_owners is not None and (
                not isinstance(allowed_owners, list)
                or not allowed_owners
                or any(not isinstance(owner, str) or owner not in self.players for owner in allowed_owners)
                or len(set(allowed_owners)) != len(allowed_owners)
            ):
                raise GameError(f"Space at ({x}, {y}) allowed_owners must list unique configured players.")
            self.spaces[x, y] = {
                "blocks_movement": space.get("blocks_movement", False) is True,
                "ray_map": _space_ray_values(ray_map, f"space at ({x}, {y}).ray_map") if ray_map is not None else None,
                "destroy_on_hit": space.get("destroy_on_hit", False) is True,
                "allowed_owners": tuple(allowed_owners) if allowed_owners is not None else None,
            }

        self.royal_piece_types = setup.get("royal_piece_types", [])
        if not isinstance(self.royal_piece_types, list) or any(
            not isinstance(kind, str) or kind not in self.piece_types for kind in self.royal_piece_types
        ):
            raise GameError("royal_piece_types must list configured piece types.")

        self.draw_after_quiet_moves = self._positive_int(
            setup.get("draw_after_quiet_moves", DEFAULT_QUIET_LIMIT), "draw_after_quiet_moves"
        )

        pieces = setup.get("pieces", [])
        if not isinstance(pieces, list):
            raise GameError("pieces must be a list.")
        self.pieces: dict[str, Piece] = {}
        occupied: set[tuple[int, int]] = set()
        for item in pieces:
            if not isinstance(item, dict):
                raise GameError("Each piece must be an object.")
            kind, owner = item.get("kind"), item.get("owner")
            if not isinstance(kind, str) or kind not in self.piece_types:
                raise GameError(f"Unknown piece type: {kind!r}.")
            if not isinstance(owner, str) or owner not in self.players:
                raise GameError(f"Unknown piece owner: {owner!r}.")
            x, y = self._coordinate(item.get("x"), item.get("y"))
            if (x, y) in occupied or self.spaces.get((x, y), {}).get("blocks_movement"):
                raise GameError(f"Piece position ({x}, {y}) is occupied or blocked.")
            occupied.add((x, y))
            piece_id = item.get("id", str(uuid4()))
            if not isinstance(piece_id, str) or not piece_id or piece_id in self.pieces:
                raise GameError("Piece ids must be unique non-empty strings.")
            orientation = item.get("orientation", 0)
            if type(orientation) is not int or orientation not in range(4):
                raise GameError("Piece orientation must be an integer from 0 to 3.")
            piece = Piece(piece_id, kind, owner, x, y, orientation)
            if not self._can_enter(piece, x, y):
                raise GameError(f"Player {owner!r} cannot occupy space ({x}, {y}).")
            self.pieces[piece_id] = piece

        self._board: dict[tuple[int, int], Piece] = {(piece.x, piece.y): piece for piece in self.pieces.values()}
        self._undo: list[tuple] = []
        self.turn = 0
        self.winner: str | None = None
        self.game_over = False
        #: Why the game ended: None while it is running, otherwise "royal-captured",
        #: "mutual-destruction", "repetition", "move-limit" or "engine-error".
        self.end_reason: str | None = None
        self.quiet_moves = 0  # actions since a piece was last destroyed
        self.last_action: dict[str, Any] | None = None
        self._check_victory()
        # A hash of the pieces, updated as they change rather than rebuilt for every action.
        self._symmetry = {name: _symmetry(kind) for name, kind in self.piece_types.items()}
        self._hash = 0
        for piece in self.pieces.values():
            self._hash ^= self._piece_hash(piece, piece.x, piece.y, piece.orientation)
        #: How often each position has occurred since the last capture, for the repetition rule.
        self._occurrences: dict[tuple[str, int], int] = {self.state_key(): 1}
        self.repetitions = 1  # how many times the current one has, including now

    @staticmethod
    def _positive_int(value: Any, name: str) -> int:
        if type(value) is not int or value < 1:
            raise GameError(f"{name} must be a positive integer.")
        return value

    def _coordinate(self, x: Any, y: Any) -> tuple[int, int]:
        if type(x) is not int or type(y) is not int or not (0 <= x < self.width and 0 <= y < self.height):
            raise GameError(f"Coordinates must be integers within the {self.width}x{self.height} board.")
        return x, y

    def _at(self, x: int, y: int) -> Piece | None:
        return self._board.get((x, y))

    def _can_enter(self, piece: Piece, x: int, y: int) -> bool:
        space = self.spaces.get((x, y))
        return (
            space is None
            or (
                not space["blocks_movement"]
                and (space["allowed_owners"] is None or piece.owner in space["allowed_owners"])
            )
        )

    def legal_actions(self, player: str | None = None) -> list[dict[str, Any]]:
        """Return actions for the current player (or validate a requested player's turn)."""
        if player is not None and player != self.current_player:
            raise GameError(f"It is {self.current_player}'s turn.")
        if self.game_over:
            return []
        return self.actions_for(self.current_player)

    def actions_for(self, player: str) -> list[dict[str, Any]]:
        """Return the actions ``player`` could take if it were their turn.

        Unlike :meth:`legal_actions` this ignores whose turn it is and whether
        the game is over, which makes it useful for evaluation (e.g. mobility).
        """
        actions: list[dict[str, Any]] = []
        width, height, board = self.width, self.height, self._board
        for piece in self.pieces.values():
            if piece.owner != player:
                continue
            kind = self.piece_types[piece.kind]
            for dx, dy in kind.moves:
                x, y = piece.x + dx, piece.y + dy
                if 0 <= x < width and 0 <= y < height and (x, y) not in board and self._can_enter(piece, x, y):
                    actions.append({"type": "move", "piece_id": piece.id, "x": x, "y": y})
            if kind.can_rotate:
                for direction, offset in (("cw", 1), ("ccw", -1)):
                    orientation = (piece.orientation + offset) % 4
                    if not kind.can_fire or self._ray_starts_on_board(piece, orientation):
                        actions.append({"type": "rotate", "piece_id": piece.id, "direction": direction})
            if kind.can_swap:
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        target = board.get((piece.x + dx, piece.y + dy))
                        if (
                            target is None
                            or target is piece
                            or self.piece_types[target.kind].can_swap
                            or not self._can_enter(piece, target.x, target.y)
                            or not self._can_enter(target, piece.x, piece.y)
                        ):
                            continue
                        actions.append({"type": "swap", "piece_id": piece.id, "target_id": target.id})
        return actions

    def _ray_starts_on_board(self, piece: Piece, direction: int) -> bool:
        dx, dy = DIRECTIONS[direction]
        return 0 <= piece.x + dx < self.width and 0 <= piece.y + dy < self.height

    def apply_action(self, action: dict[str, Any]) -> dict[str, Any]:
        """Validate and apply one action, returning its resolution and the new state.

        This is the permanent, public way to play. It clears any undo history
        left by :meth:`make_move`.
        """
        resolution = self._execute(action, detailed=True)
        self._undo.clear()
        return {"resolution": resolution, "state": self.as_dict()}

    def make_move(self, action: dict[str, Any]) -> None:
        """Validate and apply an action so that :meth:`unmake_move` can revert it.

        This is the fast path for search: it skips building the state document
        and full beam paths. ``last_action`` is set to a lightweight resolution.
        """
        self._execute(action, detailed=False)

    def unmake_move(self) -> None:
        """Revert the most recent :meth:`make_move`."""
        if not self._undo:
            raise GameError("There is no move to undo.")
        moved, destroyed, order, position_hash, occurrences, prior = self._undo.pop()
        if not destroyed:  # otherwise the earlier counts were set aside whole
            key = self.state_key()
            if occurrences[key] == 1:
                del occurrences[key]
            else:
                occurrences[key] -= 1
        self._hash, self._occurrences = position_hash, occurrences
        board = self._board
        for piece in destroyed:
            board[piece.x, piece.y] = piece
        for piece, _, _, _ in moved:
            if board.get((piece.x, piece.y)) is piece:
                del board[piece.x, piece.y]
        for piece, x, y, orientation in moved:
            piece.x, piece.y, piece.orientation = x, y, orientation
            board[x, y] = piece
        if destroyed:
            lookup = {**self.pieces, **{piece.id: piece for piece in destroyed}}
            self.pieces = {piece_id: lookup[piece_id] for piece_id in order}
        (self.current_player, self.turn, self.winner, self.game_over, self.end_reason,
         self.quiet_moves, self.repetitions, self.last_action) = prior

    def _execute(self, action: dict[str, Any], detailed: bool) -> dict[str, Any]:
        if not isinstance(action, dict):
            raise GameError("Action must be a JSON object.")
        if self.game_over:
            raise GameError("The game is over.")
        action_type = action.get("type")
        resolution: dict[str, Any] = {"type": action_type}
        if action_type not in ("move", "rotate", "swap"):
            raise GameError("Action type must be move, rotate, or swap.")
        piece_id = action.get("piece_id")
        piece = self.pieces.get(piece_id) if isinstance(piece_id, str) else None
        if piece is None or piece.owner != self.current_player:
            raise GameError("piece_id must identify one of your pieces.")
        kind = self.piece_types[piece.kind]
        board = self._board
        # Validate fully before mutating anything.
        if action_type == "move":
            x, y = self._coordinate(action.get("x"), action.get("y"))
            if (x - piece.x, y - piece.y) not in kind.moves:
                raise GameError("That destination is not a configured move for this piece.")
            if (x, y) in board or not self._can_enter(piece, x, y):
                raise GameError("Destination is occupied or blocked.")
            moved = [(piece, piece.x, piece.y, piece.orientation)]
            del board[piece.x, piece.y]
            piece.x, piece.y = x, y
            board[x, y] = piece
            resolution.update(piece_id=piece.id, x=x, y=y)
        elif action_type == "rotate":
            direction = action.get("direction")
            if not kind.can_rotate or direction not in ("cw", "ccw"):
                raise GameError("This piece cannot rotate in that direction.")
            orientation = (piece.orientation + (1 if direction == "cw" else -1)) % 4
            if kind.can_fire and not self._ray_starts_on_board(piece, orientation):
                raise GameError("A laser cannot be rotated to face outside the board.")
            moved = [(piece, piece.x, piece.y, piece.orientation)]
            piece.orientation = orientation
            resolution.update(piece_id=piece.id, orientation=piece.orientation)
        else:
            target_id = action.get("target_id")
            target = self.pieces.get(target_id) if isinstance(target_id, str) else None
            if (
                not kind.can_swap
                or target is None
                or self.piece_types[target.kind].can_swap
                or max(abs(target.x - piece.x), abs(target.y - piece.y)) != 1
            ):
                raise GameError("A switch can swap only with an adjacent non-switch piece.")
            if not self._can_enter(piece, target.x, target.y) or not self._can_enter(target, piece.x, piece.y):
                raise GameError("One of the pieces cannot enter the other's space.")
            moved = [(piece, piece.x, piece.y, piece.orientation), (target, target.x, target.y, target.orientation)]
            piece.x, target.x = target.x, piece.x
            piece.y, target.y = target.y, piece.y
            board[piece.x, piece.y] = piece
            board[target.x, target.y] = target
            resolution.update(piece_id=piece.id, target_id=target.id)

        if detailed:
            # What the moved pieces looked like beforehand, so clients can show the change.
            resolution["before"] = [
                {**item.as_dict(), "x": old_x, "y": old_y, "orientation": old_orientation}
                for item, old_x, old_y, old_orientation in moved
            ]
        prior = (self.current_player, self.turn, self.winner, self.game_over, self.end_reason,
                 self.quiet_moves, self.repetitions, self.last_action)
        order = tuple(self.pieces)
        position_hash, occurrences = self._hash, self._occurrences
        for item, old_x, old_y, old_orientation in moved:
            self._hash ^= self._piece_hash(item, old_x, old_y, old_orientation)
            self._hash ^= self._piece_hash(item, item.x, item.y, item.orientation)
        resolution["player"] = self.current_player
        lasers = [
            candidate
            for candidate in self.pieces.values()
            if candidate.owner == self.current_player and self.piece_types[candidate.kind].can_fire
        ]
        results: list[dict[str, Any]] = []
        destroyed: list[Piece] = []
        for laser in lasers:
            if laser.id not in self.pieces:
                continue
            result, removed = self._fire(laser, detailed)
            results.append(result)
            destroyed.extend(removed)
        resolution["lasers"] = results
        if destroyed:
            for item in destroyed:
                self._hash ^= self._piece_hash(item, item.x, item.y, item.orientation)
            self._occurrences = {}  # a lost piece never returns, so no earlier position can either
        self.turn += 1
        self.quiet_moves = 0 if destroyed else self.quiet_moves + 1
        self._check_victory()
        if not self.game_over:
            index = self.players.index(self.current_player)
            self.current_player = self.players[(index + 1) % len(self.players)]
        key = self.state_key()
        self.repetitions = self._occurrences[key] = self._occurrences.get(key, 0) + 1
        self._undo.append((moved, destroyed, order, position_hash, occurrences, prior))
        if not self.game_over:
            self._check_draw(lost_laser=any(self.piece_types[item.kind].can_fire for item in destroyed))
        self.last_action = resolution
        return resolution

    def forfeit(self, player: str) -> None:
        """End the game as lost by ``player``, whose engine failed to give a move.

        With more than two players nobody wins.
        """
        if self.game_over:
            raise GameError("The game is over.")
        if player not in self.players:
            raise GameError(f"Unknown player: {player!r}.")
        others = [other for other in self.players if other != player]
        self.winner = others[0] if len(others) == 1 else None
        self.game_over = True
        self.end_reason = "engine-error"
        self._undo.clear()

    def trace_laser(self, piece_id: str) -> dict[str, Any]:
        """Trace a laser piece's beam on the current board without changing anything.

        Returns ``{"cells": set of (x, y) the beam crosses, "destroyed": [piece
        ids that would be destroyed]}``. Useful for evaluation functions.
        """
        piece = self.pieces.get(piece_id)
        if piece is None:
            raise GameError(f"Unknown piece: {piece_id!r}.")
        paths, destroyed, _ = self._trace(piece)
        return {"cells": {cell for path, _, _ in paths for cell in path}, "destroyed": destroyed}

    def _trace(self, source: Piece) -> tuple[list[tuple[list[tuple[int, int]], str, int]], list[str], bool]:
        """Trace every beam from ``source`` without mutating the board.

        Returns ``(paths, destroyed_ids, split_occurred)`` where each path is a
        list of cells, its stop reason and the direction it was last travelling in.

        Each ray state (cell and direction) is followed only once per trace: the
        board does not change meanwhile, so a branch reaching a state that was
        already traced could only repeat it. Without this, the number of branches
        grows exponentially with the number of splitters.
        """
        width, height, board, spaces, types = self.width, self.height, self._board, self.spaces, self.piece_types
        destroyed: list[str] = []
        seen: set[tuple[int, int, int]] = set()
        pending: list[tuple[int, int, int, list[tuple[int, int]]]] = [(source.x, source.y, source.orientation, [])]
        paths: list[tuple[list[tuple[int, int]], str, int]] = []
        split_occurred = False

        while pending:
            x, y, direction, path = pending.pop()
            stop_reason: str | None = None
            while stop_reason is None:
                dx, dy = DIRECTIONS[direction]
                x, y = x + dx, y + dy
                if not (0 <= x < width and 0 <= y < height):
                    stop_reason = "edge"
                    break
                path.append((x, y))
                ray_state = (x, y, direction)
                if ray_state in seen:
                    stop_reason = "loop"
                    break
                seen.add(ray_state)

                piece = board.get((x, y))
                if piece is not None:
                    target_type = types[piece.kind]
                    local_in = (direction - piece.orientation) % 4
                    destroy_on_hit = target_type.destroy_on_hit
                    destroy = destroy_on_hit[local_in] if isinstance(destroy_on_hit, tuple) else destroy_on_hit
                    if destroy:
                        if piece.id not in destroyed:
                            destroyed.append(piece.id)
                        stop_reason = "piece"
                        break
                    mapping = target_type.ray_map
                    local_outputs = None if mapping is None else mapping[local_in]
                    if local_outputs is None:
                        stop_reason = "piece"
                    elif isinstance(local_outputs, tuple):
                        split_occurred = True
                        for output in local_outputs:
                            pending.append((x, y, (output + piece.orientation) % 4, path.copy()))
                        break
                    else:
                        direction = (local_outputs + piece.orientation) % 4
                    continue

                space = spaces.get((x, y))
                if space is not None:
                    if space["ray_map"] is not None:
                        output = space["ray_map"][direction]
                        if output is None:
                            stop_reason = "space"
                        else:
                            direction = output
                        continue
                    if space["blocks_movement"]:
                        stop_reason = "space"

            if stop_reason is not None:
                paths.append((path, stop_reason, direction))
        return paths, destroyed, split_occurred

    def _fire(self, source: Piece, detailed: bool) -> tuple[dict[str, Any], list[Piece]]:
        paths, destroyed, split_occurred = self._trace(source)
        removed = [self.pieces.pop(piece_id) for piece_id in destroyed]
        for piece in removed:
            del self._board[piece.x, piece.y]
        result: dict[str, Any] = {"piece_id": source.id, "destroyed": destroyed}
        if detailed:
            traversed: dict[tuple[int, int], dict[str, int]] = {}
            for path, _, _ in paths:
                for x, y in path:
                    traversed.setdefault((x, y), {"x": x, "y": y})
            result.update(
                origin=source.as_dict(),
                removed=[piece.as_dict() for piece in removed],
                path=list(traversed.values()),
                paths=[
                    {"path": [{"x": x, "y": y} for x, y in path], "stop_reason": reason, "direction": direction}
                    for path, reason, direction in paths
                ],
                stop_reason="split" if split_occurred else paths[0][1],
            )
        return result, removed

    def preview_lasers(self) -> list[dict[str, Any]]:
        """What each laser would do if it fired now, traced on the board as it stands.

        Each result has the laser's ``origin``, the pieces it would remove and its
        ``paths``. Unlike a resolution, a branch lists only the cells after the
        ``start`` where it leaves the branch before it, which keeps the preview
        small on boards full of splitters. Nothing is changed.
        """
        results: list[dict[str, Any]] = []
        for laser in self.pieces.values():
            if not self.piece_types[laser.kind].can_fire:
                continue
            paths, destroyed, _ = self._trace(laser)
            branches: list[dict[str, Any]] = []
            previous: list[tuple[int, int]] = []
            for path, reason, direction in paths:
                # Branches finish depth first, so each shares its beginning with the one before.
                # The last cell is always kept, as that is where the branch stops.
                shared, limit = 0, min(len(previous), len(path) - 1)
                while shared < limit and previous[shared] == path[shared]:
                    shared += 1
                x, y = path[shared - 1] if shared else (laser.x, laser.y)
                branches.append(
                    {
                        "start": {"x": x, "y": y},
                        "path": [{"x": cell_x, "y": cell_y} for cell_x, cell_y in path[shared:]],
                        "stop_reason": reason,
                        "direction": direction,
                    }
                )
                previous = path
            removed = [self.pieces[piece_id].as_dict() for piece_id in destroyed]
            results.append({"origin": laser.as_dict(), "removed": removed, "paths": branches})
        return results

    def position_key(self) -> tuple:
        """A hashable key identifying the pieces (by id) and the side to move.

        Equal keys mean identical legal actions. :meth:`state_key` is much
        faster where pieces need not be told apart, as in a transposition table.
        """
        return (
            self.current_player,
            tuple(sorted((piece.id, piece.x, piece.y, piece.orientation) for piece in self.pieces.values())),
        )

    def state_key(self) -> tuple[str, int]:
        """The position as the repetition rule sees it, as a cheap hashable key.

        Pieces of the same type and owner are interchangeable, and so are
        orientations in which a piece behaves the same, such as a double mirror
        turned 180 degrees. Unlike :meth:`position_key` it is not built from
        scratch, and two different positions could (with negligible
        probability) share one.
        """
        return self.current_player, self._hash

    def _piece_hash(self, piece: Piece, x: int, y: int, orientation: int) -> int:
        return hash((x, y, piece.kind, piece.owner, orientation % self._symmetry[piece.kind]))

    def _check_draw(self, lost_laser: bool) -> None:
        """End a game without a winner by the draw rules. ``lost_laser``: this action destroyed a firing piece."""
        if lost_laser and not any(self.piece_types[piece.kind].can_fire for piece in self.pieces.values()):
            # Nothing can fire any more, so no piece can ever be destroyed again.
            self.end_reason = "insufficient-material"
        elif self.repetitions >= REPETITION_LIMIT:
            self.end_reason = "repetition"
        elif self.quiet_moves >= self.draw_after_quiet_moves:
            self.end_reason = "move-limit"
        else:
            return
        self.game_over = True

    def _check_victory(self) -> None:
        if not self.royal_piece_types:
            return
        surviving = {
            piece.owner
            for piece in self.pieces.values()
            if piece.kind in self.royal_piece_types
        }
        eliminated = [player for player in self.players if player not in surviving]
        if len(eliminated) == len(self.players):
            self.game_over = True
            self.end_reason = "mutual-destruction"
        elif len(eliminated) == len(self.players) - 1:
            self.winner = next(player for player in self.players if player in surviving)
            self.game_over = True
            self.end_reason = "royal-captured"

    def copy(self) -> "Game":
        """Return an independent deep copy, e.g. for engines to search on."""
        return deepcopy(self)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "width": self.width,
            "height": self.height,
            "players": self.players,
            "piece_types": {
                name: {
                    "moves": [list(move) for move in kind.moves],
                    "rotate": kind.can_rotate,
                    "fire": kind.can_fire,
                    "swap": kind.can_swap,
                    "ray_map": (
                        [
                            list(output) if isinstance(output, tuple) else output
                            for output in kind.ray_map
                        ]
                        if kind.ray_map is not None
                        else None
                    ),
                    "destroy_on_hit": (
                        list(kind.destroy_on_hit)
                        if isinstance(kind.destroy_on_hit, tuple)
                        else kind.destroy_on_hit
                    ),
                }
                for name, kind in self.piece_types.items()
            },
            "royal_piece_types": list(self.royal_piece_types),
            "current_player": self.current_player,
            "turn": self.turn,
            "pieces": [piece.as_dict() for piece in self.pieces.values()],
            "spaces": [
                {"x": x, "y": y, **deepcopy(space)}
                for (x, y), space in sorted(self.spaces.items(), key=lambda entry: (entry[0][1], entry[0][0]))
            ],
            "game_over": self.game_over,
            "winner": self.winner,
            "end_reason": self.end_reason,
            "draw_after_quiet_moves": self.draw_after_quiet_moves,
            "quiet_moves": self.quiet_moves,
            "last_action": deepcopy(self.last_action),
        }


def default_setup() -> dict[str, Any]:
    """Return the sample board; callers may supply any valid setup instead.

    The board is defined in :mod:`laserchess.setups` (``DEFAULT_SETUP``),
    together with other named boards.
    """
    from .setups import get_setup  # local import: setups is a data module

    return get_setup()
