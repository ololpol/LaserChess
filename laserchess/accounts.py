"""Player accounts: registering, logging in and recognising who is logged in.

Passwords are stored as salted scrypt hashes. A login is a random token that
the browser tab keeps and sends in the Authorization header; only a hash of it
is stored, so the database alone cannot be used to log in. Accounts live in the
same database as the games (see ``GameStore``).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import Any

from .engine import GameError
from .game_store import GameStore

NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]{3,30}")
MIN_PASSWORD = 8
MAX_PASSWORD = 200
LOGIN_DAYS = 30
ID_PREFIX = "account:"  # how accounts are told apart from engines in matches
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


class AccountError(GameError):
    """A request about an account cannot be granted."""


class LoginFailed(AccountError):
    """Wrong name or password."""


def account_key(name: str) -> str:
    """Names are unique whatever their capitals: Alice and alice are one account."""
    return name.lower()


def participant_id(name: str) -> str:
    return ID_PREFIX + account_key(name)


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)


def _check_password(password: Any) -> str:
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"The password must have {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    return password


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register(store: GameStore, name: Any, password: Any) -> dict[str, str]:
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise AccountError("The name must have 3 to 30 letters, digits, - or _.")
    _check_password(password)
    salt = secrets.token_bytes(16)
    stored = f"scrypt${salt.hex()}${_hash(password, salt).hex()}"
    if not store.add_account(account_key(name), name, stored, time.time()):
        raise AccountError(f"The name {name!r} is taken.")
    return {"name": name}


def authenticate(store: GameStore, name: Any, password: Any) -> dict[str, str]:
    """The account, if the password is right."""
    record = store.account(account_key(name)) if isinstance(name, str) and len(name) <= 30 else None
    if not isinstance(password, str) or len(password) > MAX_PASSWORD:
        password = ""
    if record is None:
        _hash(password, b"0" * 16)  # take as long as a real check, so names cannot be probed by timing
        raise LoginFailed("Wrong name or password.")
    _, salt, digest = record["password"].split("$")
    if not hmac.compare_digest(_hash(password, bytes.fromhex(salt)).hex(), digest):
        raise LoginFailed("Wrong name or password.")
    return {"name": record["name"]}


def start_login(store: GameStore, name: str) -> tuple[str, int]:
    """A new login token for an account, and how many seconds it lasts."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    lifetime = LOGIN_DAYS * 86_400
    store.add_login(_token_hash(token), account_key(name), now + lifetime, now)
    return token, lifetime


def logged_in(store: GameStore, token: str | None) -> dict[str, str] | None:
    """The account a login token belongs to, if it is still valid."""
    if not token or len(token) > 100:
        return None
    key = store.login(_token_hash(token), time.time())
    record = store.account(key) if key else None
    return {"name": record["name"]} if record else None


def end_login(store: GameStore, token: str | None) -> None:
    if token and len(token) <= 100:
        store.remove_login(_token_hash(token))


def find(store: GameStore, name: str) -> dict[str, str] | None:
    record = store.account(account_key(name))
    return {"name": record["name"]} if record else None
