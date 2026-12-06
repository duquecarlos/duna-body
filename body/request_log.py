"""One log line per request to the `body.request` logger: method, the matched route's path
TEMPLATE, status code, duration in ms -- never the query string, body, headers, cookies, client
IP, user agent, or exception text (host-deploy-v1-amendment-sensitive-data rule 5). An unhandled
exception is caught here, logged by its class name and where it happened, and answered with a
plain 500 page; nothing is re-raised to uvicorn's own traceback logger.
"""
from __future__ import annotations

import logging
import time
import traceback
from pathlib import Path

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

logger = logging.getLogger("body.request")

_BODY_DIR = Path(__file__).resolve().parent  # this module's own directory IS the `body` package


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return route.path if route is not None else "-"


def _where(exc: BaseException) -> str:
    """The deepest traceback frame whose file lives inside the `body` package directory (resolved
    against this module's own location on disk, never a text match on "/body/" -- a repository
    checked out under a path that itself contains "body", such as a worktree lane, would otherwise
    match its own parent and misreport), as `body/<relative path>:<line>` with forward slashes --
    never the exception's text, a local variable, a path outside the package, or anything from the
    request (BODY-TENDENCIAS-UN-VALOR-1: the 500 line used to carry only the exception's class, so
    finding the broken line took a reproduction). "-" when no frame of the traceback is inside
    `body` (e.g. the exception was raised in a dependency)."""
    for frame in reversed(traceback.extract_tb(exc.__traceback__)):
        try:
            rel = Path(frame.filename).resolve().relative_to(_BODY_DIR)
        except ValueError:
            continue
        return f"body/{rel.as_posix()}:{frame.lineno}"
    return "-"


class RequestLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:
            template = _route_template(request)
            logger.info("%s %s 500 %s %s", request.method, template, type(exc).__name__, _where(exc))
            return PlainTextResponse("Internal Server Error", status_code=500)
        duration_ms = round((time.monotonic() - start) * 1000)
        template = _route_template(request)
        logger.info("%s %s %d %dms", request.method, template, response.status_code, duration_ms)
        return response
