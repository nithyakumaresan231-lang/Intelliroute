"""Shared API response and error schemas for OpenAPI documentation."""

from typing import Any

from pydantic import BaseModel


class ErrorDetailSchema(BaseModel):
    """Standardized error detail payload."""

    code: str
    message: str
    request_id: str | None = None
    details: Any = None


class ErrorResponseSchema(BaseModel):
    """Standardized error response envelope."""

    error: ErrorDetailSchema
