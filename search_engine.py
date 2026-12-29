"""One search rule for every search screen on a site.

- Terms: words, or quoted phrases. Every term must appear (order and case do not matter).
- Approved word pairs: a word whose spelling variant was approved by the supervisor is read as its
  canonical word, both in the text searched and in the terms typed. Nothing else changes spelling.
- Punctuation is kept: "סקילייט:" still contains the word סקילייט. A typed term that is only punctuation (a comma
  between words) is dropped, and a comma or semicolon right after a word is ignored ('#2' stays '#2').
- Singular and plural: a typed word ending in ות or ים also finds its singular stem (מעליות finds מעלית,
  ברזים finds ברז); the stem keeps at least 3 letters.
- Free search (free_search, the tasks page only): words as a person says them, in any order. Each word is found as
  typed, in singular or plural, with or without א, ו, י (צאלון, צאלונים and צלונים are one word); a word that is
  nowhere on the site is tried without its prefix and then as a typing mistake (קלויים for כלואים). What fits best
  comes first. The screens that act on what a search finds (a reminder's basket, topic threads) keep the exact rule.
"""
import functools
import math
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


_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
_SOUNDS = str.maketrans("קטע", "כתא")  # letters that sound alike and are typed one for the other
_HEBREW = re.compile(r"[א-ת]+")
_GERESH = re.compile(r"(?<=[א-ת])['’׳](?=[א-ת])")  # ג'קוזי is also written גקוזי
# words that ask for something and do not say what about: dropped when other words remain
_ASKING = set("של את על עם כל מה מי מתי איפה איך האם יש אין לי אני או גם זה זו נא לגבי בנושא נושא בנושאי בעניין עניין "
              "קשור קשורות קשורים פעולה פעולות משימה משימות סעיף סעיפים חפש חיפוש נחפש לחפש תחפש למצוא מצא תמצא הצג תציג הראה "
              "רוצה צריך אפשר".split())


@functools.lru_cache(maxsize=50000)
def _stem(word):
    """A Hebrew word without final letters and without one ending: ים, ות, ה, ת."""
    w = word.translate(_FINALS)
    if w[-2:] in ("ימ", "ות") and len(w) >= 4:
        return w[:-2]
    return w[:-1] if w[-1:] in ("ה", "ת") and len(w) >= 4 else w


@functools.lru_cache(maxsize=50000)
def root(word):
    """The stem without א, ו, י inside it, where at least three letters are left. The last letter stays: without it
    מעלית would be מעל."""
    w = _stem(word)
    bare = re.sub("[אוי]", "", w[:-1]) + w[-1:]
    return bare if len(bare) >= 3 else w


def _unprefixed(word, letters="והבלמשכ", least=3):
    """The word without one or two prefix letters: והצלונים -> הצלונים, צלונים."""
    return [word[n:] for n in (1, 2) if len(word) - n >= least and all(ch in letters for ch in word[:n])]


@functools.lru_cache(maxsize=50000)
def _roots(word):
    return frozenset(root(w) for w in [word, *_unprefixed(word)])


def _typed_roots(term):
    """The roots to look for: of the typed word, and without its prefix (במרתף, בקומה) where what is left is surely a
    word: בטיחות is not טיח, and הזמנות is not זמנים."""
    out = {root(term)}
    for w in _unprefixed(term, "ובלהשכ", 4):
        if len(_stem(w)) >= 4 or term[0] in "בל" and w == term[1:] and w[-1] in "הת" and w[-2] != "ו":
            out.add(root(w))
    return out


def _one_slip(a, b):
    """True when one letter was typed wrong, left out, added, or two neighbours changed places."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:] or (
        a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])


def _other_forms(term, vocabulary, typed_is_there):
    """(words, guessed): the words of the texts that are the typed word in another form. guessed = nothing on the
    site is this word, and these are what it was probably meant to be."""
    if not _HEBREW.fullmatch(term) or len(term) < 3:
        return set(), False  # numbers, Latin letters and quoted phrases are found only as typed
    want = _typed_roots(term)
    found = {w for w in vocabulary if want & _roots(w)}
    if term[-1] in "הת":  # קומה is not מקום: a word that closes with a final letter has no ה or ת to lose
        found = {w for w in found if w[-1] not in "םןץףך" or w.endswith("ים")}
    if found or typed_is_there:
        return found, False
    said = _stem(term).translate(_SOUNDS)
    if len(said) < 4:
        return set(), False
    return {w for w in vocabulary if len(w) >= 4 and any(
        _one_slip(said, _stem(x).translate(_SOUNDS)) for x in [w, *_unprefixed(w, least=4)] if len(_stem(x)) >= 4)}, True


def free_search(q, texts, words=None):
    """Which of the texts (haystacks) speak of what was typed: {"found": {index: (all words, score)}, "marks": words
    to mark, "missing": typed words that are nowhere, "guessed": {typed: [what was looked for]}}. A text with only
    some of the words counts when it has at least half of them; a rare word weighs more than a common one."""
    texts = [_GERESH.sub("", t) for t in texts]
    typed = [_GERESH.sub("", fold(t, words).lower()) for t in search_terms(q)]
    typed = [t for t in typed if t not in _ASKING] or typed
    tokens = [set(_HEBREW.findall(t)) for t in texts]
    vocabulary = {w for ws in tokens for w in ws if len(w) >= 2}
    marks, missing, guessed, hits, guesses = [t for t in search_terms(q) if _GERESH.search(t)], [], {}, [], []

    def having(forms):
        return {i for i, ws in enumerate(tokens) if ws & forms} if forms else set()
    for term in dict.fromkeys(typed):
        exact = {i for i, t in enumerate(texts) if term_in(term, t)}
        forms, guess = _other_forms(term, vocabulary, bool(exact))
        near = having(forms) - exact
        if guess and near:
            guesses.append((term, forms))
        elif exact or near:
            marks += [term, *sorted(forms)]
            hits.append((exact, near))
        else:
            missing.append(term)
    # a guess counts beside another typed word when there is one: צאלונים קלויים is כלוא only where צאלון is too
    sure = set().union(*(e | m for e, m in hits)) if hits else None
    for term, forms in guesses:
        if sure is not None:
            forms = {w for w in forms if having({w}) & sure}
        near = having(forms) if sure is None else having(forms) & sure
        if not near:
            missing.append(term)
            continue
        guessed[term] = sorted(forms, key=lambda w: (abs(len(_stem(w)) - len(_stem(term))), w))
        marks += guessed[term]
        hits.append((set(), near))
    weight = [math.log(1 + len(texts) / len(e | m)) for e, m in hits]
    found = {}
    for i in range(len(texts)):
        n = sum(i in e or i in m for e, m in hits)
        if n and 2 * n >= len(hits):
            found[i] = (n == len(hits), round(sum(w if i in e else w * .7 if i in m else 0 for (e, m), w in zip(hits, weight)), 4))
    return {"found": found, "marks": marks, "missing": missing, "guessed": guessed}
