"""Write play_store_sample.csv: 150 invented reviews plus broken rows.

Run from the project root: python tests/fixtures/make_sample.py
Every name, number and address is made up.
"""

import csv
from datetime import datetime, timedelta
from pathlib import Path

KEPT = [  # (rating, text): English, more than 8 words, no emoji
    (1, "My withdrawal is still pending after five days and nobody from support replies"),
    (1, "Stop loss did not trigger even after the price crossed my limit today"),
    (2, "The chart freezes every morning at market open and I cannot place any order"),
    (5, "Very simple app for starting a SIP and tracking all of my mutual funds"),
    (4, "Good app overall but please add dark mode and better alerts for stocks"),
    (1, "Brokerage charges were increased again without any clear message to the customers"),
    (3, "Login asks for the OTP again and again even when the network is fine"),
]
PII = [
    "Call me on 9876543210 because my withdrawal is stuck for many days now",
    "Please write to invented.person@example.com about my account, it is blocked since Monday",
    "My PAN ABCDE1234F was rejected during KYC and the app gives no reason at all",
    "Refund to invented.person@okbank has not arrived and the support team does not answer",
    "Ticket number 12345678 is open for two weeks and there is still no reply",
]
SHORT = ["Good app", "Worst app ever", "Nice and easy to use for beginners"]
EMOJI = ["Very good app for new investors, I like it so much \U0001f44d\U0001f44d"]
NOT_ENGLISH = [
    "Bahut accha app hai lekin paisa withdraw karne mein bahut time lagta hai",
    "यह ऐप बहुत अच्छा है लेकिन "
    "पैसा निकालने में समय लगता है",
]
COUNTS = {"kept": 70, "pii": 5, "short": 55, "emoji": 10, "not_english": 10}  # 150 in total


def rows():
    texts = [KEPT[i % len(KEPT)] for i in range(COUNTS["kept"])]
    texts += [(1, t) for t in PII]
    texts += [(5, SHORT[i % len(SHORT)]) for i in range(COUNTS["short"])]
    texts += [(5, EMOJI[0])] * COUNTS["emoji"]
    texts += [(3, NOT_ENGLISH[i % 2]) for i in range(COUNTS["not_english"])]
    start = datetime(2026, 9, 21, 9, 0, 0)
    for i, (rating, text) in enumerate(texts):
        yield {
            "reviewId": f"sample-{i:04d}", "userName": f"Invented Person {i}", "score": rating,
            "content": text, "at": (start + timedelta(hours=12 * i)).isoformat(sep=" "),
            "reviewCreatedVersion": "26.1.0", "replyContent": "Dear Invented Person, thank you",
        }
    broken = {"userName": "Invented Person X", "reviewCreatedVersion": "", "replyContent": ""}
    yield broken | {"reviewId": "bad-1", "score": 9, "content": "Rating out of range", "at": "2026-10-01 10:00:00"}
    yield broken | {"reviewId": "bad-2", "score": 4, "content": "Date cannot be read", "at": "03/04/2026"}
    yield broken | {"reviewId": "bad-3", "score": 4, "content": "", "at": "2026-10-01 10:00:00"}


if __name__ == "__main__":
    data = list(rows())
    with open(Path(__file__).with_name("play_store_sample.csv"), "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
