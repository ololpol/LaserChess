"""Tournaments and experiments for the web pages: what is stored, how far each has got, and starting or stopping one.

A run is the folder the scripts keep their results in (``tournaments/<run>/``
or ``experiments/<name>/``, see :class:`laserchess.tournament.Run`), so runs
started from the command line show up too. A run is going on while its process
holds the folder's lock, which also names that process so it can be stopped.

Runs started here are separate processes, so they carry on if the server stops.
Their output goes to ``run_logs/`` next to the saved games.
"""

from __future__ import annotations

import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock
from typing import Any

from . import experiment, saved_boards, saved_engines, tournament
from .engine import GameError, default_setup
from .experiment import elo_ratings, standings
from .game_store import DEFAULT_PATH
from .setups import SETUPS, get_setup

try:
    import fcntl
except ImportError:  # Windows: whether a run is going on is only known for runs started here
    fcntl = None

KINDS = ("tournament", "experiment")
PROJECT_DIR = Path(__file__).resolve().parent.parent
LOGS_DIR = DEFAULT_PATH.parent / "run_logs"
EXPERIMENT_NAME = re.compile(r"[A-Za-z0-9._-]{1,60}")
RECENT_GAMES = 15
LOG_LINES = 80
#: Entrants of an experiment besides its random samples: random, greedy and the extreme settings.
FIXED_ENTRANTS = 2 + len(experiment.EXTREMES)

#: Runs started by this server: (kind, id) -> {"process", "log", "options", "name"}.
LAUNCHED: dict[tuple[str, str], dict[str, Any]] = {}
LAUNCH_LOCK = Lock()
#: Parsed games.jsonl files, by (path, modification time, size).
_CACHE: dict[Path, tuple[tuple[int, int], Any]] = {}


class RunError(GameError):
    """A request about a run cannot be carried out."""


class RunConflict(RunError):
    """A run with that name exists, or is not in a state to do that."""


def base_dir(kind: str) -> Path:
    return tournament.TOURNAMENTS_DIR if kind == "tournament" else experiment.EXPERIMENTS_DIR


def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise RunError("Unknown kind of run.")


def _folder(kind: str, run_id: str) -> Path:
    _check_kind(kind)
    if not re.fullmatch(r"[A-Za-z0-9._() -]{1,100}", run_id) or run_id.startswith("."):
        raise RunError("There is no run with that name.")
    return base_dir(kind) / run_id


def _config(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((folder / "config.json").read_text())
    except (OSError, ValueError):
        return None


def _games(folder: Path) -> tuple[dict[str, tournament.GameResult], dict[str, dict[str, Any]]]:
    """The finished games and their metadata, in the order they finished. Cached while the file is unchanged."""
    path = folder / "games.jsonl"
    try:
        stat = path.stat()
    except OSError:
        return {}, {}
    signature = (stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(path)
    if cached and cached[0] == signature:
        return cached[1]
    # A line being written right now is skipped, and counted next time.
    run = tournament.Run(folder, {}, lambda key, result: "")
    run._load(tidy=False)
    _CACHE[path] = (signature, (run.finished, run.meta))
    return run.finished, run.meta


def running_pid(folder: Path) -> int | None | bool:
    """The process that has the run open, False if none does, or None if that cannot be told."""
    lock_file = folder / ".lock"
    if not lock_file.exists():
        return False
    if fcntl is None:
        return None
    with lock_file.open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            text = lock.read().strip()
            return int(text) if text.isdigit() else True
        fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def planned_games(kind: str, config: dict[str, Any]) -> list[int]:
    """How many games each stage has (one stage for a tournament)."""
    count = len(config.get("entrants", []))
    if kind == "tournament":
        return [count * (count - 1) * config.get("openings", 0)]
    finalists = min(config.get("finalists", 0), count - 2)
    return [count * (count - 1) * config.get("openings", 0),
            math.comb(max(finalists, 0), 2) * 2 * config.get("final_openings", 0)]


def _launched(kind: str, run_id: str) -> dict[str, Any] | None:
    with LAUNCH_LOCK:
        entry = LAUNCHED.get((kind, run_id))
        if entry is not None:
            entry["exit_code"] = entry["process"].poll()  # also reaps a finished process
        return entry


def summary(kind: str, folder: Path) -> dict[str, Any]:
    """A run's state and progress, for the list of runs."""
    config = _config(folder) or {}
    finished, meta = _games(folder)
    totals = planned_games(kind, config) if config else [0]
    stage_games = [sum(1 for key in finished if key.startswith(f"{n}/")) for n in (1, 2)]
    played = len(finished)
    total = sum(totals)
    launched = _launched(kind, folder.name)
    pid = running_pid(folder)
    if pid is None and launched:  # no locks to look at: go by the process started here
        pid = launched["exit_code"] is None
    if pid:
        status = "running"
    elif launched and launched["exit_code"] is None:
        status = "starting"
    elif total and played >= total:
        status = "finished"
    elif launched and launched["exit_code"] not in (0, 130, -signal.SIGTERM):
        status = "failed"
    else:
        status = "stopped"
    name = config.get("run", folder.name) if kind == "tournament" else folder.name
    times = [entry["finished_at"] for entry in meta.values() if entry.get("finished_at")]
    result = {
        "id": folder.name,
        "kind": kind,
        "name": name,
        "status": status,
        "games": played,
        "total": total,
        "entrants": [entrant["label"] for entrant in config.get("entrants", [])],
        "board": config.get("board_name") or _board_name(config.get("setup")),
        "started_at": config.get("started_at") or _created(folder),
        "last_game_at": max(times) if times else None,
        "launched_here": launched is not None,
        "log": launched is not None and Path(launched["log"]).exists(),
        "leaderboard_run": name if kind == "tournament" else experiment.leaderboard_run(folder.name),
    }
    if kind == "experiment":
        result["stages"] = [{"games": stage_games[n], "total": totals[n]} for n in (0, 1)]
        result["quick"] = folder.name == "quick"
        result["can_resume"] = status in ("stopped", "failed") and bool(config) and folder.name != "quick"
    return result


def _created(folder: Path) -> float | None:
    try:
        return (folder / "config.json").stat().st_mtime
    except OSError:
        return None


def _board_name(setup: Any) -> str:
    if not isinstance(setup, dict):
        return ""
    for name in SETUPS:
        if get_setup(name) == setup:
            return name
    return "Custom board"


def list_runs(kind: str) -> list[dict[str, Any]]:
    """Every stored run of this kind, and runs started here that have no folder (yet, or because they failed)."""
    _check_kind(kind)
    folders = sorted(path.parent for path in base_dir(kind).glob("*/config.json"))
    runs = [summary(kind, folder) for folder in folders]
    seen = {run["id"] for run in runs}
    with LAUNCH_LOCK:
        pending = [(key, entry) for key, entry in LAUNCHED.items() if key[0] == kind and key[1] not in seen]
    for (_, run_id), entry in pending:
        code = entry["process"].poll()
        runs.append({
            "id": run_id, "kind": kind, "name": entry["name"], "games": 0, "total": 0, "entrants": [], "board": "",
            "status": "starting" if code is None else "failed" if code not in (0, 130) else "stopped",
            "started_at": entry["started_at"], "last_game_at": None, "launched_here": True, "log": True,
            "leaderboard_run": "", "can_resume": False,
        })
    return sorted(runs, key=lambda run: -(run["started_at"] or 0))


def detail(kind: str, run_id: str) -> dict[str, Any]:
    """Everything the run's page shows: progress, standings per stage, recent games, report and log."""
    folder = _folder(kind, run_id)
    if not (folder / "config.json").exists():
        if _launched(kind, run_id) is None:
            raise RunError("There is no run with that name.")
        entry = next(run for run in list_runs(kind) if run["id"] == run_id)
        return {**entry, "standings": [], "recent": [], "report": None, "settings": {}, "output": _log(kind, run_id)}
    config = _config(folder) or {}
    finished, meta = _games(folder)
    in_order = list(finished.values())
    stages = []
    if kind == "tournament":
        stages.append({"title": "Standings", "rows": standings(in_order, elo_ratings(in_order))})
    else:
        first = [result for key, result in finished.items() if key.startswith("1/")]
        final = [result for key, result in finished.items() if key.startswith("2/")]
        if first:
            stages.append({"title": "Stage 1: everyone", "rows": standings(first, elo_ratings(first))})
        if final:
            both = [result for key, result in finished.items() if key.startswith(("1/", "2/"))]
            stages.append({"title": "Stage 2: the final (ratings after both stages)",
                           "rows": standings(final, elo_ratings(both))})
    recent = [
        {"first": result.first, "second": result.second, "winner": result.winner, "reason": result.reason,
         "turns": result.turns, "seconds": result.seconds, "finished_at": meta[key].get("finished_at"),
         "stage": int(key.split("/")[0]) if kind == "experiment" else None, "error": result.error}
        for key, result in list(finished.items())[-RECENT_GAMES:][::-1]
    ]
    try:
        report = (folder / "report.txt").read_text()
    except OSError:
        report = None
    keep = ("seed", "openings", "random_openings", "move_timeout", "depth", "finalists", "final_openings", "samples")
    settings = {key: config[key] for key in keep if key in config}
    return {
        **summary(kind, folder),
        "standings": stages,
        "recent": recent,
        "report": report,
        "settings": settings,
        "output": _log(kind, run_id),
    }


def _log(kind: str, run_id: str) -> str | None:
    entry = _launched(kind, run_id)
    if entry is None:
        return None
    try:
        lines = Path(entry["log"]).read_text(errors="replace").splitlines()
    except OSError:
        return None
    return "\n".join(lines[-LOG_LINES:])


# ------------------------------------------------------------------ starting


def _integer(body: dict[str, Any], key: str, low: int, high: int, default: int | None = None) -> int | None:
    value = body.get(key, default)
    if value is None or value == "":
        return default
    if type(value) is not int or not low <= value <= high:
        raise RunError(f"{key.replace('_', ' ')} must be a whole number from {low} to {high}.")
    return value


def _flag(body: dict[str, Any], key: str, default: bool) -> bool:
    value = body.get(key, default)
    if type(value) is not bool:
        raise RunError(f"{key} must be true or false.")
    return value


def _jobs(body: dict[str, Any]) -> int:
    return _integer(body, "jobs", 1, max(1, os.cpu_count() or 1), default_jobs())


def default_jobs() -> int:
    return max(1, (os.cpu_count() or 2) - 1)


def _environment() -> dict[str, str]:
    """The folders this server uses, so the run uses the same ones."""
    return {
        **os.environ,
        "LASERCHESS_ENGINES_DIR": str(saved_engines.ENGINES_DIR),
        "LASERCHESS_BOARDS_DIR": str(saved_boards.BOARDS_DIR),
        "LASERCHESS_TOURNAMENTS_DIR": str(tournament.TOURNAMENTS_DIR),
        "LASERCHESS_EXPERIMENTS_DIR": str(experiment.EXPERIMENTS_DIR),
        "PYTHONUNBUFFERED": "1",  # so the log shows progress as it happens
    }


def _launch(kind: str, run_id: str, name: str, arguments: list[str], options: dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log = LOGS_DIR / f"{kind}-{run_id}.log"
    module = "laserchess.tournament" if kind == "tournament" else "laserchess.experiment"
    with LAUNCH_LOCK:
        running = LAUNCHED.get((kind, run_id))
        if running is not None and running["process"].poll() is None:
            raise RunConflict(f"{name!r} is already being started.")
        with log.open("a") as output:
            output.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}: python3 -m {module} "
                         f"{subprocess.list2cmdline(arguments)}\n")
            output.flush()
            process = subprocess.Popen(
                [sys.executable, "-m", module, *arguments],
                cwd=PROJECT_DIR, env=_environment(), stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # not stopped by Ctrl+C in the server's terminal
            )
        LAUNCHED[(kind, run_id)] = {"process": process, "log": str(log), "options": options, "name": name,
                                     "started_at": time.time(), "exit_code": None}


def start_tournament(body: dict[str, Any], server_url: str | None) -> dict[str, Any]:
    names = body.get("engines")
    if not isinstance(names, list) or len(names) < 2 or not all(isinstance(name, str) for name in names):
        raise RunError("Choose at least two engines.")
    if len(set(names)) != len(names):
        raise RunError("Choose each engine only once.")
    for name in names:
        record = saved_engines.get(name)  # raises if there is none
        if "error" in record:
            raise RunError(f"The saved engine {name} cannot be used: {record['error']}")
    board = body.get("board") or None
    if board is not None:
        if not isinstance(board, str) or (board not in SETUPS and saved_boards.get_board(board) is None):
            raise RunError("Choose one of the boards.")
    run = body.get("name") or time.strftime("Tournament %Y-%m-%d %H:%M:%S")
    if not isinstance(run, str) or not run.strip() or len(run) > 100 or run.startswith("-"):
        raise RunError("The name must be text of at most 100 characters.")
    run = run.strip()
    run_id = tournament.folder_name(run)
    if (base_dir("tournament") / run_id).exists() or ("tournament", run_id) in LAUNCHED:
        raise RunConflict(f"A tournament named {run!r} exists already. Choose another name.")
    openings = _integer(body, "openings", 1, 1000, 10)
    random_openings = _integer(body, "random_openings", 0, 20, 2)
    quiet_limit = _integer(body, "quiet_limit", 1, 10_000)
    move_timeout = _integer(body, "move_timeout", 1, 3600)
    seed = _integer(body, "seed", 0, 2**32 - 1)
    jobs = _jobs(body)
    submit = _flag(body, "submit", True)
    arguments = ["--engine", *names, "--openings", str(openings), "--random-openings", str(random_openings),
                 "--jobs", str(jobs), "--run", run]
    if board:
        arguments += ["--setup", board]
    for flag, value in (("--quiet-limit", quiet_limit), ("--move-timeout", move_timeout), ("--seed", seed)):
        if value is not None:
            arguments += [flag, str(value)]
    if not submit:
        arguments.append("--no-submit")
    elif server_url:
        arguments += ["--server", server_url]
    _launch("tournament", run_id, run, arguments, {"jobs": jobs, "submit": submit})
    return {"id": run_id, "name": run}


def _setup_name(config: dict[str, Any]) -> str | None:
    """The built-in board an experiment was played on, for --setup (None: the default board)."""
    setup = config.get("setup")
    if setup is None or setup == default_setup():
        return None
    for name in SETUPS:
        if get_setup(name) == setup:
            return name
    raise RunError("This experiment's board is not a built-in board any more, so it cannot be resumed here.")


def _experiment_arguments(name: str, sizes: dict[str, int], seed: int, setup: str | None, jobs: int,
                          submit: bool, server_url: str | None, quick: bool) -> list[str]:
    arguments = ["--jobs", str(jobs), "--seed", str(seed)]
    if quick:
        arguments.append("--quick")
    else:
        arguments += ["--name", name]
        for key, value in sizes.items():
            arguments += [f"--{key.replace('_', '-')}", str(value)]
    if setup:
        arguments += ["--setup", setup]
    if not submit:
        arguments.append("--no-submit")
    elif server_url and not quick:
        arguments += ["--server", server_url]
    return arguments


def start_experiment(body: dict[str, Any], server_url: str | None) -> dict[str, Any]:
    quick = _flag(body, "quick", False)
    # A quick run wipes its folder first, so it always uses its own.
    name = "quick" if quick else body.get("name") or "main"
    if not isinstance(name, str) or not EXPERIMENT_NAME.fullmatch(name):
        raise RunError("The name may use up to 60 letters, digits and . _ -")
    if not quick and (name == "quick" or (base_dir("experiment") / name).exists()):
        raise RunConflict(f"An experiment named {name!r} exists already. Resume it from its page, or choose another name.")
    preset = experiment.QUICK if quick else experiment.FULL
    limits = {"depth": 8, "openings": 100, "finalists": 40, "final_openings": 1000, "samples": 100}
    sizes = {key: _integer(body, key, 1, limits[key], preset[key]) for key in experiment.FULL}
    if sizes["finalists"] < 2:
        raise RunError("finalists must be at least 2.")
    setup = body.get("board") or None
    if setup is not None and setup not in SETUPS:
        raise RunError("Experiments use a built-in board.")
    seed = _integer(body, "seed", 0, 2**32 - 1, 1)
    jobs = _jobs(body)
    submit = _flag(body, "submit", True) and not quick
    arguments = _experiment_arguments(name, sizes, seed, setup, jobs, submit, server_url, quick)
    _launch("experiment", name, name, arguments, {"jobs": jobs, "submit": submit})
    return {"id": name, "name": name}


def resume_experiment(run_id: str, body: dict[str, Any], server_url: str | None) -> dict[str, Any]:
    folder = _folder("experiment", run_id)
    config = _config(folder)
    if config is None:
        raise RunError("There is no experiment with that name.")
    state = summary("experiment", folder)["status"]
    if state in ("running", "starting"):
        raise RunConflict("This experiment is already running.")
    if state == "finished":
        raise RunConflict("This experiment is finished.")
    if run_id == "quick":
        raise RunConflict("A quick run starts afresh every time; start a new one instead.")
    before = (_launched("experiment", run_id) or {}).get("options", {})
    jobs = _integer(body, "jobs", 1, max(1, os.cpu_count() or 1), before.get("jobs", default_jobs()))
    submit = _flag(body, "submit", before.get("submit", True))
    sizes = {key: config[key] for key in experiment.FULL}
    arguments = _experiment_arguments(run_id, sizes, config["seed"], _setup_name(config), jobs, submit,
                                      server_url, quick=False)
    _launch("experiment", run_id, run_id, arguments, {"jobs": jobs, "submit": submit})
    return {"id": run_id, "name": run_id}


def stop(kind: str, run_id: str) -> None:
    """Ask a running run to stop. It keeps the games it finished."""
    folder = _folder(kind, run_id)
    held = running_pid(folder) if folder.exists() else False
    entry = _launched(kind, run_id)
    # The process named in the lock; else the one started here (it may not have taken the lock yet).
    target = held if type(held) is int else None
    if target is None and entry and entry["exit_code"] is None:
        target = entry["process"].pid
    if target is None:
        raise RunConflict("This run is not running.")
    try:
        os.kill(target, signal.SIGTERM)
    except ProcessLookupError:
        raise RunConflict("This run is not running.") from None


def options(kind: str) -> dict[str, Any]:
    """What the page needs to offer a new run."""
    _check_kind(kind)
    result: dict[str, Any] = {"jobs": default_jobs(), "processors": os.cpu_count() or 1}
    if kind == "experiment":
        result.update({"full": experiment.FULL, "quick": experiment.QUICK, "fixed_entrants": FIXED_ENTRANTS,
                       "boards": list(SETUPS), "default_board": None})
    return result
