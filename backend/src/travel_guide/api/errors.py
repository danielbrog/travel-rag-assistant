"""Every error the API returns: {code, message} with fixed text (ADR 0015).

Never the question and never an exception's own message (SDK and database errors can quote the
request). Logs get the error code and the exception's class name only (ADR 0009).
"""

import logging

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from travel_guide.answer import ClaudeFailed, ClaudeUnavailable
from travel_guide.aws import ParameterUnavailable
from travel_guide.retrieve import InvalidRequest, RetrievalError

logger = logging.getLogger("travel_guide.api")


class ApiError(Exception):
    """An error raised on purpose, with its status, code and message."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


_DB_DOWN = (503, "database_unavailable", "The guide is unavailable. Please try later.")

# Exceptions from the layers below, mapped by class (subclasses included).
KNOWN: dict[type[Exception], tuple[int, str, str]] = {
    InvalidRequest: (422, "invalid_request", "The request is not valid."),
    RetrievalError: (503, "not_ready", "The guide isn't ready. Please try again later."),
    psycopg.Error: _DB_DOWN,
    ParameterUnavailable: _DB_DOWN,  # the Neon URL couldn't be read from SSM
    ClaudeUnavailable: (503, "upstream_unavailable", "Answers are unavailable. Please try later."),
    ClaudeFailed: (500, "server_error", "Something went wrong on our side."),
}
_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


def error_response(status: int, code: str, message: str, headers=None) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status_code=status, headers=headers)


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status, exc.code, exc.message)


async def _known(request: Request, exc: Exception) -> JSONResponse:
    kind = next(k for k in type(exc).__mro__ if k in KNOWN)
    status, code, message = KNOWN[kind]
    # The cause's class too (a timeout reads apart from an overload); class names only.
    cause = f" from {type(exc.__cause__).__name__}" if exc.__cause__ is not None else ""
    logger.warning("%s %s: %s%s", request.url.path, code, type(exc).__name__, cause)
    return error_response(status, code, message)


async def _invalid_body(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's default body echoes the input (the question). Field names and pydantic's own
    # messages don't, so the message says what to fix without repeating what was sent.
    errors = exc.errors()
    where = [".".join(str(p) for p in e["loc"][1:]) or "body" for e in errors]
    problems = "; ".join(f"{w}: {e['msg']}" for w, e in zip(where, errors, strict=True))
    return error_response(422, "invalid_request", problems[:500] or "The request is not valid.")


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    message = code.replace("_", " ").capitalize() + "."
    return error_response(exc.status_code, code, message, headers=exc.headers)  # keeps Allow


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _invalid_body)
    app.add_exception_handler(HTTPException, _http_error)
    for kind in KNOWN:
        app.add_exception_handler(kind, _known)

    @app.middleware("http")
    async def unhandled(request: Request, call_next):
        # Catches what no handler above took, without re-raising: Starlette's own last-resort
        # handler logs a traceback with the exception's message, which could hold input.
        try:
            return await call_next(request)
        except Exception as exc:
            logger.error("%s server_error: %s", request.url.path, type(exc).__name__)
            return error_response(500, "server_error", "Something went wrong on our side.")
