"""Errors in the same JSON shape FastAPI returned: {"detail": ...}. The apps read `detail`."""
import logging

import requests
from django.core.exceptions import BadRequest, PermissionDenied, RequestDataTooBig, SuspiciousOperation
from django.db import DataError, InterfaceError, OperationalError
from django.http import Http404, UnreadablePostError
from django.http.multipartparser import MultiPartParserError
from rest_framework import exceptions
from rest_framework.response import Response

logger = logging.getLogger(__name__)

# Shown to users; the technical reason is only written to the log
SERVER_ERROR = "Something went wrong on our side. Please try again in a few minutes."
DATABASE_DOWN = "The service is not available right now. Please try again in a few minutes."
TOO_SLOW = "This request took too long. Please try again."
OUTSIDE_SERVICE_DOWN = "A service we depend on is not available right now. Please try again in a few minutes."
INVALID_VALUES = "Some of the information sent is not valid or is too long."
BAD_REQUEST = "The request could not be read. Please try again."
TOO_LARGE = "The information sent is too large."

QUERY_CANCELED = "57014"  # PostgreSQL's code when statement_timeout (config/settings.py) stops a query


class ApiError(Exception):
    """Counterpart of FastAPI's HTTPException"""

    def __init__(self, status: int, detail, headers: dict | None = None):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.headers = headers


def unauthorized(detail: str, bearer: bool = False) -> ApiError:
    return ApiError(401, detail, {"WWW-Authenticate": "Bearer"} if bearer else None)


def exception_handler(exc, context):
    if isinstance(exc, ApiError):
        return Response({"detail": exc.detail}, status=exc.status, headers=exc.headers)
    if isinstance(exc, exceptions.MethodNotAllowed):
        return Response({"detail": "Method Not Allowed"}, status=405)
    if isinstance(exc, exceptions.APIException):
        return Response({"detail": exc.detail}, status=exc.status_code)
    if isinstance(exc, (Http404, PermissionDenied)):
        return None  # Django's own answers
    status, detail = unexpected(exc)
    if status >= 500:
        logger.error("%s %s failed", context["request"].method, context["request"].path, exc_info=exc)
    return Response({"detail": detail}, status=status)


def unexpected(exc: Exception) -> tuple[int, str]:
    """Status and readable text for an error no view handled"""
    if isinstance(exc, RequestDataTooBig):
        return 413, TOO_LARGE
    if isinstance(exc, (BadRequest, SuspiciousOperation, MultiPartParserError, UnreadablePostError)):
        return 400, BAD_REQUEST
    if isinstance(exc, DataError):
        return 400, INVALID_VALUES
    if isinstance(exc, (OperationalError, InterfaceError)):
        return 503, TOO_SLOW if getattr(exc.__cause__, "pgcode", None) == QUERY_CANCELED else DATABASE_DOWN
    if isinstance(exc, requests.RequestException):
        return 503, OUTSIDE_SERVICE_DOWN
    return 500, SERVER_ERROR
