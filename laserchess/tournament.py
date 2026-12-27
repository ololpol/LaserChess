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
each side. An opening is ``--random-openings`` random actions from the board's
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

Each finished game is submitted to the leaderboard of the running server, or
queued for it if none is running. ``--no-submit`` turns that off.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import json
import math
import random
import signal
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Any, Iterator

from .engine import Game, GameError, default_setup
from .engines import ENGINES, Engine, create_engine
from .engines.base import EngineTimeout, move_timeout
from .leaderboard import elo_difference, paired_interval
from .match_client import MatchReporter
from .matches import add_move, build_match, empty_performance, participant
from .saved_boards import get_board
from .setups import SETUPS, get_setup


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


def _worker_init(imports: list[str]) -> None:
    import_modules(imports)


def _play_job(args: tuple) -> GameResult:
    return play_game(*args)


def schedule(entrants: list[Entrant], openings: int) -> list[tuple[Entrant, Entrant, int]]:
    """Each pair plays each opening twice, swapping sides.

    Ordered by opening, so that a run cut short is still evenly spread.
    """
    jobs = []
    for opening in range(openings):
        for a, b in combinations(entrants, 2):
            jobs += [(a, b, opening), (b, a, opening)]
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
            if not args.no_submit:
                # Identified once, up front, so editing the code mid-run cannot split a run.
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
        (setup, first, second, openings[index], derive_seed(seed, index, first.label, second.label),
         args.move_timeout, index)
        for first, second, index in schedule(entrants, len(openings))
    ]
    print(f"{len(entrants)} entrants, {len(jobs)} games, {args.jobs} parallel job(s), seed {seed}", flush=True)
    per_pair = 2 * len(openings)
    margin = elo_difference(0.5 + 0.98 / math.sqrt(per_pair))  # about 95%, for even engines without draws
    print(f"{per_pair} games a pair: differences under roughly {margin:.0f} Elo are unlikely to show.", flush=True)
    run = (args.run or time.strftime("Tournament %Y-%m-%d %H:%M:%S"))[:100]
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

    def report(result: GameResult) -> None:
        results.append(result)
        if reporter:
            sides = [
                {**identities[label], "performance": performance}
                for label, performance in zip((result.first, result.second), result.performance)
            ]
            match = build_match(sides, result.winner_seat, result.reason, result.turns, setup, "tournament", run=run)
            match["board"]["name"] = board_name[:100]
            reporter.submit(match)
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

    if args.jobs > 1:
        with ProcessPoolExecutor(args.jobs, initializer=_worker_init, initargs=(args.imports,)) as pool:
            futures = [pool.submit(_play_job, job) for job in jobs]
            for future in as_completed(futures):
                report(future.result())
    else:
        for job in jobs:
            report(play_game(*job))

    print(summarize(entrants, results))
    if reporter:
        print(f"{reporter.summary()} (run {run!r})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
