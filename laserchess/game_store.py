"""Durable storage for games, so that they survive a server restart, and for match results.

A game is stored as its starting position and the actions played since, in an
SQLite database. Each change is one transaction that appends or removes only
the moves that changed, so saving costs the same at move 5 and at move 5000.

The process that opens a database file keeps it locked until it exits. Two
servers writing to the same games would otherwise overwrite each other's moves.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from . import elo

LOG = logging.getLogger("laserchess.game_store")
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "saved_games" / "games.sqlite3"
MEMORY = ":memory:"
FORMAT = 1

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS games (id TEXT PRIMARY KEY, updated REAL NOT NULL, "
    "summary TEXT NOT NULL, document TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS moves (game_id TEXT NOT NULL, ply INTEGER NOT NULL, "
    "record TEXT NOT NULL, PRIMARY KEY (game_id, ply))",
    # Added later. Older versions ignore these tables, so the format number is unchanged.
    "CREATE TABLE IF NOT EXISTS matches (id TEXT PRIMARY KEY, played REAL NOT NULL, record TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS participants (id TEXT PRIMARY KEY, record TEXT NOT NULL)",
    # Player accounts, and who is logged in where (by a hash of the login's token).
    "CREATE TABLE IF NOT EXISTS accounts (key TEXT PRIMARY KEY, name TEXT NOT NULL, "
    "password TEXT NOT NULL, created REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS logins (token TEXT PRIMARY KEY, account TEXT NOT NULL, expires REAL NOT NULL)",
    # Each participant's Elo rating, updated as matches are recorded (see elo.py).
    "CREATE TABLE IF NOT EXISTS ratings (id TEXT PRIMARY KEY, rating REAL NOT NULL, games INTEGER NOT NULL)",
    f"PRAGMA user_version = {FORMAT}",
)


class StoreError(Exception):
    """Games cannot be saved or loaded."""


class StoreBusy(StoreError):
    """Another process has the database open."""


class GameStore:
    def __init__(self, path: Path | str = MEMORY):
        self.path = path
        self._lock = RLock()
        self._match_changes = 0
        self._account_changes = 0
        self._session = uuid4().hex[:8]
        self._owner_file = None if path == MEMORY else Path(path).with_name("server.json")
        try:
            if path != MEMORY:
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(path), timeout=1.0, isolation_level=None, check_same_thread=False)
        except (OSError, sqlite3.Error) as error:
            raise StoreError(f"Cannot open the saved games at {path}: {error}") from error
        try:
            self._prepare()
        except sqlite3.OperationalError as error:
            self._db.close()
            if "locked" in str(error):
                raise StoreBusy(self._busy_message()) from error
            raise StoreError(f"Cannot open the saved games at {path}: {error}") from error
        except sqlite3.Error as error:
            self._db.close()
            raise StoreError(
                f"The saved games at {path} cannot be read ({error}). "
                "The file was left as it is; move it aside to start without it."
            ) from error
        except StoreError:
            self._db.close()
            raise

    def _prepare(self) -> None:
        db = self._db
        # Must come before anything touches the file: the lock is then held until exit, even kill -9.
        db.execute("PRAGMA locking_mode = EXCLUSIVE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > FORMAT:
            raise StoreError(f"{self.path} was written by a newer version of Laser Chess.")
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = FULL")
        db.execute("BEGIN EXCLUSIVE")
        had_ratings = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ratings'").fetchone()
        for statement in SCHEMA:
            db.execute(statement)
        if not had_ratings:
            self._replay_ratings()  # matches recorded before ratings were stored
        db.execute("COMMIT")

    def _busy_message(self) -> str:
        message = f"Another Laser Chess server is already using the saved games in {Path(self.path).parent}"
        try:
            owner = json.loads(self._owner_file.read_text())
            pid, url = owner["pid"], owner["url"]
        except (OSError, ValueError, KeyError, TypeError):
            return f"{message}. Stop it first."
        return (
            f"{message}: process {pid}, at {url}. Use that one, or stop it first. "
            "If it was suspended with Ctrl+Z, type fg in its terminal and then press Ctrl+C."
        )

    def announce(self, url: str) -> None:
        """Note who holds the lock, for the message a second server shows."""
        if self._owner_file is None:
            return
        try:
            self._owner_file.write_text(json.dumps({"pid": os.getpid(), "url": url}))
        except OSError:
            LOG.warning("Could not write %s", self._owner_file)

    def save(
        self,
        game_id: str,
        updated: float,
        summary: dict[str, Any],
        document: dict[str, Any],
        new_moves: list[dict[str, Any]],
        kept_moves: int,
        match: dict[str, Any] | None = None,
    ) -> None:
        """Atomically store a game whose first ``kept_moves`` moves are already stored.

        A ``match`` that the game produced is stored in the same transaction.
        """
        with self._lock:
            try:
                header = (game_id, updated, json.dumps(summary), json.dumps(document))
                rows = [(game_id, kept_moves + n, json.dumps(move)) for n, move in enumerate(new_moves)]
                self._db.execute("BEGIN")
                self._db.execute("DELETE FROM moves WHERE game_id = ? AND ply >= ?", (game_id, kept_moves))
                self._db.executemany("INSERT INTO moves VALUES (?, ?, ?)", rows)
                self._db.execute("INSERT OR REPLACE INTO games VALUES (?, ?, ?, ?)", header)
                if match is not None:
                    self._insert_match(match)
                self._db.execute("COMMIT")
                if match is not None:
                    self._match_changes += 1
            except (sqlite3.Error, TypeError, ValueError) as error:
                self._rollback()
                raise StoreError(f"The game could not be saved ({error}), so the change was not made.") from error

    def _rollback(self) -> None:
        try:
            self._db.execute("ROLLBACK")
        except sqlite3.Error:
            pass  # there was no transaction, or SQLite already rolled it back

    def load(self, game_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        with self._lock:
            try:
                game_id.encode("utf-8")  # an id from a URL can be anything
                row = self._db.execute("SELECT document FROM games WHERE id = ?", (game_id,)).fetchone()
                if row is None:
                    return None
                moves = self._db.execute("SELECT record FROM moves WHERE game_id = ? ORDER BY ply", (game_id,))
                return json.loads(row[0]), [json.loads(record) for (record,) in moves]
            except UnicodeEncodeError:
                return None
            except (sqlite3.Error, ValueError, TypeError) as error:
                raise StoreError(f"The saved game could not be read ({error}).") from error

    def summaries(self) -> list[dict[str, Any]]:
        """Every stored game's summary, most recently changed first."""
        with self._lock:
            try:
                rows = self._db.execute("SELECT id, updated, summary FROM games ORDER BY updated DESC").fetchall()
            except sqlite3.Error as error:
                raise StoreError(f"The saved games could not be listed ({error}).") from error
        games = []
        for game_id, updated, text in rows:
            try:
                games.append({**json.loads(text), "id": game_id, "updated": updated})
            except (ValueError, TypeError):
                games.append({"id": game_id, "updated": updated, "unreadable": True})
        return games

    def delete(self, game_id: str) -> bool:
        with self._lock:
            try:
                self._db.execute("BEGIN")
                self._db.execute("DELETE FROM moves WHERE game_id = ?", (game_id,))
                found = self._db.execute("DELETE FROM games WHERE id = ?", (game_id,)).rowcount > 0
                self._db.execute("COMMIT")
                return found
            except (sqlite3.Error, ValueError) as error:
                self._rollback()
                raise StoreError(f"The game could not be deleted ({error}).") from error

    def _insert_match(self, match: dict[str, Any]) -> bool:
        sides = []
        for side in match["engines"]:
            # What an engine is gets stored once, not with each of its matches.
            if "account" in side:
                known = {"account": side["account"]}
            else:
                known = {key: side[key] for key in ("engine", "options", "version")}
            self._db.execute("INSERT OR IGNORE INTO participants VALUES (?, ?)", (side["id"], json.dumps(known)))
            sides.append({key: side[key] for key in ("id", "label", "performance")})
        record = json.dumps({**match, "engines": sides})
        added = self._db.execute(
            "INSERT OR IGNORE INTO matches VALUES (?, ?, ?)", (match["id"], match["played"], record)
        ).rowcount > 0
        if added:
            # In the same transaction, so a match and its effect on the ratings are saved together.
            ids = [side["id"] for side in match["engines"]]
            self._write_ratings(elo.updates(match, self._ratings(ids)))
        return added

    def _ratings(self, ids: list[str] | None = None) -> elo.Ratings:
        if ids is None:
            rows = self._db.execute("SELECT id, rating, games FROM ratings").fetchall()
        else:
            marks = ", ".join("?" * len(ids))
            rows = self._db.execute(f"SELECT id, rating, games FROM ratings WHERE id IN ({marks})", ids).fetchall()
        return {key: {"rating": rating, "games": games} for key, rating, games in rows}

    def _write_ratings(self, ratings: elo.Ratings) -> None:
        self._db.executemany(
            "INSERT OR REPLACE INTO ratings VALUES (?, ?, ?)",
            [(key, entry["rating"], entry["games"]) for key, entry in ratings.items()],
        )

    def _replay_ratings(self) -> tuple[int, int]:
        """Rebuild every rating from the stored matches. Call inside a transaction."""
        played = []
        for match_id, when, text in self._db.execute("SELECT id, played, record FROM matches").fetchall():
            try:
                record = json.loads(text)
            except ValueError:
                LOG.warning("Skipping an unreadable match record")
                continue
            # The columns, not the record, are what identify the match and order it.
            played.append({**record, "id": match_id, "played": when})
        ratings = elo.replay(played)
        self._db.execute("DELETE FROM ratings")
        self._write_ratings(ratings)
        return len(played), len(ratings)

    def recompute_ratings(self) -> dict[str, int]:
        """Start everyone again from the base rating and replay every stored match, oldest first."""
        with self._lock:
            try:
                self._db.execute("BEGIN")
                replayed, rated = self._replay_ratings()
                self._db.execute("COMMIT")
            except (sqlite3.Error, TypeError, ValueError, KeyError) as error:
                self._rollback()
                raise StoreError(f"The ratings could not be recomputed ({error}).") from error
            self._match_changes += 1
            return {"matches": replayed, "rated": rated}

    def ratings_of(self, ids: list[str]) -> elo.Ratings:
        """The stored ratings of these participants (those not rated yet are left out)."""
        with self._lock:
            try:
                return self._ratings(ids)
            except sqlite3.Error as error:
                raise StoreError(f"The ratings could not be read ({error}).") from error

    def load_ratings(self) -> elo.Ratings:
        with self._lock:
            try:
                return self._ratings()
            except sqlite3.Error as error:
                raise StoreError(f"The ratings could not be read ({error}).") from error

    def record_match(self, match: dict[str, Any]) -> bool:
        """Store a normalised match. Returns False if one with that id was already there."""
        with self._lock:
            try:
                self._db.execute("BEGIN")
                added = self._insert_match(match)
                self._db.execute("COMMIT")
            except (sqlite3.Error, TypeError, ValueError) as error:
                self._rollback()
                raise StoreError(f"The match could not be saved ({error}).") from error
            self._match_changes += added
            return added

    def matches_version(self) -> str:
        """Changes whenever the stored matches do, and when the server restarts."""
        return f"{self._session}-{self._match_changes}"

    def count_matches(self) -> int:
        with self._lock:
            try:
                return self._db.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
            except sqlite3.Error as error:
                raise StoreError(f"The matches could not be counted ({error}).") from error

    def load_matches(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """All matches, oldest first, and the engines that appear in them."""
        with self._lock:
            try:
                records = self._db.execute("SELECT record FROM matches ORDER BY played, rowid").fetchall()
                known = self._db.execute("SELECT id, record FROM participants").fetchall()
            except sqlite3.Error as error:
                raise StoreError(f"The matches could not be read ({error}).") from error
        matches, engines = [], {}
        for (text,) in records:
            try:
                matches.append(json.loads(text))
            except ValueError:
                LOG.warning("Skipping an unreadable match record")
        for identifier, text in known:
            try:
                engines[identifier] = json.loads(text)
            except ValueError:
                LOG.warning("Skipping an unreadable engine record")
        return matches, engines

    def delete_matches(self, ids: list[str]) -> int:
        """Delete matches. Ratings keep their effect until :meth:`recompute_ratings`."""
        with self._lock:
            try:
                self._db.execute("BEGIN")
                deleted = sum(self._db.execute("DELETE FROM matches WHERE id = ?", (key,)).rowcount for key in ids)
                self._db.execute("COMMIT")
            except (sqlite3.Error, ValueError) as error:
                self._rollback()
                raise StoreError(f"The matches could not be deleted ({error}).") from error
            self._match_changes += 1
            return deleted

    # ------------------------------------------------------------ accounts

    def _write(self, message: str, *statements: tuple[str, tuple]) -> list[int]:
        """Run statements in one transaction and return how many rows each changed."""
        with self._lock:
            try:
                self._db.execute("BEGIN")
                counts = [self._db.execute(sql, values).rowcount for sql, values in statements]
                self._db.execute("COMMIT")
                return counts
            except (sqlite3.Error, ValueError) as error:
                self._rollback()
                raise StoreError(f"{message} ({error}).") from error

    def _read(self, message: str, sql: str, values: tuple = ()) -> list[tuple]:
        with self._lock:
            try:
                return self._db.execute(sql, values).fetchall()
            except (sqlite3.Error, ValueError) as error:
                raise StoreError(f"{message} ({error}).") from error

    def add_account(self, key: str, name: str, password: str, created: float) -> bool:
        """Store a new account. Returns False if ``key`` is taken."""
        [added] = self._write(
            "The account could not be saved",
            ("INSERT OR IGNORE INTO accounts VALUES (?, ?, ?, ?)", (key, name, password, created)),
        )
        self._account_changes += added
        return added > 0

    def account(self, key: str) -> dict[str, Any] | None:
        rows = self._read("The account could not be read", "SELECT name, password FROM accounts WHERE key = ?", (key,))
        return {"key": key, "name": rows[0][0], "password": rows[0][1]} if rows else None

    def accounts(self) -> list[dict[str, str]]:
        rows = self._read("The accounts could not be listed", "SELECT key, name FROM accounts ORDER BY key")
        return [{"key": key, "name": name} for key, name in rows]

    def accounts_version(self) -> int:
        return self._account_changes

    def add_login(self, token: str, key: str, expires: float, now: float) -> None:
        self._write(
            "The login could not be saved",
            ("DELETE FROM logins WHERE expires < ?", (now,)),
            ("INSERT INTO logins VALUES (?, ?, ?)", (token, key, expires)),
        )

    def login(self, token: str, now: float) -> str | None:
        """The key of the account logged in with ``token``, if that login has not expired."""
        rows = self._read(
            "The login could not be read", "SELECT account FROM logins WHERE token = ? AND expires >= ?", (token, now)
        )
        return rows[0][0] if rows else None

    def remove_login(self, token: str) -> None:
        self._write("The logout could not be saved", ("DELETE FROM logins WHERE token = ?", (token,)))

    def close(self) -> None:
        with self._lock:
            self._db.close()
