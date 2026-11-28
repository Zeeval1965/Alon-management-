"""One search rule for every search screen on a site.

- Terms: words, or quoted phrases. Every term must appear (order and case do not matter).
- Approved word pairs: a word whose spelling variant was approved by the supervisor is read as its
  canonical word, both in the text searched and in the terms typed. Nothing else changes spelling.
- Punctuation is kept: "סקילייט:" still contains the word סקילייט.
"""
import re

_WORD = re.compile(r"[\w֐-׿]+")


def search_terms(q):
    """Words, or quoted phrases ("ליאור ישראלי"). Empty and blank pieces are dropped."""
    terms = [m.group(1) or m.group(2) for m in re.finditer(r'"([^"]+)"|(\S+)', q or "")]
    return [t.strip() for t in terms if t and t.strip()]


def fold(text, words):
    """Replace each approved variant word by its canonical word. Punctuation around it is kept."""
    if not words:
        return text or ""
    return _WORD.sub(lambda m: words.get(m.group(0), m.group(0)), text or "")


def haystack(parts, words=None):
    """All searchable parts of one record, folded and lower-cased, as one string."""
    joined = " ".join(str(p) for p in parts if p not in (None, ""))
    return fold(joined, words).lower()


def matches(terms, text, words=None):
    """True when every term (folded the same way) appears in the record's haystack text."""
    return all(fold(term, words).lower() in text for term in terms)
