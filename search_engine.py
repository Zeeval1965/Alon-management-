"""One search rule for every search screen on a site.

- Terms: words, or quoted phrases. Every term must appear (order and case do not matter).
- Approved word pairs: a word whose spelling variant was approved by the supervisor is read as its
  canonical word, both in the text searched and in the terms typed. Nothing else changes spelling.
- Punctuation is kept: "סקילייט:" still contains the word סקילייט. A typed term that is only punctuation (a comma
  between words) is dropped, and a comma or semicolon right after a word is ignored ('#2' stays '#2').
- Singular and plural: a typed word ending in ות or ים also finds its singular stem (מעליות finds מעלית,
  ברזים finds ברז); the stem keeps at least 3 letters.
"""
import re

_WORD = re.compile(r"[\w֐-׿]+")


def search_terms(q):
    """Words, or quoted phrases ("ליאור ישראלי"). Empty and blank pieces are dropped."""
    out = []
    for m in re.finditer(r'"([^"]+)"|(\S+)', q or ""):
        t = (m.group(1) or "").strip() if m.group(1) else (m.group(2) or "").rstrip(",;")
        if t and _WORD.search(t):
            out.append(t)
    return out


def variants(term):
    """The term, and for a plural Hebrew word (ending ות / ים) its singular stem too."""
    out = [term]
    if " " not in term and len(term) >= 5 and term[-2:] in ("ות", "ים"):
        out.append(term[:-2])
    return out


def term_in(term, text):
    """True when the term, or its singular stem, appears in the (lower-cased) text."""
    return any(v in text for v in variants(term))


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
    return all(term_in(fold(term, words).lower(), text) for term in terms)
