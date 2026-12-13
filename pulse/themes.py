"""Theme discovery, the approved theme list, and classification."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from pulse.models import Classification, Review
from pulse.settings import PROJECT_ROOT
from pulse.store import Store

log = logging.getLogger(__name__)

THEMES_PATH = PROJECT_ROOT / "config" / "themes.yaml"
PROMPTS_DIR = PROJECT_ROOT / "prompts"

MAX_THEMES = 5
UNCLASSIFIED = "unclassified"
MAX_UNCLASSIFIED_SHARE = 0.25

_SAMPLE_SIZE = 80
_SAMPLE_CHARS = 300
_ATTEMPTS_PER_BATCH = 2


class ThemesError(Exception):
    """The theme list is missing, invalid or not approved."""


class JSONClient(Protocol):
    model: str

    def complete_json(
        self, system: str, user: str, schema_name: str, schema: dict[str, Any], max_output_tokens: int
    ) -> dict[str, Any]: ...


class Theme(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    name: str = Field(min_length=2, max_length=50)
    definition: str = Field(min_length=10)


class ThemeSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    approved: bool = False
    themes: list[Theme] = Field(min_length=3, max_length=MAX_THEMES)

    @model_validator(mode="after")
    def _ids_are_usable(self) -> ThemeSet:
        ids = [t.id for t in self.themes]
        if len(set(ids)) != len(ids):
            raise ValueError("theme ids must be unique")
        if UNCLASSIFIED in ids:
            raise ValueError(f"'{UNCLASSIFIED}' is reserved")
        return self

    @property
    def version(self) -> str:
        """Changes whenever a theme is edited, so old results are not reused."""
        return _digest(*(f"{t.id}|{t.name}|{t.definition}" for t in self.themes))


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:12]


def load_themes(path: Path = THEMES_PATH, require_approved: bool = True) -> ThemeSet:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        themes = ThemeSet.model_validate(raw)
    except FileNotFoundError:
        raise ThemesError("No theme list yet. Run: python -m pulse discover-themes") from None
    except (yaml.YAMLError, ValidationError) as exc:
        raise ThemesError(f"{path.name} is not valid:\n{exc}") from None
    if require_approved and not themes.approved:
        raise ThemesError(f"Review {path.name}, edit it if needed, then set 'approved: true'.")
    return themes


def save_proposal(themes: ThemeSet, path: Path = THEMES_PATH) -> None:
    """Write a proposal for review. An approved list is never overwritten."""
    if path.exists():
        try:
            approved = load_themes(path, require_approved=False).approved
        except ThemesError:
            approved = False
        if approved:
            raise ThemesError(f"{path.name} is already approved. Delete or rename it to start again.")
    header = (
        "# Proposed themes. Edit names and definitions, remove or merge themes (3 to 5),\n"
        "# then set approved to true. Any later edit causes reviews to be classified again.\n"
    )
    body = yaml.safe_dump(
        themes.model_copy(update={"approved": False}).model_dump(),
        sort_keys=False, allow_unicode=True, width=100,
    )
    path.write_text(header + body, encoding="utf-8", newline="\n")


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


# Discovery


def sample_reviews(reviews: Sequence[Review], size: int = _SAMPLE_SIZE) -> list[Review]:
    """An even spread: the same number from each star rating, spaced across the dates."""
    groups = [sorted((r for r in reviews if r.rating == stars), key=lambda r: (r.review_date, r.review_key))
              for stars in range(1, 6)]
    groups = sorted((g for g in groups if g), key=len)
    chosen: list[Review] = []
    for i, group in enumerate(groups):
        # Small groups give what they have; the rest is shared by the larger ones.
        quota = (size - len(chosen)) // (len(groups) - i)
        if len(group) <= quota:
            chosen += group
        else:
            chosen += [group[k * len(group) // quota] for k in range(quota)]
    return chosen


_DISCOVERY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "definition": {"type": "string"},
                },
                "required": ["id", "name", "definition"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["themes"],
    "additionalProperties": False,
}


def discover_themes(llm: JSONClient, reviews: Sequence[Review]) -> ThemeSet:
    if not reviews:
        raise ThemesError("No reviews stored. Run: python -m pulse import")
    sample = sample_reviews(reviews)
    data = [{"rating": r.rating, "text": r.text[:_SAMPLE_CHARS]} for r in sample]
    reply = llm.complete_json(
        system=_prompt("discover_themes.txt"),
        user=json.dumps(data, ensure_ascii=False),
        schema_name="themes",
        schema=_DISCOVERY_SCHEMA,
        max_output_tokens=1500,
    )
    items = [
        {**item, "id": re.sub(r"[^a-z0-9]+", "_", str(item.get("id", "")).lower()).strip("_")}
        for item in reply.get("themes", [])
    ]
    try:
        return ThemeSet(themes=items)
    except ValidationError as exc:
        raise ThemesError(f"The proposed themes are not usable. Run the command again.\n{exc}") from None


# Classification


def prompt_version(model: str) -> str:
    return _digest(_prompt("classify.txt"), model)


def _classify_schema(theme_ids: list[str]) -> dict[str, Any]:
    properties = {
        "ref": {"type": "string"},
        "theme_id": {"type": "string", "enum": [*theme_ids, UNCLASSIFIED]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "contains_pii": {"type": "boolean"},
        "language": {"type": "string", "enum": ["en", "other"]},
    }
    return {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            }
        },
        "required": ["results"],
        "additionalProperties": False,
    }


def _classify_once(llm: JSONClient, themes: ThemeSet, batch: Sequence[Review]) -> dict[str, Classification]:
    """Results by review key. Reviews answered twice, or not at all, are left out."""
    refs = {f"r{i:02d}": review for i, review in enumerate(batch, 1)}
    theme_lines = "\n".join(f"- {t.id}: {t.name}. {t.definition}" for t in themes.themes)
    data = [{"ref": ref, "rating": r.rating, "text": r.text} for ref, r in refs.items()]
    reply = llm.complete_json(
        system=_prompt("classify.txt").replace("{themes}", theme_lines),
        user=json.dumps(data, ensure_ascii=False),
        schema_name="classifications",
        schema=_classify_schema([t.id for t in themes.themes]),
        max_output_tokens=600 + 60 * len(batch),
    )
    answers: dict[str, list[dict[str, Any]]] = {}
    for item in reply.get("results", []):
        answers.setdefault(item.get("ref", ""), []).append(item)

    allowed = {t.id for t in themes.themes} | {UNCLASSIFIED}
    results = {}
    for ref, review in refs.items():
        found = answers.get(ref, [])
        if len(found) == 1 and found[0].get("theme_id") in allowed:
            fields = {k: v for k, v in found[0].items() if k != "ref"}
            results[review.review_key] = Classification(review_key=review.review_key, **fields)
    return results


def classify_reviews(
    llm: JSONClient, store: Store, themes: ThemeSet, since: datetime, until: datetime, batch_size: int
) -> int:
    """Classify stored reviews that have no result yet. Each batch is saved at once."""
    versions = (themes.version, prompt_version(llm.model))
    todo = store.get_unclassified(since, until, *versions)
    total = len(todo)
    gave_up = 0
    for start in range(0, total, batch_size):
        batch = todo[start:start + batch_size]
        results: dict[str, Classification] = {}
        for _ in range(_ATTEMPTS_PER_BATCH):
            missing = [r for r in batch if r.review_key not in results]
            if not missing:
                break
            results |= _classify_once(llm, themes, missing)
        for review in batch:
            if review.review_key not in results:
                gave_up += 1
                # contains_pii=True: an unchecked review must not be quoted.
                results[review.review_key] = Classification(
                    review_key=review.review_key, theme_id=UNCLASSIFIED,
                    confidence="low", contains_pii=True, language="other",
                )
        store.save_classifications(results.values(), *versions)
        log.info("Classified %d of %d", min(start + batch_size, total), total)
    if gave_up:
        log.warning("No usable answer for %d reviews; marked unclassified", gave_up)
    return total
