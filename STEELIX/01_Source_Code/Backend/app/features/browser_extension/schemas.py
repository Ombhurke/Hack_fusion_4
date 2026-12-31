"""Pydantic schemas for the stateless LokSuno browser extension endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExtensionHealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    service: str = "loksuno-browser-extension"
    zero_retention: bool = True
    server_storage: bool = False
    llm_configured: bool = False
    llm_provider: str | None = None


class ExtractedField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., min_length=1, max_length=80)
    label: str = Field(..., min_length=1, max_length=120)
    value: str = Field(..., min_length=1, max_length=1000)
    confidence: float = Field(..., ge=0.0, le=1.0)
    source_document: str = Field(..., min_length=1, max_length=255)
    sensitive: bool = False
    needs_review: bool = False


class DocumentExtractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_document: str
    document_type: str
    extraction_method: str
    zero_retention: bool = True
    stored_on_server: bool = False
    fields: list[ExtractedField] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FormFieldSchema(BaseModel):
    """Form metadata ONLY — never accepts user PII values."""

    model_config = ConfigDict(extra="forbid")

    field_id: str = Field(..., min_length=1, max_length=160)
    label: str = Field(default="", max_length=300)
    placeholder: str = Field(default="", max_length=300)
    name: str = Field(default="", max_length=200)
    id: str = Field(default="", max_length=200)
    aria_label: str = Field(default="", max_length=300)
    field_type: str = Field(default="text", max_length=40)
    required: bool = False
    autocomplete: str = Field(default="", max_length=100)
    options: list[str] = Field(default_factory=list, max_length=100)


class MapFieldsRequest(BaseModel):
    """Privacy-safe mapping payload: form schema + vault KEY NAMES only (no values)."""

    model_config = ConfigDict(extra="forbid")

    page_url_host: str = Field(default="", max_length=255)
    fields: list[FormFieldSchema] = Field(..., min_length=1, max_length=150)
    vault_keys: list[str] = Field(default_factory=list, max_length=200)
    language: str = Field(default="auto", max_length=16)


class FieldMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str
    vault_key: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str = Field(..., max_length=200)
    sensitive: bool = False
    format_hint: str | None = None


class MissingFieldInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_id: str
    label: str
    field_type: str
    required: bool
    suggested_key: str | None = None
    recommended_document: str | None = None
    reason: str


class MapFieldsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapping_method: str
    zero_retention: bool = True
    raw_pii_received: bool = False
    mappings: list[FieldMapping] = Field(default_factory=list)
    missing_fields: list[MissingFieldInfo] = Field(default_factory=list)
    skipped_fields: list[str] = Field(default_factory=list)
