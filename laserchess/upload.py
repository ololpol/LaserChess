"""Send a stored tournament's or experiment's results to the leaderboard.

Usage, from the project folder::

    python3 -m laserchess.upload --list
    python3 -m laserchess.upload tournament "Tournament 2026-12-27 17:05:03"
    python3 -m laserchess.upload experiment main

Tournaments keep their results in ``tournaments/<run name>/`` and experiments in
``experiments/<name>/`` (config.json and games.jsonl). Both send results to the
leaderboard while they play; this sends them again, for example after
``--no-submit``, or when the server was not running and the queue was lost.

Uploading is safe to repeat: every game has a fixed id, and the leaderboard
ignores games it already has. Games keep the time they finished, so they are
placed correctly when ratings are recomputed. If no server is running, the
results are queued and added when it starts.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import experiment, saved_engines, tournament
from .engine import GameError
from .match_client import MatchReporter
from .matches import engine_id, participant

KINDS = ("tournament", "experiment")


def _config(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((folder / "config.json").read_text())
    except (OSError, ValueError):
        return None


def find_tournament(name: str) -> Path:
    """The folder of the tournament with this run name (or folder name)."""
    folders = sorted(path.parent for path in tournament.TOURNAMENTS_DIR.glob("*/config.json"))
    for folder in folders:
        if (_config(folder) or {}).get("run") == name:
            return folder
    by_folder = tournament.TOURNAMENTS_DIR / name
    if by_folder in folders:
        return by_folder
    known = ", ".join(repr((_config(folder) or {}).get("run", folder.name)) for folder in folders) or "none yet"
    raise SystemExit(f"No stored tournament is named {name!r}. Stored tournaments: {known}.")


def experiment_name(name: str) -> str:
    """An experiment's folder name; its leaderboard run name ("Experiment main") works too."""
    prefix = experiment.leaderboard_run("")
    return name[len(prefix):] if name.startswith(prefix) else name


def find_experiment(name: str) -> Path:
    folder = experiment.experiment_folder(experiment_name(name))
    if not (folder / "config.json").is_file():
        known = ", ".join(sorted(path.parent.name for path in experiment.EXPERIMENTS_DIR.glob("*/config.json")))
        raise SystemExit(f"No stored experiment is named {name!r}. Stored experiments: {known or 'none yet'}.")
    return folder


def load(kind: str, name: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """The run's name on the leaderboard, its games as leaderboard matches (in the order
    they finished), and its config."""
    if kind == "tournament":
        folder = find_tournament(name)
        run_name = (_config(folder) or {}).get("run", name)
        run = tournament.Run.stored(folder, lambda key, result: tournament.match_id(run_name, key, result.seed))
        board_name = run.config.get("board_name", "")
    else:
        folder = find_experiment(name)
        run_name = experiment.leaderboard_run(folder.name)
        run = experiment.Run.stored(folder, lambda key, result: experiment.match_id(folder, key, result.seed))
        board_name = ""
    config = run.config
    keys = list(run.finished)
    # Games stored before finish times were kept: just before the next known time, in file order.
    upper = time.time()
    for key in reversed(keys):
        meta = run.meta[key]
        if meta["finished_at"] is None:
            upper -= 0.001
            meta["finished_at"] = upper
        else:
            upper = meta["finished_at"]
    played = [
        tournament.result_match(run.finished[key], config["identities"], config["setup"], run_name, run.meta[key],
                                board_name)
        for key in keys
    ]
    return run_name, played, config


def engine_notes(identities: dict[str, dict[str, Any]]) -> list[str]:
    """Warnings about entrants whose results will not show under their name on the leaderboard."""
    notes = []
    for label, identity in sorted(identities.items()):
        played_as = engine_id(identity["engine"], identity["options"], identity["version"])
        try:
            record = saved_engines.get(label)
            saved = engine_id(**participant(saved_engines.build(record)))
        except (GameError, OSError, ValueError):
            notes.append(f"{label} is not a saved engine now; its games count once an engine with the "
                         "same settings and code is saved.")
            continue
        if saved != played_as:
            notes.append(f"The saved engine {label} has changed since this run (settings or code); "
                         "these games count for the version that played them.")
    return notes


def list_runs() -> str:
    lines = []
    for kind, base in (("tournament", tournament.TOURNAMENTS_DIR), ("experiment", experiment.EXPERIMENTS_DIR)):
        for folder in sorted(path.parent for path in base.glob("*/config.json")):
            config = _config(folder) or {}
            name = config.get("run", folder.name) if kind == "tournament" else folder.name
            games_file = folder / "games.jsonl"
            games = sum(1 for line in games_file.read_text().splitlines() if line.strip()) if games_file.exists() else 0
            lines.append(f"{kind:<11} {name!r:<44} {games:>6} games  ({folder})")
    return "\n".join(lines) or "No stored tournaments or experiments."


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python3 -m laserchess.upload", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("kind", nargs="?", choices=KINDS, help="what kind of run it was")
    parser.add_argument("name", nargs="?",
                        help="a tournament's run name (--run), or an experiment's name (--name, e.g. main)")
    parser.add_argument("--list", action="store_true", help="list the stored tournaments and experiments")
    parser.add_argument("--server", help="server to send to (default: the one running from this folder)")
    args = parser.parse_args(argv)
    if not args.list and (args.kind is None or args.name is None):
        parser.error("give the kind of run and its name, or --list")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list:
        print(list_runs())
        return 0
    run_name, played, config = load(args.kind, args.name)
    if not played:
        print(f"{args.kind.capitalize()} {args.name!r} has no finished games to upload.")
        return 0
    for note in engine_notes(config["identities"]):
        print(f"Note: {note}", file=sys.stderr)
    print(f"Uploading {len(played)} games as run {run_name!r}...", flush=True)
    reporter = MatchReporter(args.server)
    for match in played:
        reporter.submit(match)
    print(reporter.summary())
    if reporter.sent - reporter.already or reporter.queued:
        print("Ratings take new games in the order they arrive. If these games are older than others on the "
              "leaderboard, use Recompute ratings there to replay every match in the order played.")
    return 1 if reporter.lost else 0


if __name__ == "__main__":
    sys.exit(main())
