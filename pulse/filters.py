"""Decide which reviews are worth analysing.

Kept: English reviews of more than 8 words, without emoji. Everything else is
counted by reason and never stored.
"""

from __future__ import annotations

import re
import unicodedata

from pulse.clean import normalise

MIN_WORDS = 9  # "more than 8 words"

TOO_SHORT = "too_short"
EMOJI = "emoji"
NOT_ENGLISH = "not_english"
REPEATED = "repeated_text"  # decided in pipeline.py, which sees all reviews

_EMOJI = re.compile(
    r"[\U0001f000-\U0001faff\u2600-\u27bf\u2300-\u23ff\u2b00-\u2bff\u3030\u303d\ufe0f\u20e3]"
)
_TOKEN = re.compile(r"[a-z]+(?:'[a-z]+)?")

# Hindi words typed in English letters. Left out on purpose: words that are also
# English ("the", "par", "me", "to", "main", "log") and common typos in English
# reviews ("aap" for app, "tha" for the, "mere" for my).
_HINGLISH = frozenset("""
aapka aapke aapko aapki aaya aaye abhi accha acha achha achhi acchi agar aisa aise apna apne apni aur
baad badhiya bahut bahot bakwas bakwaas bandh bekar bekaar bhai bhi bhut bilkul bohot chahiye chal
chalta chalti dena dete deta dikha dikhata diya dost ek ekdam gaya gayi gaye ghatiya haan hai hain hamara
hamari hame hua hui humko isme ismein iska iske iski isko isse itna jab jaise jaldi jata jate jati
jisme kaam kab kabhi kaise kar karke karna karne karo karta karte karti kare karega kaun kha kisi kiya kiye
koi kon kr krna krne kro krta krte kuch kuchh kya kyu kyon kyun lagta lekin liya liye magar mein mera
meri mil mila milta mujhe mujhko nahi nahin nai nhi nehi paisa paise pehle phir fir raha rahe rahi rakha
rha rhe rhi rupaye rupay sabhi sabse sahi sakta sakte samajh saral sirf sabka thi thik theek toh tum
tumhara unka unke uska uske uski usko wala wale wali waqt yah yaha yahan ye yeh yha yar yaar zyada jyada
""".split())

# Frequent English words. Real English sentences use many of these; other
# languages written in English letters use very few.
_ENGLISH = frozenset("""
a about after again all also always am an and any app are as at be because been before being best better but buy by
can can't cannot charges could day days did didn't do does doesn't doing don't down due easy even ever every
experience for from fund funds get getting give go going good great had has have he help here hidden how i i'm if in
into invest investing investment is isn't it it's its just know like loss made make many market me money month more
most much my need never new no not now of off on one only open or order other our out over people platform please
poor problem profit really same sell service should simple since so some still stock stocks such support than that
the their them then there these they this time to too trade trading try up update us use used user using very want
was way we well were what when where which while who why will with without work working worst would years you your
""".split())


def _has_foreign_letters(text: str) -> bool:
    return any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in text)


def is_english(text: str) -> bool:
    if _has_foreign_letters(text):
        return False
    tokens = _TOKEN.findall(text.lower().replace("\u2019", "'"))
    if not tokens:
        return False
    hinglish = [t for t in tokens if t in _HINGLISH]
    if len(set(hinglish)) >= 2 or len(hinglish) / len(tokens) >= 0.1:
        return False
    return sum(t in _ENGLISH for t in tokens) / len(tokens) >= 0.15


def count_words(text: str) -> int:
    """Words holding at least one letter or digit, so "good !!! ..." is one word."""
    return sum(any(c.isalnum() for c in word) for word in text.split())


def rejection_reason(text: str) -> str | None:
    """Why a review is dropped, or None to keep it. The first rule that applies wins."""
    text = normalise(text)
    if count_words(text) < MIN_WORDS:
        return TOO_SHORT
    if _EMOJI.search(text):
        return EMOJI
    if not is_english(text):
        return NOT_ENGLISH
    return None
