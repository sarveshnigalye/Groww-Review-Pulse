import pytest

from pulse.filters import EMOJI, NOT_ENGLISH, TOO_SHORT, rejection_reason


@pytest.mark.parametrize("text", [
    "one app is very good to use for me",                               # 9 words
    "i am not able to log into my account today",                       # "log" is also Hindi
    "very bad aap hidden charges are included please save money",       # typo for app
    "add option for portfolio value or selected stock on notification bar",
    "Groww’s app doesn’t show my ₹500 order, please fix it",
])
def test_kept(text):
    assert rejection_reason(text) is None


@pytest.mark.parametrize("text, reason", [
    ("one app is very good to use now", TOO_SHORT),                     # 8 words
    ("good app !!! ... ??? --- *** ,,, ((( )))", TOO_SHORT),            # symbols are not words
    ("This app is very good for all new investors \U0001f44d", EMOJI),
    ("This app is very good for all new investors ❤️", EMOJI),
    ("Bahut accha app hai lekin paisa withdraw karne mein time lagta hai", NOT_ENGLISH),
    ("groww best app hai sab kuch easy hai use karna", NOT_ENGLISH),
    ("यह ऐप बहुत अच्छा है और आसान है भी", NOT_ENGLISH),
    ("hmm mm nmm mmm mm hmm mm nm mmm mm", NOT_ENGLISH),
])
def test_dropped(text, reason):
    assert rejection_reason(text) == reason
