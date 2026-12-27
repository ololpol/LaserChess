"""Round-robin tournaments between saved engines (see :mod:`laserchess.saved_engines`).

Examples::

    # Every saved engine plays every other.
    python3 -m laserchess.tournament --games 4 --jobs 4

    # Only these.
    python3 -m laserchess.tournament --engine greedy alphabeta quick

Create engines by running their files (``python3 laserchess/engines/greedy.py
--help``) or on the Engines page. Use ``--import`` to load modules that register
extra engines or evaluators.

Every pair of entrants plays each of ``--openings`` openings twice, once from
each side. The games are played in rounds in which every entrant plays once from
each side, so all entrants have played about as many games at any point. An opening is ``--random-openings`` random actions from the board's
starting position; ones that capture a king, or let the first engine capture one
at once, are thrown away. Every engine gets a new random seed in every game,
whatever seed it was saved with. All of this follows from ``--seed``, which is
chosen at random and printed unless given. Draws follow the game's rules: a
position occurring for the third time, or too many actions in a row without a
piece destroyed (``--quiet-limit``, default the board's own, 30).

The standings give Elo differences with 95% confidence intervals, treating the
two games of an opening as one observation. Choose ``--openings`` before the run
(adding games until the result looks clear makes the intervals too narrow):
detecting small differences takes hundreds of games.

An engine that raises an error, returns an illegal action or does not answer
within ``--move-timeout`` seconds loses that game by "engine-error", and the
tournament carries on.

Every tournament is kept in ``tournaments/<run name>/``: config.json (the
settings and each engine's exact identity), games.jsonl (one line per finished
game) and report.txt. Each finished game is also submitted to the leaderboard of
the running server, or queued for it if none is running. ``--no-submit`` turns
that off; ``python3 -m laserchess.upload tournament "<run name>"`` sends a kept
tournament later.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import math
import os
import random
import re
import signal
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

try:
    import fcntl
except ImportError:  # Windows: runs are not protected against being opened twice
    fcntl = None

from .engine import Game, GameError, default_setup
from .engines import ENGINES, Engine, create_engine
from .engines.base import EngineTimeout, move_timeout
from .leaderboard import elo_difference, paired_interval
from .match_client import MatchReporter
from .matches import add_move, build_match, empty_performance, participant
from .saved_boards import get_board
from .setups import SETUPS, get_setup


#: Every tournament's results: ``tournaments/<run name>/`` with config.json, games.jsonl and report.txt.
TOURNAMENTS_DIR = Path(os.environ.get("LASERCHESS_TOURNAMENTS_DIR") or Path(__file__).resolve().parent.parent / "tournaments")


@dataclass(frozen=True)
class Entrant:
    """How to build one participant: its name, engine type and options."""

    label: str
    engine: str
    options: dict[str, Any] | None = None


@dataclass
class GameResult:
    first: str
    second: str
    winner: str | None  # entrant label, or None for a draw
    reason: str
    turns: int
    opening: int  # which opening was played; its two games swap sides
    seconds: float
    winner_seat: int | None = None  # 0 if the first mover won, 1 if the second
    performance: list[dict[str, float]] = field(default_factory=list)  # in turn order
    error: str | None = None  # what went wrong when the reason is engine-error
    seed: int = 0  # the game's seed, from which the engines' seeds follow
    opening_moves: list[dict[str, Any]] = field(default_factory=list)


_LOADED_FILES: dict[str, Any] = {}


def load_python_file(path: str) -> Any:
    """Import a Python file by path once per process and return the module."""
    resolved = str(Path(path).resolve())
    if resolved not in _LOADED_FILES:
        name = f"laserchess_user_{len(_LOADED_FILES)}"
        spec = importlib.util.spec_from_file_location(name, resolved)
        if spec is None or spec.loader is None:
            raise SystemExit(f"Cannot import {path}.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _LOADED_FILES[resolved] = module
    return _LOADED_FILES[resolved]


def import_modules(imports: list[str]) -> None:
    for item in imports:
        if item.endswith(".py"):
            load_python_file(item)
        else:
            importlib.import_module(item)


def build_engine(entrant: Entrant, seed: int | None = None) -> Engine:
    """A fresh engine. ``seed``, if given, replaces its own, for engines that take one."""
    options = dict(entrant.options or {})
    if seed is not None and "seed" in getattr(ENGINES.get(entrant.engine), "options", {}):
        options["seed"] = seed
    return create_engine(entrant.engine, options)


def derive_seed(*parts: Any) -> int:
    """A seed that differs whenever any part does, and is the same in every process."""
    return int.from_bytes(hashlib.sha256(json.dumps(parts).encode()).digest()[:4], "big")


def _can_capture_at_once(game: Game) -> bool:
    """Whether the player to move can win with this very action."""
    mover = game.current_player
    for action in game.legal_actions():
        game.make_move(action)
        won = game.winner == mover
        game.unmake_move()
        if won:
            return True
    return False


def generate_openings(setup: dict[str, Any], count: int, plies: int, seed: int) -> list[list[dict[str, Any]]]:
    """Up to ``count`` different openings of ``plies`` random actions each.

    An opening is kept only if it ends with the game still open, so no king has
    been captured, and the player to move cannot capture one at once. With no
    plies every game starts from the board as it is.
    """
    if plies < 1:
        return [[] for _ in range(count)]
    rng = random.Random(seed)
    openings: list[list[dict[str, Any]]] = []
    seen: set[tuple] = set()
    for _ in range(max(1000, 100 * count)):
        if len(openings) == count:
            break
        game = Game(setup)
        moves: list[dict[str, Any]] = []
        while len(moves) < plies and not game.game_over:
            actions = game.legal_actions()
            if not actions:
                break
            moves.append(rng.choice(actions))
            game.apply_action(moves[-1])
        if len(moves) < plies or game.game_over or game.state_key() in seen or not game.legal_actions():
            continue
        if _can_capture_at_once(game):
            continue
        seen.add(game.state_key())
        openings.append(moves)
    return openings


@contextmanager
def response_limit(seconds: float) -> Iterator[None]:
    """Interrupt the block with EngineTimeout after ``seconds``.

    Needs Unix signals on the main thread; elsewhere there is no limit.
    """
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def expire(*_: Any) -> None:
        raise EngineTimeout(f"no answer within {seconds:g} s")

    previous = signal.signal(signal.SIGALRM, expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def saved_entrants(names: list[str]) -> list[Entrant]:
    """The named saved engines, or every usable one when no names are given."""
    # Imported here because the engine files' command line imports this module.
    from . import saved_engines

    if names:
        try:
            records = [saved_engines.get(name) for name in names]
        except GameError as error:
            raise SystemExit(str(error))
    else:
        records = []
        for record in saved_engines.list_saved():
            if "error" in record:
                print(f"Leaving out {record['name']}: {record['error']}", file=sys.stderr)
            else:
                records.append(record)
    return [Entrant(record["name"], record["engine"], record["options"]) for record in records]


def play_game(
    setup: dict[str, Any],
    first: Entrant,
    second: Entrant,
    opening: list[dict[str, Any]] | tuple = (),
    seed: int = 0,
    timeout: float | None = None,
    opening_index: int = 0,
) -> GameResult:
    """Play one game after ``opening``; ``first`` plays the setup's first player."""
    started = time.monotonic()
    game = Game(setup)
    order = sorted(game.players, key=lambda name: name != game.current_player)
    players = {order[0]: first, order[1]: second}
    performance = {name: empty_performance() for name in order}
    engines: dict[str, Engine] = {}
    failure = None

    def fail(player: str, error: BaseException) -> str:
        game.forfeit(player)
        return f"{players[player].label}: {type(error).__name__}: {error}"

    for player, entrant in players.items():
        try:
            own = (entrant.options or {}).get("seed")
            engines[player] = build_engine(entrant, derive_seed(seed, entrant.label, own))
        except Exception as error:
            failure = fail(player, error)
            break
    for action in opening:
        game.apply_action(action)
    reason = None
    while not game.game_over:
        actions = game.legal_actions()
        if not actions:
            reason = "no-actions"  # the player to move is stuck
            break
        player = game.current_player
        engine = engines[player]
        move_started = time.monotonic()
        try:
            with response_limit(timeout or move_timeout(engine.options)):
                action = engine.select(game)
        except (Exception, EngineTimeout) as error:
            failure = fail(player, error)
            break
        add_move(performance[player], time.monotonic() - move_started, engine.stats)
        game.apply_action(action)
    reason = reason or game.end_reason
    winner = players[game.winner].label if game.winner else None
    return GameResult(
        first.label, second.label, winner, reason, game.turn, opening_index, time.monotonic() - started,
        winner_seat=order.index(game.winner) if game.winner else None,
        performance=[performance[name] for name in order],
        error=failure,
        seed=seed,
        opening_moves=list(opening),
    )


# ------------------------------------------------------------ stored results


class Run:
    """A folder holding one run's fixed settings (config.json) and its games (games.jsonl).

    Tournaments and experiments both keep their results this way, so that they
    can be uploaded to the leaderboard later (``python3 -m laserchess.upload``).
    Each line of games.jsonl is a game's ``key`` within the run, its leaderboard
    ``match_id``, when it finished (``finished_at``, Unix time) and its result.
    Lines are in the order the games finished.

    ``match_id(key, result)`` gives a game's id; it must be the same every time,
    so that results sent twice are recorded once.
    """

    def __init__(self, folder: Path, config: dict[str, Any], match_id: Callable[[str, GameResult], str]):
        self.folder = folder
        self.config = config
        self.match_id = match_id
        self.games_file = folder / "games.jsonl"
        self.finished: dict[str, GameResult] = {}
        self.meta: dict[str, dict[str, Any]] = {}  # key -> {"match_id", "finished_at"}
        self._lock = None

    def open(self, fresh: bool = False) -> None:
        """Start or carry on the run, refusing one with other settings."""
        self.folder.mkdir(parents=True, exist_ok=True)
        # Held until this process ends. It names this process, so that the web page can stop the
        # run; "a+" so that a run that is refused does not erase the name of the one running.
        self._lock = (self.folder / ".lock").open("a+")
        if fcntl is not None:
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit(f"Another run is using {self.folder}.")
        self._lock.truncate(0)
        self._lock.write(str(os.getpid()))
        self._lock.flush()
        if fresh:  # forget what an earlier run left here
            for file in ("config.json", "games.jsonl", "report.txt"):
                (self.folder / file).unlink(missing_ok=True)
        config_file = self.folder / "config.json"
        text = json.dumps(self.config, indent=2, sort_keys=True)
        if config_file.exists():
            if json.loads(config_file.read_text()) != json.loads(text):
                raise SystemExit(
                    f"{self.folder} holds a run with other settings (or the engine code has changed since). "
                    "Use another name, or delete that folder to start over."
                )
        else:
            config_file.write_text(text)
        self._load(tidy=True)

    def close(self) -> None:
        """Let another process use the folder (also happens when this one ends)."""
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    @classmethod
    def stored(cls, folder: Path, match_id: Callable[[str, GameResult], str]) -> "Run":
        """A finished or stopped run, read without changing anything."""
        try:
            config = json.loads((folder / "config.json").read_text())
        except (OSError, ValueError) as error:
            raise SystemExit(f"{folder / 'config.json'} cannot be read: {error}")
        run = cls(folder, config, match_id)
        run._load(tidy=False)
        return run

    def _load(self, tidy: bool) -> None:
        if not self.games_file.exists():
            return
        kept = []
        for line in self.games_file.read_text().splitlines():
            try:
                record = json.loads(line)
                key = record.pop("key")
                meta = {"match_id": record.pop("match_id", None), "finished_at": record.pop("finished_at", None)}
                result = GameResult(**record)
            except (ValueError, KeyError, TypeError):
                continue  # a line cut off when the run was stopped: that game is played again
            # Games stored before ids were kept get the id they were submitted with.
            meta["match_id"] = meta["match_id"] or self.match_id(key, result)
            self.finished[key] = result
            self.meta[key] = meta
            kept.append(line)
        if tidy:
            temporary = self.folder / ".games.tmp"
            temporary.write_text("".join(f"{line}\n" for line in kept))
            temporary.replace(self.games_file)

    def in_played_order(self, *stages: int) -> list[GameResult]:
        """The stages' games in the order they finished, which is also the order the leaderboard got them."""
        prefixes = tuple(f"{stage}/" for stage in stages)
        return [result for key, result in self.finished.items() if key.startswith(prefixes)]

    def add(self, key: str, result: GameResult) -> dict[str, Any]:
        """Store a finished game and return its ``match_id`` and ``finished_at``."""
        meta = {"match_id": self.match_id(key, result), "finished_at": time.time()}
        self.finished[key] = result
        self.meta[key] = meta
        with self.games_file.open("a") as file:
            file.write(json.dumps({"key": key, **meta, **asdict(result)}) + "\n")
        return meta


def result_match(
    result: GameResult,
    identities: dict[str, dict[str, Any]],
    setup: dict[str, Any],
    run: str,
    meta: dict[str, Any],
    board_name: str = "",
) -> dict[str, Any]:
    """A stored game as a leaderboard match (see ``laserchess.matches``)."""
    sides = [
        {**identities[label], "performance": performance}
        for label, performance in zip((result.first, result.second), result.performance)
    ]
    match = build_match(sides, result.winner_seat, result.reason, result.turns, setup, "tournament",
                        run=run, id=meta["match_id"], played_at=meta["finished_at"])
    if board_name:
        match["board"]["name"] = board_name[:100]
    return match


def folder_name(run: str) -> str:
    """A folder name for a run name: letters, digits, dots, dashes and underscores."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", run).strip("-.")[:100] or "tournament"


def match_id(run: str, key: str, seed: int) -> str:
    """A tournament game's leaderboard id, the same whenever it is sent."""
    return f"tour:{derive_seed(run, key)}:{seed}"


def new_run(requested: str | None) -> tuple[str, Path]:
    """The run's name and a new folder for it under ``TOURNAMENTS_DIR``.

    A name given with ``--run`` must be new. The default name, the date and
    time, gets a number added if another tournament started the same second.
    """
    base = (requested or time.strftime("Tournament %Y-%m-%d %H:%M:%S"))[:100]
    for attempt in range(1, 1000):
        run = base if attempt == 1 else f"{base[:94]} ({attempt})"
        folder = TOURNAMENTS_DIR / folder_name(run)
        try:
            folder.mkdir(parents=True)
            return run, folder
        except FileExistsError:
            if requested:
                raise SystemExit(
                    f"A tournament named {run!r} is already stored in {folder}. "
                    "Choose another --run, or delete that folder."
                ) from None
    raise SystemExit(f"Too many tournaments named {base!r}.")


def _worker_init(imports: list[str]) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the main process handles Ctrl+C
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    import_modules(imports)


#: Set when the run is asked to stop. Interrupting an engine in the middle of a search can
#: leave it in a state that raises some other error, so the flag is what counts.
_STOP = threading.Event()


def _interrupt(*_: Any) -> None:
    _STOP.set()
    raise KeyboardInterrupt


def _kill(pool: ProcessPoolExecutor) -> None:
    """Stop the workers without waiting for the games they are playing."""
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        process.kill()


def _play_job(args: tuple) -> GameResult:
    return play_game(*args)


def game_key(first: Entrant, second: Entrant, opening: int) -> str:
    """A game's key in games.jsonl: which opening, and who moved first."""
    return f"{opening}/{first.label}/{second.label}"


def rounds(entrants: list[Entrant]) -> list[list[tuple[Entrant, Entrant]]]:
    """A round robin in rounds: every pair meets in exactly one round, and nobody plays twice in a round.

    The circle method: one entrant stays put while the others rotate around it.
    With an odd number, each round leaves a different entrant out.
    """
    circle: list[Entrant | None] = list(entrants)
    if len(circle) % 2:
        circle.append(None)  # whoever meets None sits the round out
    size = len(circle)
    result = []
    for number in range(size - 1):
        pairs = []
        for index in range(size // 2):
            a, b = circle[index], circle[size - 1 - index]
            if a is None or b is None:
                continue
            # Vary who is listed first, so nobody is always first in the round's opening half.
            pairs.append((b, a) if (number + index) % 2 else (a, b))
        result.append(pairs)
        circle = [circle[0], circle[-1], *circle[1:-1]]
    return result


def schedule(entrants: list[Entrant], openings: int) -> list[tuple[Entrant, Entrant, int]]:
    """Each pair plays each opening twice, swapping sides.

    The games come in rounds, opening by opening. In a round every entrant plays
    one game as the first mover, then one as the second. So at any point of a
    run, and in a run cut short, no entrant has played more than one game more
    than another (two when the number of entrants is odd, as one sits out each
    round), and ratings that change after every game treat everyone alike.
    Games played in parallel start in this order too.
    """
    jobs = []
    played = {entrant.label: 0 for entrant in entrants}
    for opening in range(openings):
        for pairs in rounds(entrants):
            # Those who sat out a round are behind, so their games come first and they catch up
            # before the others move further ahead. Ties keep the round's order.
            pairs = sorted(pairs, key=lambda pair: sorted((played[pair[0].label], played[pair[1].label])))
            jobs += [(a, b, opening) for a, b in pairs]
            jobs += [(b, a, opening) for a, b in pairs]
            for a, b in pairs:
                played[a.label] += 2
                played[b.label] += 2
    return jobs


def summarize(entrants: list[Entrant], results: list[GameResult]) -> str:
    labels = [entrant.label for entrant in entrants]
    table = {label: {"games": 0, "wins": 0, "draws": 0, "losses": 0} for label in labels}
    pair_points: dict[tuple[str, str], float] = {}
    pair_games: dict[tuple[str, str], int] = {}
    openings: dict[tuple[str, str, int], list[float]] = {}  # the scores of an opening's two games
    for result in results:
        for me, other in ((result.first, result.second), (result.second, result.first)):
            row = table[me]
            row["games"] += 1
            points = 1.0 if result.winner == me else 0.5 if result.winner is None else 0.0
            row["wins" if points == 1 else "draws" if points == 0.5 else "losses"] += 1
            pair_points[me, other] = pair_points.get((me, other), 0.0) + points
            pair_games[me, other] = pair_games.get((me, other), 0) + 1
            openings.setdefault((me, other, result.opening), []).append(points)

    def observations(me: str, other: str | None = None) -> list[float]:
        return [
            sum(scores) / len(scores)
            for (mine, theirs, _), scores in openings.items()
            if mine == me and other in (None, theirs)
        ]

    def elo_range(scores: list[float]) -> str:
        low, high = paired_interval(scores)
        return f"[{elo_difference(low):+.0f}, {elo_difference(high):+.0f}]"

    def score(label: str) -> float:
        row = table[label]
        return (row["wins"] + 0.5 * row["draws"]) / row["games"] if row["games"] else 0.0

    ranked = sorted(labels, key=score, reverse=True)
    width = max(len(label) for label in labels) + 2
    lines = [
        "",
        "Standings (Elo against the rest of the field)",
        f"{'#':<3}{'entrant':<{width}}{'games':>6}{'W':>5}{'D':>5}{'L':>5}{'score':>8}{'Elo':>7}{'95% interval':>16}",
    ]
    for rank, label in enumerate(ranked, 1):
        row = table[label]
        lines.append(
            f"{rank:<3}{label:<{width}}{row['games']:>6}{row['wins']:>5}{row['draws']:>5}{row['losses']:>5}"
            f"{score(label):>8.1%}{elo_difference(score(label)):>+7.0f}{elo_range(observations(label)):>16}"
        )
    lines += ["", "Head to head (row's score against column)"]
    lines.append(" " * width + "".join(f"{label[:9]:>10}" for label in ranked))
    for me in ranked:
        cells = []
        for other in ranked:
            if me == other or not pair_games.get((me, other)):
                cells.append(f"{'-':>10}")
            else:
                cells.append(f"{pair_points[me, other]:>5.1f}/{pair_games[me, other]:<4}")
        lines.append(f"{me:<{width}}" + "".join(cells))
    lines += ["", "Each pairing (Elo of the first over the second, with its 95% interval)"]
    for index, me in enumerate(ranked):
        for other in ranked[index + 1:]:
            scores = observations(me, other)
            if not scores:
                continue
            low, high = paired_interval(scores)
            verdict = f"{me} is stronger" if low > 0.5 else f"{other} is stronger" if high < 0.5 else "not separated"
            elo = elo_difference(pair_points[me, other] / pair_games[me, other])
            lines.append(
                f"{me} vs {other}: {elo:+.0f} {elo_range(scores)} from {len(scores)} opening(s): {verdict}"
            )
    reasons: dict[str, int] = {}
    for result in results:
        reasons[result.reason] = reasons.get(result.reason, 0) + 1
    lines += ["", "Game endings: " + ", ".join(f"{reason} {count}" for reason, count in sorted(reasons.items()))]
    return "\n".join(lines)


def save_results(path: Path, results: list[GameResult]) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps([asdict(result) for result in results], indent=2))
    temporary.replace(path)  # an interrupted run keeps the games it finished


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python3 -m laserchess.tournament",
        description="Play a round-robin tournament between Laser Chess engines.",
        epilog=__doc__.split("Every pair", 1)[0].split("\n\n", 1)[1],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--engine", nargs="+", action="extend", default=[], metavar="NAME",
        help="saved engines to enter (default: all of them)",
    )
    parser.add_argument("--import", dest="imports", action="append", default=[],
                        help="module name or .py file to import first (registers engines/evaluators)")
    parser.add_argument("--setup", help="name of a board saved from the editor or in laserchess.setups (" + ", ".join(SETUPS) + ") "
                        "or a JSON file with a setup (or {\"setup\": ...}); default is the sample board")
    parser.add_argument("--openings", type=int, default=10,
                        help="openings each pair plays, each from both sides (default 10, so 20 games a pair)")
    parser.add_argument("--quiet-limit", type=int,
                        help="draw after this many actions in a row without a piece destroyed "
                        "(default: the board's draw_after_quiet_moves, normally 30)")
    parser.add_argument("--move-timeout", type=float,
                        help="seconds to wait for a move before the engine loses (default: 60, "
                        "or twice its time_limit if that is more)")
    parser.add_argument("--random-openings", type=int, default=2,
                        help="random actions that make up each opening (default 2)")
    parser.add_argument("--seed", type=int, help="repeats a run's openings and engine seeds (default: random)")
    parser.add_argument("--jobs", type=int, default=1, help="games to play in parallel (default 1)")
    parser.add_argument("--json", help="also write the results to this JSON file, updated after each game")
    parser.add_argument("--run", help="name for this tournament on the leaderboard (default: the date and time)")
    parser.add_argument("--server", help="server to submit results to (default: the one running from this folder)")
    parser.add_argument("--no-submit", action="store_true", help="keep the results off the leaderboard")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    import_modules(args.imports)

    entrants = saved_entrants(args.engine)
    setup: dict[str, Any] = default_setup()
    board_name = ""
    if args.setup in SETUPS:
        setup = get_setup(args.setup)
        board_name = args.setup
    elif args.setup:
        try:
            saved = get_board(args.setup)
        except GameError as error:
            raise SystemExit(f"Saved board {args.setup!r} is unusable: {error}")
        if saved is None and not Path(args.setup).is_file():
            raise SystemExit(f"{args.setup!r} is neither a board name nor a file.")
        loaded = saved or json.loads(Path(args.setup).read_text())
        setup = loaded.get("setup", loaded)
        board_name = args.setup if saved else Path(args.setup).stem

    if args.quiet_limit is not None:
        setup = {**setup, "draw_after_quiet_moves": args.quiet_limit}

    labels = [entrant.label for entrant in entrants]
    if len(entrants) < 2:
        raise SystemExit("A tournament needs at least two saved engines; create them with laserchess/engines/<file>.py.")
    if len(set(labels)) != len(labels):
        raise SystemExit("Name each engine only once.")
    try:
        probe = Game(setup)
        identities: dict[str, dict[str, Any]] = {}
        for entrant in entrants:
            engine = build_engine(entrant)
            if not engine.supports(probe):
                raise SystemExit(f"{entrant.label} does not support this setup.")
            # Identified once, up front, so editing the code mid-run cannot split a run. Also
            # kept with the results when not submitting, so that they can be uploaded later.
            identities[entrant.label] = {**participant(engine), "label": str(entrant.label)[:80]}
    except GameError as error:
        raise SystemExit(f"Invalid setup or entrant: {error}")
    if len(probe.players) != 2:
        raise SystemExit("Tournaments currently support two-player setups only.")

    if args.openings < 1 or args.random_openings < 0:
        raise SystemExit("--openings must be at least 1 and --random-openings at least 0.")
    seed = random.randrange(2**32) if args.seed is None else args.seed
    openings = generate_openings(setup, args.openings, args.random_openings, derive_seed(seed, "openings"))
    if not openings:
        raise SystemExit("No usable opening was found: every one tried captures a king or allows it at once.")
    if len(openings) < args.openings:
        print(f"Only {len(openings)} different openings were found; playing those.", flush=True)
    jobs = [
        (game_key(first, second, index),
         (setup, first, second, openings[index], derive_seed(seed, index, first.label, second.label),
          args.move_timeout, index))
        for first, second, index in schedule(entrants, len(openings))
    ]
    print(f"{len(entrants)} entrants, {len(jobs)} games, {args.jobs} parallel job(s), seed {seed}", flush=True)
    per_pair = 2 * len(openings)
    margin = elo_difference(0.5 + 0.98 / math.sqrt(per_pair))  # about 95%, for even engines without draws
    print(f"{per_pair} games a pair: differences under roughly {margin:.0f} Elo are unlikely to show.", flush=True)
    run, folder = new_run(args.run)
    config = {
        "kind": "tournament",
        "run": run,
        "board_name": board_name,
        "setup": setup,
        "seed": seed,
        "openings": len(openings),
        "random_openings": args.random_openings,
        "move_timeout": args.move_timeout,
        "entrants": [asdict(entrant) for entrant in entrants],
        "identities": identities,
        "started_at": time.time(),
    }
    stored = Run(folder, config, lambda key, result: match_id(run, key, result.seed))
    stored.open()
    print(f"Results are kept in {folder}", flush=True)
    reporter = None if args.no_submit else MatchReporter(args.server)
    if reporter:
        seen_identities: dict[str, str] = {}
        for label, identity in identities.items():
            key = json.dumps({**identity, "label": ""}, sort_keys=True)
            if key in seen_identities:
                print(
                    f"Note: {label} and {seen_identities[key]} are the same engine to the leaderboard, "
                    "which does not rate games between them.",
                    flush=True,
                )
            seen_identities.setdefault(key, label)
    results: list[GameResult] = []

    def report(key: str, result: GameResult) -> None:
        results.append(result)
        meta = stored.add(key, result)  # on file first, so it can be uploaded even if sending fails
        if reporter:
            reporter.submit(result_match(result, identities, setup, run, meta, board_name))
        if args.json:
            save_results(Path(args.json), results)
        if result.error:
            print(f"Engine error: {result.error}", file=sys.stderr, flush=True)
        outcome = f"{result.winner} wins" if result.winner else "draw"
        print(
            f"[{len(results):>3}/{len(jobs)}] {result.first} vs {result.second}: {outcome}"
            f" ({result.reason}, {result.turns} turns, {result.seconds:.1f}s)",
            flush=True,
        )

    # Stopping (Ctrl+C, or Stop on the web page, which sends SIGTERM) keeps the games played so far.
    _STOP.clear()
    handlers = {number: signal.signal(number, _interrupt) for number in (signal.SIGTERM, signal.SIGINT)}
    stopped = False
    try:
        if args.jobs > 1:
            pool = ProcessPoolExecutor(args.jobs, initializer=_worker_init, initargs=(args.imports,))
            try:
                futures = {pool.submit(_play_job, arguments): key for key, arguments in jobs}
                for future in as_completed(futures):
                    report(futures[future], future.result())
            except BaseException:
                _kill(pool)
                raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
        else:
            for key, arguments in jobs:
                result = play_game(*arguments)
                if _STOP.is_set():
                    raise KeyboardInterrupt  # the game was cut off, whatever it reports: leave it out
                report(key, result)
    except KeyboardInterrupt:
        stopped = True
        print(f"\nStopped after {len(results)} of {len(jobs)} games.", flush=True)
    finally:
        stored.close()
        for number, handler in handlers.items():
            signal.signal(number, handler)

    summary = summarize(entrants, results) if results else "\nNo games were finished."
    heading = f"{run} (stopped after {len(results)} of {len(jobs)} games)" if stopped else run
    (folder / "report.txt").write_text(f"{heading}\n{summary}\n")
    print(summary)
    print(f"\nResults: {folder}")
    if reporter:
        print(f"{reporter.summary()} (run {run!r})")
    return 130 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
