"""The one form every error leaves the API in: a code for programs and a sentence for a person.

    {"error": {"code": "not_found", "message": "Not found."}}

An unexpected failure answers with a fixed sentence; what went wrong is logged,
never returned, because an exception's text can hold anything.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def not_found() -> ApiError:
    """Also the answer for a workspace the caller is not in, so that it cannot be told from one that is not there."""
    return ApiError(404, "not_found", "Not found.")


def path_number(text: str, least: int = 1) -> int | None:
    """A whole number from a path, or None for anything that is not one a record could have.

    ASCII digits only: `str.isdigit` is also true of characters such as "²", which `int` refuses.
    """
    if not (text.isascii() and text.isdigit() and len(text) < 9):
        return None
    return int(text) if int(text) >= least else None


def not_signed_in() -> ApiError:
    return ApiError(401, "not_signed_in", "Sign in to continue.")


def _body(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


_BY_STATUS = {
    404: ("not_found", "Not found."),
    405: ("method_not_allowed", "That is not something this address does."),
}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, error: ApiError) -> JSONResponse:
        return _body(error.status, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_request: Request, _error: RequestValidationError) -> JSONResponse:
        # What was wrong is not echoed: it would repeat what was sent, a password included.
        return _body(422, "invalid_request", "The request is not in the form this address expects.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, error: StarletteHTTPException) -> JSONResponse:
        code, message = _BY_STATUS.get(error.status_code, ("error", "The request could not be handled."))
        return _body(error.status_code, code, message)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        log.error("Unexpected failure on %s %s", request.method, request.url.path, exc_info=error)
        return _body(500, "internal_error", "Something went wrong on our side.")
