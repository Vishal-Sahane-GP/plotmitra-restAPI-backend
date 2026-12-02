"""Errors in the same JSON shape FastAPI returned: {"detail": ...}. The apps read `detail`."""
from rest_framework import exceptions
from rest_framework.response import Response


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
    return None  # unexpected: logged by Django, answered by handler500
