"""Sends match results to the server, keeping them on disk while it cannot be reached.

Queued results are files in ``saved_games/pending_matches``; the server adds
them when it starts and whenever the leaderboard is loaded.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from .game_store import DEFAULT_PATH

TIMEOUT_SECONDS = 5.0
RETRY_SECONDS = 30.0  # so that a hung server does not slow every game of a tournament
QUEUE_NAME = "pending_matches"


def running_server(data_dir: Path) -> str | None:
    """The address the server last announced for this data folder."""
    try:
        url = json.loads((data_dir / "server.json").read_text())["url"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return url if isinstance(url, str) and url.startswith("http://") else None


class MatchReporter:
    def __init__(self, url: str | None = None, data_dir: Path | None = None):
        self.url = url.rstrip("/") if url else None
        self.data_dir = data_dir or DEFAULT_PATH.parent
        self.queue = self.data_dir / QUEUE_NAME
        self.sent = self.queued = self.lost = 0
        self.already = 0  # of those sent, how many the server had recorded before
        self._retry_at = 0.0
        self._problem = ""
        self._opener = build_opener(ProxyHandler({}))  # the server is local; never go through a proxy

    def submit(self, match: dict[str, Any]) -> None:
        """Deliver or queue one match. Never raises: a result must not end the experiment."""
        if time.monotonic() >= self._retry_at:
            delivered = self._send(match)
            if delivered:
                self.sent += 1
                return
            if delivered is None:  # refused as invalid, so retrying would not help
                self.lost += 1
                return
            self._retry_at = time.monotonic() + RETRY_SECONDS
        self._enqueue(match)

    def _send(self, match: dict[str, Any]) -> bool | None:
        url = self.url or running_server(self.data_dir)
        if url is None:
            self._report("no Laser Chess server is running")
            return False
        try:
            request = Request(f"{url}/matches", json.dumps(match).encode(), {"Content-Type": "application/json"})
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                reply = json.load(response)
                if "recorded" in reply:
                    self._problem = ""
                    self.already += reply["recorded"] is False
                    return True
            self._report(f"{url} is not a Laser Chess server that records matches")
        except HTTPError as error:
            with error:
                try:
                    message = json.load(error)["error"]
                except Exception:
                    message = str(error)
            if error.code == 400 and "Unknown endpoint" not in message:
                print(f"The server refused a match result: {message}", file=sys.stderr, flush=True)
                return None
            self._report(f"{url} answered {error.code} ({message})")
        except Exception as error:
            self._report(f"cannot reach {url} ({error})")
        return False

    def _report(self, problem: str) -> None:
        if not self._problem:  # once per outage
            print(
                f"Leaderboard: {problem}. Results are kept in {self.queue} "
                "and added when the server starts or the leaderboard is opened.",
                file=sys.stderr,
                flush=True,
            )
        self._problem = problem

    def _enqueue(self, match: dict[str, Any]) -> None:
        temporary = self.queue / f".{uuid4().hex}.tmp"
        try:
            self.queue.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8") as file:
                json.dump(match, file)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.queue / f"{time.time_ns()}-{uuid4().hex[:8]}.json")
            self.queued += 1
        except (OSError, TypeError, ValueError) as error:
            self.lost += 1
            print(f"A match result could not be saved: {error}", file=sys.stderr, flush=True)

    def summary(self) -> str:
        parts = [f"{self.sent} sent to the server"]
        if self.already:
            parts[0] += f" ({self.already} of them were already recorded)"
        if self.queued:
            parts.append(f"{self.queued} queued in {self.queue}")
        if self.lost:
            parts.append(f"{self.lost} NOT recorded")
        return "Leaderboard: " + ", ".join(parts)
