"""Theme statistics and quote candidates. Every number in the note comes from here."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from pulse.filters import MIN_WORDS, count_words
from pulse.models import Classification, Review
from pulse.themes import UNCLASSIFIED, ThemeSet

TOP_THEMES = 3
QUOTES_PER_THEME = 15
_EASY_QUOTE_WORDS = 40


class ThemeStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    theme_id: str
    name: str
    count: int
    share: float  # of all classified reviews, including unclassified ones
    average_rating: float
    change: int | None  # reviews more or fewer than the previous run; None if not comparable


class Ranking(BaseModel):
    model_config = ConfigDict(frozen=True)

    themes_version: str
    total: int
    unclassified: int
    themes: list[ThemeStats]  # most discussed first; themes with no reviews are left out

    @property
    def top(self) -> list[ThemeStats]:
        return self.themes[:TOP_THEMES]

    @property
    def unclassified_share(self) -> float:
        return self.unclassified / self.total if self.total else 0.0


def rank_themes(
    reviews: Sequence[Review],
    classifications: Mapping[str, Classification],
    themes: ThemeSet,
    previous: Ranking | None = None,
) -> Ranking:
    ratings: dict[str, list[int]] = {}
    for review in reviews:
        result = classifications.get(review.review_key)
        if result:
            ratings.setdefault(result.theme_id, []).append(review.rating)
    total = sum(map(len, ratings.values()))

    # Counts from a different theme list cannot be compared.
    comparable = previous is not None and previous.themes_version == themes.version
    before = {t.theme_id: t.count for t in previous.themes} if previous and comparable else {}

    stats = [
        ThemeStats(
            theme_id=theme.id,
            name=theme.name,
            count=len(stars),
            share=len(stars) / total,
            average_rating=round(sum(stars) / len(stars), 1),
            change=len(stars) - before.get(theme.id, 0) if comparable else None,
        )
        for theme in themes.themes
        if (stars := ratings.get(theme.id))
    ]
    # Ties go to the theme with the lower rating, then by id so the order never varies.
    stats.sort(key=lambda s: (-s.count, s.average_rating, s.theme_id))
    return Ranking(
        themes_version=themes.version,
        total=total,
        unclassified=len(ratings.get(UNCLASSIFIED, [])),
        themes=stats,
    )


def quote_candidates(
    reviews: Sequence[Review],
    classifications: Mapping[str, Classification],
    theme_id: str,
    limit: int = QUOTES_PER_THEME,
) -> list[Review]:
    """Reviews safe and suitable to quote: shorter ones first, then newest first."""

    def usable(review: Review) -> bool:
        result = classifications.get(review.review_key)
        return (
            result is not None
            and result.theme_id == theme_id
            and result.confidence == "high"
            and result.language == "en"
            and not result.contains_pii
            and not review.has_redaction
            and count_words(review.text) >= MIN_WORDS
        )

    chosen = [r for r in reviews if usable(r)]
    chosen.sort(key=lambda r: (count_words(r.text) > _EASY_QUOTE_WORDS, -r.review_date.timestamp(), r.review_key))
    return chosen[:limit]
