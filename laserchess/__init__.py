"""Configurable Laser Chess engine and HTTP API."""

from .engine import Game, GameError, default_setup

__all__ = ["Game", "GameError", "default_setup"]
