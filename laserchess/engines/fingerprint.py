"""Fingerprints of engine and evaluator code, so different versions are ranked apart.

A fingerprint covers the source of a class or function (ignoring comments,
docstrings and spacing), the functions, classes and constants it uses from its
own module, and the values a closure captured. Helpers imported from other
modules are not covered.

Sources are cached on first use, because a file edited while a process runs
must not change the identity of the code that process is running.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import io
import json
import sys
import textwrap
import tokenize
from types import CodeType
from typing import Any

_SOURCES: dict[Any, str] = {}


def fingerprint(*objects: Any) -> str:
    """An eight-character digest of the given classes and functions."""
    parts = [_describe(item, set()) for item in objects]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:8]


def _normalise(source: str) -> str:
    skipped = {tokenize.COMMENT, tokenize.NL, tokenize.ENDMARKER}
    try:
        tokens = [
            token
            for token in tokenize.generate_tokens(io.StringIO(textwrap.dedent(source)).readline)
            if token.type not in skipped
        ]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return source.strip()  # a fragment, such as a lambda inside a larger expression
    kept = []
    for index, token in enumerate(tokens):
        starts = index == 0 or tokens[index - 1].type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)
        ends = index + 1 < len(tokens) and tokens[index + 1].type == tokenize.NEWLINE
        if token.type == tokenize.STRING and starts and ends:
            continue  # a docstring
        if token.type == tokenize.NEWLINE:
            if kept and kept[-1] not in ("\n", "\x01"):
                kept.append("\n")
        elif token.type == tokenize.INDENT:
            kept.append("\x01")
        elif token.type == tokenize.DEDENT:
            kept.append("\x02")
        else:
            kept.append(token.string)
    return "".join(kept)


def _source(item: Any, key: Any) -> str:
    if key not in _SOURCES:
        try:
            _SOURCES[key] = _normalise(inspect.getsource(item))
        except Exception:  # defined interactively or generated: fall back to the bytecode
            code = getattr(item, "__code__", None)
            _SOURCES[key] = code.co_code.hex() if code else getattr(item, "__qualname__", type(item).__name__)
    return _SOURCES[key]


def _names(code: CodeType) -> set[str]:
    names = set(code.co_names)
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            names |= _names(constant)
    return names


def _constant(value: Any) -> bool:
    if isinstance(value, tuple):
        return all(_constant(item) for item in value)
    return value is None or isinstance(value, (bool, int, float, str))


def _dependencies(code_names: set[str], namespace: dict[str, Any], module: str, seen: set[int]) -> dict[str, Any]:
    found = {}
    for name in sorted(code_names):
        if name.startswith("__") or name not in namespace:
            continue
        value = namespace[name]
        if (inspect.isfunction(value) or inspect.isclass(value)) and value.__module__ == module:
            found[name] = _describe(value, seen)
        elif _constant(value):
            found[name] = repr(value)
    return found


def _describe(item: Any, seen: set[int]) -> Any:
    if id(item) in seen:
        return "seen"
    seen.add(id(item))
    if isinstance(item, functools.partial):
        return [_describe(item.func, seen), repr([arg for arg in item.args if _constant(arg)]),
                repr(sorted((key, value) for key, value in item.keywords.items() if _constant(value)))]
    if inspect.ismethod(item):
        return _describe(item.__func__, seen)
    if inspect.isfunction(item):
        code = item.__code__
        parts: list[Any] = [_source(item, (code.co_filename, code))]
        if item.__name__ == "<lambda>":  # several can share one source line
            parts.append(repr([value for value in code.co_consts if _constant(value)]))
            parts.append(sorted(code.co_names))
        if item.__defaults__:
            parts.append(repr([value for value in item.__defaults__ if _constant(value)]))
        for name, cell in zip(code.co_freevars, item.__closure__ or ()):
            try:
                value = cell.cell_contents
            except ValueError:
                continue
            if inspect.isfunction(value):
                parts.append([name, _describe(value, seen)])
            elif name != "__class__":
                try:
                    parts.append([name, json.dumps(value, sort_keys=True)])
                except (TypeError, ValueError):
                    pass
        parts.append(_dependencies(_names(code), item.__globals__, item.__module__, seen))
        return parts
    if inspect.isclass(item):
        names: set[str] = set()
        for name, member in vars(item).items():
            if "annotate" in name:
                continue
            if isinstance(member, (classmethod, staticmethod)):
                member = member.__func__
            elif isinstance(member, property):
                member = member.fget
            if inspect.isfunction(member) and member.__module__ == item.__module__:
                names |= _names(member.__code__)
        module = sys.modules.get(item.__module__)
        namespace = vars(module) if module else {}
        return [_source(item, item), _dependencies(names, namespace, item.__module__, seen)]
    if callable(item):
        return _describe(type(item), seen)
    return repr(type(item))
