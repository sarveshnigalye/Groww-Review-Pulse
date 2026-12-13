from datetime import timedelta

from conftest import NOW, raw
from pulse.models import Classification
from pulse.rank import quote_candidates, rank_themes
from pulse.store import to_review


def make(spec):
    """spec: list of (theme_id, rating, changes to the classification, changes to the review)."""
    reviews, results = [], {}
    for i, (theme, rating, result, review) in enumerate(spec):
        fields = {"store_review_id": str(i), "rating": rating, "review_date": NOW - timedelta(days=i)} | review
        r = to_review(raw(**fields))
        reviews.append(r)
        results[r.review_key] = Classification(**({
            "review_key": r.review_key, "theme_id": theme, "confidence": "high",
            "contains_pii": False, "language": "en"} | result))
    return reviews, results


def simple(**counts):
    return make([(theme, rating, {}, {}) for theme, (n, rating) in counts.items() for _ in range(n)])


def test_ranking_order_ties_and_totals(themes):
    ranking = rank_themes(*simple(payments=(2, 5), orders=(2, 1), charts=(3, 4), unclassified=(1, 5)), themes)
    assert [t.theme_id for t in ranking.themes] == ["charts", "orders", "payments"]  # tie: lower rating first
    assert (ranking.total, ranking.unclassified, ranking.unclassified_share) == (8, 1, 0.125)
    assert (ranking.top[0].share, ranking.top[0].average_rating, ranking.top[0].change) == (0.375, 4.0, None)


def test_change_since_previous_run(themes):
    before = rank_themes(*simple(orders=(4, 1)), themes)
    now = simple(orders=(3, 1), charts=(2, 2))
    changes = {t.theme_id: t.change for t in rank_themes(*now, themes, before).themes}
    assert changes == {"orders": -1, "charts": 2}
    other = before.model_copy(update={"themes_version": "different"})
    assert rank_themes(*now, themes, other).themes[0].change is None


def test_nothing_classified(themes):
    ranking = rank_themes([], {}, themes)
    assert (ranking.total, ranking.themes, ranking.unclassified_share) == (0, [], 0.0)


def test_quote_candidates_are_safe_and_ordered():
    long_text = "word " * 50
    reviews, results = make([
        ("orders", 1, {}, {"text": long_text}),
        ("orders", 1, {"confidence": "medium"}, {}),
        ("orders", 1, {"contains_pii": True}, {}),
        ("orders", 1, {"language": "other"}, {}),
        ("orders", 1, {}, {"text": "Please call me on 9876543210 about my failed order today"}),
        ("charts", 1, {}, {}),
        ("orders", 1, {}, {"text": "too short"}),
        ("orders", 1, {}, {}),
        ("orders", 1, {}, {}),
    ])
    chosen = quote_candidates(reviews, results, "orders")
    assert chosen == [reviews[7], reviews[8], reviews[0]]
    assert quote_candidates(reviews, results, "orders", limit=1) == [reviews[7]]
