"""Schemas for model-supplied tool arguments. They are untrusted input."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, ValidationError

MAX_ID = 2**31 - 1
_LEVELS = {"fresher": "entry", "entry-level": "entry", "entry level": "entry", "junior": "entry",
           "intern": "internship", "mid-level": "mid"}


def _blank_to_none(value):
    if isinstance(value, str):
        value = value.replace("\x00", "").strip()
        return value or None
    return value


def _work_mode(value):
    value = _blank_to_none(value)
    if isinstance(value, str):
        value = value.lower()
        return "on-site" if value in {"onsite", "on site"} else value
    return value


def _level(value):
    value = _blank_to_none(value)
    if isinstance(value, str):
        return _LEVELS.get(value.lower(), value.lower())
    return value


def _skills(value):
    if value is None or value == "":
        return []
    return [part.strip() for part in value.split(",") if part.strip()] if isinstance(value, str) else value


def _limit(value):
    if value is None or value == "":
        return 4
    try:
        return max(1, min(int(value), 5))
    except (TypeError, ValueError, OverflowError):
        return value  # let validation report it


Text = Annotated[Annotated[str, Field(max_length=200)] | None, BeforeValidator(_blank_to_none)]
Limit = Annotated[int, BeforeValidator(_limit)]
JobId = Annotated[int, Field(ge=1, le=MAX_ID)]


class SearchArgs(BaseModel):
    query: Annotated[str, BeforeValidator(lambda v: _blank_to_none(v) or ""), Field(max_length=500)] = ""
    skills: Annotated[list[Annotated[str, Field(max_length=100)]], BeforeValidator(_skills), Field(max_length=20)] = []
    location: Text = None
    work_mode: Annotated[Literal["remote", "hybrid", "on-site", "unknown"] | None, BeforeValidator(_work_mode)] = None
    experience_level: Annotated[Literal["internship", "entry", "mid", "senior"] | None, BeforeValidator(_level)] = None
    limit: Limit = 4


class RecommendArgs(BaseModel):
    limit: Limit = 4


class CompareArgs(BaseModel):
    job_ids: list[JobId] = Field(min_length=1, max_length=3)


class NoArgs(BaseModel):
    pass


class SaveArgs(BaseModel):
    job_id: JobId


MODELS = {"search_jobs": SearchArgs, "get_recommendations": RecommendArgs, "compare_jobs": CompareArgs,
          "list_saved_jobs": NoArgs, "save_job": SaveArgs}


def parse_arguments(name: str, arguments) -> tuple[BaseModel | None, str | None]:
    try:
        return MODELS[name].model_validate({} if arguments is None else arguments), None
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()[:3])
        return None, f"Invalid arguments: {detail}"
