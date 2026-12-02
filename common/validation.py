"""
Request validation with the same pydantic schemas as the FastAPI app, so a wrong request gets the
same 422 answer. (DRF serializers word their errors differently.)
"""
import json
from typing import TypeVar

from pydantic import BaseModel, ValidationError
from rest_framework.exceptions import UnsupportedMediaType

from common.exceptions import ApiError

T = TypeVar("T", bound=BaseModel)


def _is_json(content_type: str) -> bool:
    subtype = content_type.split(";")[0].strip().lower().partition("/")[2]
    return subtype == "json" or subtype.endswith("+json")


def missing(*loc) -> dict:
    return {"type": "missing", "loc": list(loc), "msg": "Field required", "input": None}


def _validate(schema: type[T], data, where: str) -> T:
    try:
        return schema.model_validate(data, from_attributes=True)  # as FastAPI does
    except ValidationError as e:
        errors = []
        for err in e.errors(include_url=False):
            err["loc"] = [where, *err["loc"]]
            if isinstance(err.get("ctx", {}).get("error"), Exception):
                err["ctx"] = {**err["ctx"], "error": {}}
            if where != "body" and err["type"] == "missing":
                err["input"] = None
            errors.append(err)
        raise ApiError(422, errors)


def parse_json(request):
    """The JSON body as it is"""
    raw = request._request.body
    if not raw:
        raise ApiError(422, [missing("body")])
    data = raw.decode("utf-8", "replace")
    if not _is_json(request.META.get("CONTENT_TYPE", "")):
        return data
    try:
        return json.loads(data)
    except json.JSONDecodeError as e:
        raise ApiError(422, [{
            "type": "json_invalid", "loc": ["body", e.pos], "msg": "JSON decode error",
            "input": {}, "ctx": {"error": e.msg},
        }])


def parse_body(request, schema: type[T]) -> T:
    return _validate(schema, parse_json(request), "body")


def parse_query(request, schema: type[T]) -> T:
    return _validate(schema, request.query_params.dict(), "query")


def parse_path(schema: type[T], **values) -> T:
    return _validate(schema, values, "path")


def parse_form_model(request, schema: type[T]) -> T:
    """Text fields of a form, for POST and PUT (the view needs MultiPartParser); an empty field counts as not sent"""
    try:
        fields = {k: v for k, v in request.data.items() if isinstance(v, str) and v}
    except UnsupportedMediaType:
        fields = {}
    try:
        return _validate(schema, fields, "body")
    except ApiError as e:
        for error in e.detail:
            if error["type"] == "missing":
                error["input"] = None
        raise


def parse_form(request, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    """Text fields of a multipart form; an empty field counts as not sent, as in FastAPI"""
    form = request._request.POST
    errors = [missing("body", name) for name in required if not form.get(name)]
    if errors:
        raise ApiError(422, errors)
    return {name: form.get(name) or None for name in required + optional}
