"""Load and validate config/settings.yaml."""

from __future__ import annotations

from datetime import timedelta, timezone
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"
DATABASE_PATH = PROJECT_ROOT / "data" / "pulse.db"
REVIEWS_PATH = PROJECT_ROOT / "data" / "reviews.jsonl"
RUNS_DIR = PROJECT_ROOT / "data" / "runs"
LOGS_DIR = PROJECT_ROOT / "data" / "logs"


class SettingsError(Exception):
    """The settings file is missing or invalid."""


class _Section(BaseModel):
    # A misspelled setting should fail, not be silently ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)


class ColumnMap(_Section):
    """Column names used by the export. Only rating, text and date are required."""

    id: str | None = None
    rating: str
    title: str | None = None
    text: str
    date: str
    version: str | None = None


class PlayStoreSettings(_Section):
    import_dir: Path
    columns: ColumnMap
    date_format: str | None = None  # strptime format; ISO 8601 when empty
    utc_offset: str = Field(pattern=r"^[+-]\d{2}:\d{2}$")  # for dates without a timezone

    @property
    def zone(self) -> timezone:
        sign = -1 if self.utc_offset[0] == "-" else 1
        hours, minutes = int(self.utc_offset[1:3]), int(self.utc_offset[4:6])
        return timezone(sign * timedelta(hours=hours, minutes=minutes))


class LLMSettings(_Section):
    model: str
    batch_size: int = Field(ge=1, le=50)
    tokens_per_minute: int = Field(ge=1)
    max_repairs: int = Field(ge=0, le=2)


class MCPSettings(_Section):
    command: str
    args: list[str]
    cwd: str


class Settings(_Section):
    window_weeks: int = Field(ge=8, le=12)
    min_reviews: int = Field(ge=1)
    max_words: int = Field(ge=1, le=250)
    stale_after_days: int = Field(ge=1)
    min_span_weeks: int = Field(ge=1)
    play_store: PlayStoreSettings
    llm: LLMSettings
    mcp: MCPSettings

    @model_validator(mode="after")
    def _span_fits_window(self) -> Settings:
        if self.min_span_weeks > self.window_weeks:
            raise ValueError("min_span_weeks cannot be larger than window_weeks")
        return self

    @property
    def import_dir(self) -> Path:
        """Absolute path of the import folder."""
        return PROJECT_ROOT / self.play_store.import_dir


def load_settings(path: Path = SETTINGS_PATH) -> Settings:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"Settings file not found: {path}") from None
    except yaml.YAMLError as exc:
        raise SettingsError(f"Settings file is not valid YAML: {exc}") from exc
    try:
        return Settings.model_validate(raw)
    except ValidationError as exc:
        raise SettingsError(f"Invalid settings in {path}:\n{exc}") from exc
