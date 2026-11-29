from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.constants.workflow import Finding, TrialStatus


class TrialCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    label: str = Field(min_length=2, max_length=140)
    dataset_id: int = Field(gt=0)
    blind_vises: list[str] = Field(min_length=1, max_length=100)
    model_settings: dict[str, dict[str, Any]] = Field(default_factory=dict, max_length=10)
    note: str | None = Field(default=None, max_length=1000)


class TrialInfo(BaseModel):
    id: int
    label: str
    dataset_id: int
    created_at: str
    status: TrialStatus
    blind_vises: list[str]
    model_fingerprints: dict[str, str]
    revealed_at: str | None
    note: str | None


class TrialRunEnqueue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    models: list[str] | None = Field(default=None, max_length=10)


class TeardownCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    reading_id: str = Field(min_length=1, max_length=64)
    finding: Finding
    note: str = Field(min_length=2, max_length=1000)


class TeardownInfo(BaseModel):
    reading_id: str
    vise_id: str
    finding: Finding
    note: str
    created_at: str
