"""A large two-stage experiment: which engine and which evaluator settings are best?

Usage, from the project folder::

    python3 -m laserchess.experiment --quick      # a few minutes: check that it all works
    python3 -m laserchess.experiment --estimate   # time a sample, predict the full run
    python3 -m laserchess.experiment              # the full run

The entrants are a random engine, a greedy engine and alpha-beta engines whose
``standard`` evaluator differs only in its parameters: the defaults, settings
that put extreme weight on one thing, and random samples. ``mobility`` is 0 for
all of them. They are saved in ``saved_engines/``, so they also appear on the
web page and the leaderboard.

Stage 1 is a round robin of everyone. Stage 2 is a second round robin between
the best alpha-beta engines of stage 1, on openings not used before, so that
the final ranking is not flattered by the luck that got them there. Games are
played in rounds, so all engines of a stage have played about as many games at
any point (see ``tournament.schedule``).

The report's ratings are Elo ratings computed as on the leaderboard (see
``laserchess.elo``), replayed in the order the games finished. Finalists are
chosen by ratings fitted to all of stage 1 at once, which do not depend on that
order.

Alpha-beta searches to a fixed ``--depth``, so the results do not depend on how
fast or busy the computer is. They only hold for that depth and board.

Every finished game is written to ``experiments/<name>/games.jsonl``. Running
the same command again carries on where it stopped. A run keeps its settings:
to change them, or after changing engine code, use another ``--name``. Results
also go to the leaderboard as they come; ``python3 -m laserchess.upload
experiment <name>`` sends them again, for example after ``--no-submit``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import signal
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from itertools import combinations
from pathlib import Path
from typing import Any

from . import elo, saved_engines
from .engine import Game, default_setup
from .engines import create_engine
from .engines.evaluation import derived_piece_value
from .leaderboard import elo_difference, paired_interval, rating_margins, ratings
from .match_client import MatchReporter
from .matches import engine_id, participant
from .setups import SETUPS, get_setup
from .tournament import (
    Entrant,
    GameResult,
    Run,
    derive_seed,
    generate_openings,
    play_game,
    result_match,
    schedule,
    summarize,
)

EXPERIMENTS_DIR = Path(os.environ.get("LASERCHESS_EXPERIMENTS_DIR") or Path(__file__).resolve().parent.parent / "experiments")

#: The size of the full run. Openings are played from both sides by every pairing.
FULL = {"depth": 3, "openings": 4, "finalists": 6, "final_openings": 60, "samples": 12}
QUICK = {"depth": 1, "openings": 1, "finalists": 3, "final_openings": 2, "samples": 12}

#: Safety net only: at the depths used here the search finishes long before this.
TIME_LIMIT = 60.0
SAMPLE_SEED = 2026  # fixed, so the sampled engines are the same in every experiment

#: The ``standard`` evaluator's own settings, with mobility switched off.
BASE = {"material": 1.0, "threat_to_move": 0.8, "threat_waiting": 0.3, "coverage": 0.02,
        "mobility": 0.0, "royal_value": 20.0}

#: Changes to ``BASE`` that lean hard on one thing.
EXTREMES: dict[str, dict[str, Any]] = {
    "baseline": {},
    "material-only": {"threat_to_move": 0.0, "threat_waiting": 0.0, "coverage": 0.0},
    "material-heavy": {"material": 5.0},
    "threats-only": {"material": 0.0, "threat_to_move": 1.0, "threat_waiting": 1.0, "coverage": 0.0},
    "threat-now-heavy": {"threat_to_move": 5.0},
    "threat-later-heavy": {"threat_waiting": 5.0},
    "no-threats": {"threat_to_move": 0.0, "threat_waiting": 0.0},
    "coverage-heavy": {"coverage": 0.5},
    "coverage-only": {"material": 0.0, "threat_to_move": 0.0, "threat_waiting": 0.0, "coverage": 1.0},
    "royal-huge": {"royal_value": 200.0},
    "royal-small": {"royal_value": 2.0},
    "lasers-precious": {"piece_values": {"laser": 20.0}},
    "mirrors-precious": {"piece_values": {"mirror": 10.0}},
    "defenders-precious": {"piece_values": {"defender": 10.0}},
}


def sampled_params(setup: dict[str, Any], count: int) -> dict[str, dict[str, Any]]:
    """``count`` random settings from a reasonable range around the defaults."""
    rng = random.Random(SAMPLE_SEED)
    game = Game(setup)

    def log_uniform(low: float, high: float) -> float:
        return float(f"{math.exp(rng.uniform(math.log(low), math.log(high))):.2g}")

    samples = {}
    for number in range(1, count + 1):
        params = {
            "material": round(rng.uniform(0.5, 2.0), 2),
            "threat_to_move": round(rng.uniform(0.2, 2.0), 2),
            "threat_waiting": round(rng.uniform(0.0, 1.0), 2),
            "coverage": log_uniform(0.005, 0.2),
            "royal_value": log_uniform(8.0, 60.0),
            # Each piece type between half and twice its usual value.
            "piece_values": {
                name: round(derived_piece_value(kind, False, 0.0) * log_uniform(0.5, 2.0), 2)
                for name, kind in sorted(game.piece_types.items())
                if name not in game.royal_piece_types
            },
        }
        samples[f"sample-{number:02d}"] = params
    return samples


def planned_engines(setup: dict[str, Any], depth: int, samples: int) -> list[tuple[str, str, dict[str, Any]]]:
    """``(name, type, options)`` for every entrant."""
    plan: list[tuple[str, str, dict[str, Any]]] = [("random", "random", {}), ("greedy", "greedy", {})]
    pieces = set(setup["piece_types"])
    for label, changes in {**EXTREMES, **sampled_params(setup, samples)}.items():
        params = {**BASE, **changes}
        if "piece_values" in params:
            params["piece_values"] = {k: v for k, v in params["piece_values"].items() if k in pieces}
        options = {"depth": depth, "time_limit": TIME_LIMIT, "evaluator": "standard", "evaluator_params": params}
        plan.append((f"d{depth}-{label}", "alphabeta", options))
    return plan


def identity_of(engine_type: str, options: dict[str, Any]) -> str:
    return engine_id(**participant(create_engine(engine_type, options)))


def save_entrant(name: str, engine_type: str, options: dict[str, Any]) -> Entrant:
    """The saved engine that is this one, creating it if there is none yet."""
    identity = identity_of(engine_type, options)
    for record in saved_engines.list_saved():
        if record.get("id") == identity:
            return Entrant(record["name"], record["engine"], record["options"])
    try:
        record = saved_engines.create(name, engine_type, options)
    except saved_engines.EngineExists as error:
        raise SystemExit(f"{error} Delete saved_engines/{name}.json or rename it, then run again.")
    return Entrant(record["name"], record["engine"], record["options"])


def experiment_folder(name: str) -> Path:
    return EXPERIMENTS_DIR / name


def leaderboard_run(name: str) -> str:
    """The experiment's run name on the leaderboard."""
    return f"Experiment {name}"


def match_id(folder: Path, key: str, seed: int) -> str:
    """A game's leaderboard id, so that a game replayed after a stop counts only once.

    Kept as it always was, so that games submitted before ids were stored in
    games.jsonl get the same id when uploaded again.
    """
    return f"exp:{derive_seed(str(folder), key)}:{seed}"


def game_jobs(
    stage: int, entrants: list[Entrant], openings: list[list[dict[str, Any]]], setup: dict[str, Any], seed: int
) -> list[tuple[str, tuple]]:
    """``(key, arguments of play_game)`` for a round robin."""
    jobs = []
    for first, second, index in schedule(entrants, len(openings)):
        key = f"{stage}/{index}/{first.label}/{second.label}"
        game_seed = derive_seed(seed, stage, index, first.label, second.label)
        jobs.append((key, (setup, first, second, openings[index], game_seed, None, index)))
    return jobs


def _play(job: tuple[str, tuple]) -> tuple[str, GameResult]:
    key, arguments = job
    return key, play_game(*arguments)


def _worker_init() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the main process handles Ctrl+C
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    if sys.platform == "linux":  # do not linger if the main process is killed
        import ctypes

        ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG


def _interrupt(*_: Any) -> None:
    raise KeyboardInterrupt


def duration(seconds: float) -> str:
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min {int(seconds % 60):02d} s"


def _kill(pool: ProcessPoolExecutor) -> None:
    """Stop the workers without waiting for the games they are playing."""
    for process in list((getattr(pool, "_processes", None) or {}).values()):
        process.kill()


def play_stage(run: Run, title: str, jobs: list[tuple[str, tuple]], workers: int, on_result) -> list[GameResult]:
    """Play the games of a stage that are not on file yet, and return all of them."""
    waiting = [job for job in jobs if job[0] not in run.finished]
    print(f"\n{title}: {len(jobs)} games, {len(jobs) - len(waiting)} already played", flush=True)
    if waiting:
        started = reported = time.monotonic()
        pool = ProcessPoolExecutor(workers, initializer=_worker_init)
        try:
            futures = [pool.submit(_play, job) for job in waiting]
            for done, future in enumerate(as_completed(futures), start=1):
                key, result = future.result()
                meta = run.add(key, result)  # on file first, so it can be uploaded even if sending fails
                on_result(key, result, meta)
                if result.error:
                    print(f"Engine error: {result.error}", file=sys.stderr, flush=True)
                now = time.monotonic()
                if now - reported >= 60 or done == len(waiting):
                    reported = now
                    left = (now - started) / done * (len(waiting) - done)
                    print(f"  {done}/{len(waiting)} games, {duration(now - started)} gone, "
                          f"about {duration(left)} left in this stage", flush=True)
        except BaseException:
            _kill(pool)  # games under way are replayed next time
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    return [run.finished[key] for key, _ in jobs]


# ------------------------------------------------------------------- reports


def fitted_order(results: list[GameResult]) -> list[str]:
    """Entrants best first, by ratings fitted to all results at once, whatever their order.

    Used to choose the finalists: in a round robin, where everyone met everyone,
    this is fairer than Elo ratings, which weigh the latest games more.
    """
    return [row["label"] for row in fitted_standings(results)]


def fitted_standings(results: list[GameResult]) -> list[dict[str, Any]]:
    """Every entrant's record and fitted rating (with a 95% margin), best first."""
    pairs: dict[tuple[str, str], list[int]] = {}
    for result in results:
        for me, other in ((result.first, result.second), (result.second, result.first)):
            record = pairs.setdefault((me, other), [0, 0, 0])
            record[0 if result.winner == me else 1 if result.winner is None else 2] += 1
    rating = ratings(pairs)
    margin = rating_margins(pairs, rating)
    rows = []
    for label in rating:
        wins, draws, losses = (sum(r[i] for (me, _), r in pairs.items() if me == label) for i in range(3))
        rows.append({"label": label, "rating": rating[label], "margin": margin[label], "wins": wins,
                     "draws": draws, "losses": losses, "score": (wins + draws / 2) / (wins + draws + losses)})
    return sorted(rows, key=lambda row: -row["rating"])


def describe(entrant: Entrant) -> str:
    """The parameters that differ from the baseline."""
    if entrant.engine != "alphabeta":
        return entrant.engine
    params = (entrant.options or {}).get("evaluator_params", {})
    changed = [f"{name}={json.dumps(value, separators=(',', ':'))}" for name, value in params.items()
               if BASE.get(name) != value]
    return " ".join(changed) or "baseline"


def elo_ratings(played: list[GameResult]) -> elo.Ratings:
    """Elo ratings as on the leaderboard, after the games in the order given (the order they finished)."""
    return elo.replay(
        {
            "engines": [{"id": result.first}, {"id": result.second}],
            "winner": result.winner_seat,
            "played": number,  # keeps the order given
            "id": f"{number:09d}",
        }
        for number, result in enumerate(played)
    )


def standings(results: list[GameResult], ratings: elo.Ratings) -> list[dict[str, Any]]:
    """The records in ``results`` with the entrants' ``ratings``, best rated first."""
    records: dict[str, list[int]] = {}
    for result in results:
        for me in (result.first, result.second):
            outcome = 0 if result.winner == me else 1 if result.winner is None else 2
            records.setdefault(me, [0, 0, 0])[outcome] += 1
    rows = []
    for label, (wins, draws, losses) in records.items():
        rated = ratings.get(label, {"rating": elo.BASE_RATING, "games": 0})
        rows.append({"label": label, "rating": rated["rating"], "rated_games": int(rated["games"]), "wins": wins,
                     "draws": draws, "losses": losses, "score": (wins + draws / 2) / (wins + draws + losses)})
    return sorted(rows, key=lambda row: (-row["rating"], row["label"]))


def table(
    results: list[GameResult], ratings: elo.Ratings, entrants: dict[str, Entrant], marked: frozenset[str] = frozenset()
) -> str:
    """Standings with Elo ratings as on the leaderboard, and each entrant's record in ``results``.

    Entrants in ``marked`` get a ``*`` (the finalists, in stage 1).
    """
    width = max(len(label) for label in entrants) + 4
    lines = [f"{'#':<4}{'engine':<{width}}{'rating':>7}{'rated':>7}{'score':>8}{'W':>6}{'D':>6}{'L':>6}  parameters"]
    for rank, row in enumerate(standings(results, ratings), start=1):
        name = f"{row['label']} *" if row["label"] in marked else row["label"]
        lines.append(
            f"{rank:<4}{name:<{width}}{row['rating']:>7.0f}{row['rated_games']:>7}{row['score']:>8.1%}"
            f"{row['wins']:>6}{row['draws']:>6}{row['losses']:>6}  {describe(entrants[row['label']])}"
        )
    return "\n".join(lines)


RATING_NOTE = (
    "Ratings are Elo ratings as on the leaderboard: everyone starts at 1500 and each game moves\n"
    f"both players' ratings (K = {elo.K_NEW:g} for the first {elo.NEW_GAMES} games, then {elo.K_ESTABLISHED:g}), "
    "replayed in the order the games finished.\n'rated' counts the games behind each rating."
)


def conclusion(results: list[GameResult], ratings: elo.Ratings) -> str:
    """Whether the top scorer of the final is clearly better than the others.

    Judged by score, not rating: in the final everyone met everyone equally
    often, while Elo ratings weigh the latest games more, so the top few can
    swap places by chance.
    """
    rows = sorted(standings(results, ratings), key=lambda row: (-row["score"], row["label"]))
    best = rows[0]["label"]
    lines = [f"Top scorer in the final: {best} ({rows[0]['score']:.1%}). "
             "Against each of the others (95% interval, openings paired):"]
    for row in rows[1:]:
        openings: dict[int, list[float]] = {}
        for result in results:
            if {result.first, result.second} == {best, row["label"]}:
                points = 1.0 if result.winner == best else 0.5 if result.winner is None else 0.0
                openings.setdefault(result.opening, []).append(points)
        scores = [sum(values) / len(values) for values in openings.values()]
        low, high = paired_interval(scores)
        verdict = "better" if low > 0.5 else "WORSE head to head" if high < 0.5 else "not separated"
        lines.append(
            f"  vs {row['label']}: {elo_difference(sum(scores) / len(scores)):+.0f} Elo "
            f"[{elo_difference(low):+.0f}, {elo_difference(high):+.0f}]  {verdict}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------- main


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python3 -m laserchess.experiment", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--quick", action="store_true",
                        help="a tiny run to check that everything works; saves no engines and no leaderboard results")
    parser.add_argument("--estimate", action="store_true", help="time a sample of games and predict the whole run")
    parser.add_argument("--name", help="folder under experiments/ (default: main, or quick)")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1),
                        help="games to play in parallel (default: one less than the processors)")
    parser.add_argument("--setup", default=None, choices=sorted(SETUPS), help="built-in board (default: the sample board)")
    parser.add_argument("--seed", type=int, default=1, help="decides openings and engine seeds (default 1)")
    parser.add_argument("--no-submit", action="store_true", help="keep the results off the leaderboard")
    parser.add_argument("--server", help="leaderboard server (default: the one running from this folder)")
    for key, value in FULL.items():
        parser.add_argument(f"--{key.replace('_', '-')}", type=int, help=f"default {value}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    preset = QUICK if args.quick else FULL
    size = {key: preset[key] if getattr(args, key) is None else getattr(args, key) for key in FULL}
    if min(size["depth"], size["openings"], size["final_openings"], args.jobs) < 1 or size["finalists"] < 2:
        raise SystemExit("--depth, --openings, --final-openings and --jobs must be at least 1, --finalists at least 2.")
    setup = get_setup(args.setup) if args.setup else default_setup()

    plan = planned_engines(setup, size["depth"], size["samples"])
    if args.quick or args.estimate:  # leave saved_engines/ alone
        entrants = [Entrant(name, kind, options) for name, kind, options in plan]
    else:
        entrants = [save_entrant(*item) for item in plan]
    by_label = {entrant.label: entrant for entrant in entrants}

    total_openings = size["openings"] + size["final_openings"]
    openings = generate_openings(setup, total_openings, 2, derive_seed(args.seed, "openings"))
    if len(openings) < total_openings:
        raise SystemExit(f"This board only has {len(openings)} usable openings; ask for fewer.")
    first_openings, final_openings = openings[: size["openings"]], openings[size["openings"]:]
    first_jobs = game_jobs(1, entrants, first_openings, setup, args.seed)

    stage_one = len(first_jobs)
    stage_two = math.comb(min(size["finalists"], len(entrants) - 2), 2) * 2 * size["final_openings"]
    print(f"{len(entrants)} engines, depth {size['depth']}, {args.jobs} parallel games. "
          f"Stage 1: {stage_one} games; stage 2: {stage_two} games.", flush=True)

    if args.estimate:
        return estimate(first_jobs, entrants, size, args, setup, final_openings, stage_two)

    identities = {
        entrant.label: {**participant(create_engine(entrant.engine, entrant.options)), "label": entrant.label}
        for entrant in entrants
    }
    name = args.name or ("quick" if args.quick else "main")
    folder = experiment_folder(name)
    run = Run(folder, {**size, "seed": args.seed, "setup": setup,
                       "entrants": [asdict(entrant) for entrant in entrants], "identities": identities},
              lambda key, result: match_id(folder, key, result.seed))
    run.open(fresh=args.quick)

    reporter = None if args.quick or args.no_submit else MatchReporter(args.server)

    def submit(key: str, result: GameResult, meta: dict[str, Any]) -> None:
        if reporter is not None:
            reporter.submit(result_match(result, identities, setup, leaderboard_run(name), meta))

    signal.signal(signal.SIGTERM, _interrupt)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _interrupt)  # the terminal was closed
    try:
        first = play_stage(run, "Stage 1 (everyone)", first_jobs, args.jobs, submit)
        ranked = [label for label in fitted_order(first) if by_label[label].engine == "alphabeta"]
        finalists = [by_label[label] for label in ranked[: size["finalists"]]]
        report = [
            "STAGE 1: round robin of every engine",
            f"(* the best {size['finalists']} alpha-beta engines go to the final. They are chosen by ratings fitted",
            "to all of stage 1 at once, which do not depend on the order of the games, so they need not",
            "be the top rated below.)",
            "", RATING_NOTE, "",
            table(first, elo_ratings(run.in_played_order(1)), by_label, frozenset(e.label for e in finalists)),
        ]
        (folder / "report.txt").write_text("\n".join(report) + "\n")
        print("\n" + "\n".join(report), flush=True)

        final_jobs = game_jobs(2, finalists, final_openings, setup, args.seed)
        final = play_stage(run, "Stage 2 (final)", final_jobs, args.jobs, submit)
    except KeyboardInterrupt:
        print(f"\nStopped with {len(run.finished)} games saved. Run the same command to carry on.", flush=True)
        return 130
    finally:
        run.close()

    final_entrants = {entrant.label: entrant for entrant in finalists}
    overall = elo_ratings(run.in_played_order(1, 2))  # carrying on from stage 1, as on the leaderboard
    ending = [
        "", "STAGE 2: the final, on new openings",
        "(ratings after both stages; records from the final only)", "", table(final, overall, final_entrants), "",
        conclusion(final, overall), summarize(finalists, final),
    ]
    text = "\n".join(report + ending)
    (folder / "report.txt").write_text(text + "\n")
    print("\n".join(ending))
    print(f"\nReport: {folder / 'report.txt'}\nGames:  {run.games_file}")
    if reporter:
        print(reporter.summary())
    return 0


def estimate(first_jobs, entrants, size, args, setup, final_openings, stage_two: int) -> int:
    """Play a random sample of both stages, unsaved, and scale up the time it took."""
    rng = random.Random(args.seed)
    alphabeta = [entrant for entrant in entrants if entrant.engine == "alphabeta"]
    final_jobs = game_jobs(2, alphabeta, final_openings[:2], setup, args.seed)
    total = 0.0
    for label, jobs, games in (("Stage 1", first_jobs, len(first_jobs)), ("Stage 2", final_jobs, stage_two)):
        sample = rng.sample(jobs, min(len(jobs), 25 * args.jobs))
        started = time.monotonic()
        pool = ProcessPoolExecutor(args.jobs, initializer=_worker_init)
        try:
            busy = sum(result.seconds for _, result in pool.map(_play, sample))
        except BaseException:
            _kill(pool)
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        seconds = busy / len(sample) * games / args.jobs
        total += seconds
        print(f"{label}: {len(sample)} sample games took {duration(time.monotonic() - started)}; "
              f"{busy / len(sample):.1f} s a game, so {games} games take about {duration(seconds)}.", flush=True)
    print(f"Whole run: about {duration(total)} with {args.jobs} parallel games.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
