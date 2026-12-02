"""File: app/core/logging.py

Console logging and the ``@traced`` decorator (D-17).

Juan's rule: every function prints its file, its function name and what it does. Decorating a function
with ``@traced("what it does")`` logs ``[app/x.py] func_name: what it does`` on every call, for both sync
and async functions. Small helpers called in tight loops use ``level=logging.DEBUG`` so the console stays
readable at the default INFO level.
"""
from __future__ import annotations

import functools
import inspect
import logging
import sys
from pathlib import Path
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOGGER_NAME = "rqa"
_FORMAT = "%(asctime)s %(levelname)-5s %(message)s"


def _relative_file(func: Callable[..., Any]) -> str:
    """Return the project-relative path of the file that defines ``func`` (used in trace lines)."""
    path = Path(inspect.getsourcefile(func) or func.__code__.co_filename).resolve()
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.name


def get_logger() -> logging.Logger:
    """Return the service logger (``rqa``)."""
    return logging.getLogger(LOGGER_NAME)


def setup_logging(level: str = "INFO") -> None:
    """Configure the ``rqa`` logger to print to the console at ``level``; safe to call more than once."""
    logger = get_logger()
    logger.setLevel(level.upper())
    if not any(getattr(h, "_rqa", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(_FORMAT))
        handler._rqa = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    logger.propagate = False
    logger.info("[app/core/logging.py] setup_logging: console logging ready at level %s", level.upper())


def _copy_resolved_signature(func: Callable[..., Any], wrapper: Callable[..., Any]) -> None:
    """Give the wrapper ``func``'s signature with string annotations resolved in ``func``'s module.

    Needed because FastAPI reads annotations from the wrapper, whose globals are this module's, so
    postponed annotations (``from __future__ import annotations``) would not resolve otherwise.
    """
    try:
        wrapper.__signature__ = inspect.signature(func, eval_str=True)  # type: ignore[attr-defined]
    except (NameError, TypeError, ValueError):
        pass


def traced(what: str, level: int = logging.INFO) -> Callable[[F], F]:
    """Decorator factory: log ``[file] function: what`` every time the decorated function runs."""

    def decorator(func: F) -> F:
        """Wrap ``func`` so each call is announced on the console."""
        location = _relative_file(func)
        name = func.__qualname__
        logger = get_logger()

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                """Async variant: log, then await the wrapped coroutine."""
                logger.log(level, "[%s] %s: %s", location, name, what)
                return await func(*args, **kwargs)

            async_wrapper.__traced__ = what  # type: ignore[attr-defined]
            _copy_resolved_signature(func, async_wrapper)
            return async_wrapper  # type: ignore[return-value]

        if inspect.isgeneratorfunction(func):

            @functools.wraps(func)
            def gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                """Generator variant (e.g. FastAPI yield dependencies): log, then delegate."""
                logger.log(level, "[%s] %s: %s", location, name, what)
                return (yield from func(*args, **kwargs))

            gen_wrapper.__traced__ = what  # type: ignore[attr-defined]
            _copy_resolved_signature(func, gen_wrapper)
            return gen_wrapper  # type: ignore[return-value]

        if inspect.isasyncgenfunction(func):

            @functools.wraps(func)
            async def agen_wrapper(*args: Any, **kwargs: Any) -> Any:
                """Async generator variant (e.g. lifespan): log, then re-yield every item."""
                logger.log(level, "[%s] %s: %s", location, name, what)
                async for item in func(*args, **kwargs):
                    yield item

            agen_wrapper.__traced__ = what  # type: ignore[attr-defined]
            _copy_resolved_signature(func, agen_wrapper)
            return agen_wrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            """Sync variant: log, then call the wrapped function."""
            logger.log(level, "[%s] %s: %s", location, name, what)
            return func(*args, **kwargs)

        wrapper.__traced__ = what  # type: ignore[attr-defined]
        _copy_resolved_signature(func, wrapper)
        return wrapper  # type: ignore[return-value]

    return decorator
