import pytest

from pulse.clean import clean_text, find_pii, normalise

# (secret part, full text, expected label)
PII = [
    ("9876543210", "call 9876543210 now", "PHONE"),
    ("98765 43210", "call 98765 43210 now", "PHONE"),
    ("987-654-3210", "call 987-654-3210 now", "PHONE"),
    ("+91 98765-43210", "call +91 98765-43210 now", "PHONE"),
    ("09876543210", "call 09876543210", "PHONE"),
    ("९८७६५४३२१०", "call ९८७६५४३२१०", "PHONE"),
    ("022-12345678", "office 022-12345678", "PHONE"),
    ("+44 20 7946 0958", "call +44 20 7946 0958", "PHONE"),
    ("a.person@example.com", "mail a.person@example.com.", "EMAIL"),
    ("a.person @ gmail.com", "mail a.person @ gmail.com", "EMAIL"),
    ("person at gmail dot com", "mail person at gmail dot com", "EMAIL"),
    ("person@okbank", "pay person@okbank please", "UPI"),
    ("9876543210@ybl", "pay 9876543210@ybl please", "UPI"),
    ("@some_person", "ask @some_person about it", "USERNAME"),
    ("abcde1234f", "pan abcde1234f rejected", "PAN"),
    ("2345 6789 0123", "aadhaar 2345 6789 0123", "AADHAAR"),
    ("234567890123", "aadhaar 234567890123", "AADHAAR"),
    ("123456789012345", "from 123456789012345", "ACCOUNT"),
    ("12345 678", "a/c no. 12345 678 blocked", "ACCOUNT"),
    ("12345678", "ticket number is 12345678", "ID"),
    ("AB12CD34", "UTR: AB12CD34", "ID"),
    ("123e4567-e89b-12d3-a456-426614174000", "device 123e4567-e89b-12d3-a456-426614174000", "DEVICE_ID"),
    ("00:1A:2B:3C:4D:5E", "my phone 00:1A:2B:3C:4D:5E is blocked", "DEVICE_ID"),
    ("203.0.113.15", "logged in from 203.0.113.15 yesterday", "IP_ADDRESS"),
    ("4111 1111 1111 1111", "card 4111 1111 1111 1111 was charged", "CARD"),
    ("AB123456", "my client code is AB123456", "ID"),
    ("Invented Person", "Hi, my name is Invented Person and I like it", "NAME"),
    ("https://example.com/u/1", "see https://example.com/u/1.", "URL"),
    ("wa.me/919876543210", "see wa.me/919876543210", "URL"),
]


@pytest.mark.parametrize("secret, text, label", PII)
def test_pii_is_redacted(secret, text, label):
    result = clean_text(text)
    assert result.has_redaction
    assert secret not in result.text
    assert f"[REDACTED_{label}]" in result.text
    assert find_pii(text) == [label]


@pytest.mark.parametrize("text", [
    "Lost 50000 on 12/10 and 1,25,000 on 13/10/2026",
    "Sensex 77500 78000 CE, range 60000-70000",
    "Using it since 2023 I like it",
    "Returns in 2023 2024 2025 were good",
    "Returns in 2022 2023 2024 2025 were good",
    "Charges of Rs 20 per order, ₹100000000 turnover, NAV 45.123456789",
    "Version 26.11.4 at 9:15 am, 24x7 support, 100% safe",
    "Thanks @groww team",
    "My account was blocked 3 times in 2 days",
])
def test_ordinary_numbers_survive(text):
    assert clean_text(text) == (text, False)


def test_markup_and_spacing():
    assert normalise("Good&amp;simple<br>app\n\n very&nbsp;<b>fast</b>​") == "Good&simple app very fast"
    assert normalise("price < 100 and > 50, love it <3") == "price < 100 and > 50, love it <3"


def test_cleaning_twice_changes_nothing():
    once = clean_text("call 9876543210 or a@b.com").text
    assert clean_text(once) == (once, False)
