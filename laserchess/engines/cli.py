"""The command line shared by the engine files: ``python3 laserchess/engines/<file>.py``."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .. import saved_engines
from ..engine import GameError
from ..tournament import import_modules
from . import ENGINES


def _json_or_text(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def _json_object(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not valid JSON: {error}") from error
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("must be a JSON object")
    return value


def main(engine_type: str, argv: list[str] | None = None) -> int:
    """Create and save one instance of ``engine_type`` from command line arguments."""
    cls = ENGINES[engine_type]
    parser = argparse.ArgumentParser(
        prog=f"python3 -m {cls.__module__}",
        description=sys.modules[cls.__module__].__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--name", help=f"name of this instance (default: {engine_type}, {engine_type}-2...)")
    parser.add_argument("--import", dest="imports", action="append", default=[],
                        help="module name or .py file to import first (registers evaluators)")
    for option, default in cls.options.items():
        settings: dict[str, Any] = {"dest": f"option_{option}", "default": argparse.SUPPRESS}
        if isinstance(default, bool):
            settings["action"] = argparse.BooleanOptionalAction
        else:
            settings["metavar"] = option.upper()
            if isinstance(default, dict):
                settings["type"] = _json_object
            elif default is None:
                settings["type"] = _json_or_text
            else:
                settings["type"] = type(default)
        settings["help"] = f"default: {json.dumps(default)}"
        parser.add_argument(f"--{option.replace('_', '-')}", **settings)
    args = parser.parse_args(argv)
    import_modules(args.imports)
    options = {key[len("option_"):]: value for key, value in vars(args).items() if key.startswith("option_")}
    try:
        record = saved_engines.create(args.name, engine_type, options)
    except (GameError, saved_engines.EngineExists, OSError) as error:
        print(f"Not created: {error}", file=sys.stderr)
        return 1
    print(f"Created engine {record['name']!r} in {saved_engines.path_for(record['name'])}")
    return 0
