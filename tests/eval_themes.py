"""Measure how often the classifier agrees with a person.

    python tests/eval_themes.py sample   write data/labels.csv with 100 reviews to label
    python tests/eval_themes.py score    compare the labels with the stored results

Fill in the `label` column with a theme id from config/themes.yaml, or
"unclassified". Label before running `classify`, so the answers do not influence you.
"""

import csv
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pulse.pipeline import window_start
from pulse.settings import DATABASE_PATH, PROJECT_ROOT, load_settings
from pulse.store import Store
from pulse.themes import UNCLASSIFIED, load_themes, prompt_version, sample_reviews

LABELS = PROJECT_ROOT / "data" / "labels.csv"
TARGET = 0.85


def sample() -> None:
    if LABELS.exists():
        sys.exit(f"{LABELS} already exists. Delete it first if you want a new sample.")
    now = datetime.now(timezone.utc)
    with Store(DATABASE_PATH) as store:
        reviews = sample_reviews(store.get_reviews(window_start(load_settings().window_weeks, now), now), 100)
    # utf-8-sig so that Excel shows the text correctly
    with LABELS.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["review_key", "rating", "text", "label"])
        writer.writerows([r.review_key, r.rating, r.text, ""] for r in reviews)
    print(f"Wrote {len(reviews)} reviews to {LABELS}")


def score() -> None:
    themes = load_themes()
    with LABELS.open(encoding="utf-8-sig", newline="") as f:
        labels = {row["review_key"]: row["label"].strip() for row in csv.DictReader(f) if row["label"].strip()}
    unknown = set(labels.values()) - {t.id for t in themes.themes} - {UNCLASSIFIED}
    if unknown:
        sys.exit(f"Unknown labels: {', '.join(sorted(unknown))}")
    with Store(DATABASE_PATH) as store:
        results = store.get_classifications(themes.version, prompt_version(load_settings().llm.model))
    pairs = [(label, results[key].theme_id) for key, label in labels.items() if key in results]
    if not pairs:
        sys.exit("Nothing to compare. Fill in labels.csv and run: python -m pulse classify")
    agreement = sum(a == b for a, b in pairs) / len(pairs)
    print(f"Agreement: {agreement:.0%} of {len(pairs)} reviews (target {TARGET:.0%})")
    for (person, model), n in Counter(p for p in pairs if p[0] != p[1]).most_common():
        print(f"  you: {person:<24} model: {model:<24} {n}")
    sys.exit(0 if agreement >= TARGET else 1)


if __name__ == "__main__":
    commands = {"sample": sample, "score": score}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]]()
