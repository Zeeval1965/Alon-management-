"""Topic detection across all of a site's protocols. Local and approximate: it only proposes; the
supervisor approves every change. Pure functions; nothing here touches the database.

Each task is read as a set of phrases (single words and adjacent word pairs). A topic's profile is the
phrases its tasks use more than the site does overall. From that:
  - split_proposals: a big topic ("ביצוע") broken into sub-topics by the phrases that recur inside it;
  - untopiced_proposals: a topic for each task that has none, by the closest profile;
  - spelling_proposals: topic names that are the same name written differently;
  - new_task_proposals: a topic that keeps coming back in the latest protocols with no open task.
"""
import difflib
import math
import re
from collections import Counter, defaultdict

NO_TOPIC = "ללא נושא"
PREFIXES = "והבלמשכ"
STOP = {
    "של", "את", "על", "עם", "כי", "או", "גם", "זה", "זו", "יש", "כל", "אל", "לא", "אין", "עד", "אם", "הוא", "היא",
    "הם", "הן", "כן", "רק", "עוד", "לפי", "בין", "אחרי", "לפני", "מול", "תוך", "דרך", "ידי", "יהיה", "יהיו", "היה",
    "היו", "נא", "יש", "ככל", "כמו", "אשר", "שלא", "אך", "אבל", "גם", "כבר", "בכל", "מה", "מי", "איך", "למה",
    "ע", "י", "עי", "וכו", "לגבי", "בנושא", "נושא", "בהתאם", "יום", "ימים", "שבוע", "השבוע", "מיידי", "למעקב",
    "לביצוע", "ביצוע", "לבצע", "יבצע", "תבצע", "יבוצע", "בוצע", "נדרש", "נדרשת", "נדרשים", "להעביר", "יעביר",
    "תעביר", "לקבל", "להשלים", "השלמת", "לטפל", "טיפול", "לבדוק", "בדיקה", "יש", "צריך", "הקבלן", "קבלן",
    "הפיקוח", "פיקוח", "המפקח", "היזם", "יזם", "האדריכל", "אדריכל", "חדש", "חדשה", "נוסף", "נוספת", "נוספים",
    "לעדכן", "עדכון", "יעדכן", "אישור", "לאשר", "מאושר", "מאושרת", "פגישה", "פגישת", "לצורך", "עבר", "עברה", "התקבל",
    "התקבלה", "סיכום", "תינתן", "אופציה", "יועץ", "יועצים", "תוכנית", "תוכניות", "מתבקש", "מתבקשת", "להעביר", "מעביר",
    "מעבירה", "התייחסות", "התיחסות", "הבהרות", "ביקור", "בהמשך", "שלב", "תאריך", "סטטוס", "עבודה", "עבודות", "להכין",
    "הכנת", "הגשת", "להגיש", "הוגש", "הועבר", "הועברה", "יועבר", "כולל", "בלבד", "מצב", "קיים", "קיימת", "בוצעה",
    "ממתין", "ממתינים", "ממתינה", "מבקש", "מבקשת", "מבוקש", "הודעה", "יתקיים", "תתקיים", "נקבע", "לקבוע",
    "להציג", "הציג", "יציג", "צורך", "ישיבה", "ישיבת", "מדגיש", "לרבות", "בהתאמה", "התאמה", "בהתאם",
}
TOO_SHORT = 3  # a single word this short says too little to name a topic
MIN_SUB = 3            # a sub-topic needs at least this many tasks
BIG_TOPIC = 12         # a topic with at least this many tasks is worth splitting
MAX_SUBS = 6           # sub-topics proposed per big topic


def _raw_words(text):
    return [w for w in re.findall(r"[א-תA-Za-z0-9]+", (text or "").lower()) if len(w) > 1 and not w.isdigit()]


class Reader:
    """Turns texts into phrases. A one-letter Hebrew prefix (ו, ה, ב, ל, מ, ש, כ) is dropped only when the
    word without it is itself used on the site, so 'החלונות' reads as 'חלונות' but 'מפרטים' stays."""

    def __init__(self, texts):
        self.vocab = Counter(w for t in texts for w in _raw_words(t))
        self._stem = {}

    def stem(self, w):
        if w not in self._stem:
            s = w
            for _ in range(2):  # 'והחלונות' -> 'החלונות' -> 'חלונות'
                if len(s) >= 4 and s[0] in PREFIXES and self.vocab.get(s[1:], 0) > 0:
                    s = s[1:]
                else:
                    break
            self._stem[w] = s
        return self._stem[w]

    def words(self, text):
        return [self.stem(w) for w in _raw_words(text)]

    def phrases(self, text):
        raw = _raw_words(text)
        ws = [self.stem(w) for w in raw]
        skip = [w in STOP or r in STOP for w, r in zip(ws, raw)]
        out = {w for w, x in zip(ws, skip) if not x}
        for i in range(len(ws) - 1):
            if not skip[i] and not skip[i + 1]:
                out.add(f"{ws[i]} {ws[i + 1]}")
        return out


def _canon_name(name):
    return re.sub(r"[\s\"'״׳\-–.,]+", "", name or "")


def _same_name(a, b):
    """Two topic names that are one name written differently. Different numbers ('התבור 44' and
    'התבור 46') are different places, never one name."""
    if re.findall(r"\d+", a or "") != re.findall(r"\d+", b or ""):
        return False
    ca, cb = _canon_name(a), _canon_name(b)
    if not ca or not cb or ca == cb:
        return bool(ca) and ca == cb
    for x, y in ((ca, cb), (cb, ca)):
        if len(x) >= 3 and (y == x + "ים" or y == x + "ות" or y == x + "י" or y == "ה" + x or y == "ו" + x
                            or x.endswith("ה") and y == x[:-1] + "ות"):
            return True
    return len(ca) >= 4 and difflib.SequenceMatcher(None, ca, cb).ratio() >= 0.86


class Model:
    """tasks: dicts with id, topic (already read through approved pairs), text, open (bool)."""

    def __init__(self, tasks):
        self.tasks = tasks
        self.reader = Reader([t["text"] for t in tasks] + [t["topic"] for t in tasks])
        self.ph = {t["id"]: self.reader.phrases(t["text"]) for t in tasks}
        self.by_topic = defaultdict(list)
        for t in tasks:
            self.by_topic[(t["topic"] or "").strip() or NO_TOPIC].append(t)
        self.df = Counter(p for t in tasks for p in self.ph[t["id"]])
        self.n = max(len(tasks), 1)
        # how a phrase is written most often, for display
        self.surface = {}
        seen = defaultdict(Counter)
        for t in tasks:
            raw = _raw_words(t["text"])
            for i, w in enumerate(raw):
                seen[self.reader.stem(w)][w] += 1
                if i + 1 < len(raw):
                    seen[f"{self.reader.stem(w)} {self.reader.stem(raw[i + 1])}"][f"{w} {raw[i + 1]}"] += 1
        self.surface = {k: c.most_common(1)[0][0] for k, c in seen.items()}
        self.topic_words = {name: set(self.reader.words(name)) for name in self.by_topic if name != NO_TOPIC}
        self.profile = {name: self._profile(name) for name in self.topic_words}

    def idf(self, p):
        return math.log((self.n + 1) / (self.df[p] + 1)) + 1

    def _profile(self, name):
        members = self.by_topic[name]
        local = Counter(p for t in members for p in self.ph[t["id"]])
        size = len(members)
        prof = {p: (c / size) * self.idf(p) for p, c in local.items() if c >= 2 or size <= 3}
        for w in self.topic_words[name]:
            prof[w] = prof.get(w, 0) + 2.0  # the topic's own words point to it strongly
        return prof

    def _position(self, text, p):
        ws = self.reader.words(text)
        parts = p.split()
        for i in range(len(ws) - len(parts) + 1):
            if ws[i:i + len(parts)] == parts:
                return i
        return len(ws)

    def show(self, p):
        return self.surface.get(p, p)

    # ---- 1. split big topics ----
    def split_proposals(self):
        names = {n for n in self.topic_words}
        out = []
        for name, members in sorted(self.by_topic.items(), key=lambda x: -len(x[1])):
            if name == NO_TOPIC or len(members) < BIG_TOPIC:
                continue
            own = self.topic_words[name]
            local = Counter(p for t in members for p in self.ph[t["id"]])
            cands = []
            for p, c in local.items():
                if c < MIN_SUB or c > 0.6 * len(members) or set(p.split()) <= own:
                    continue
                if " " not in p and len(p) <= TOO_SHORT:
                    continue
                score = c * self.idf(p) * (1.4 if " " in p else 1.0)
                if any(n != name and self.topic_words[n] == set(p.split()) for n in names):
                    score *= 3  # the phrase is a topic name the site already uses
                # among phrases covering the same tasks, the one that opens the wording reads best
                first = min(self._position(t["text"], p) for t in members if p in self.ph[t["id"]])
                cands.append((round(score, 6), -first, p))
            cands.sort(reverse=True)
            cands = [(sc, p) for sc, _, p in cands]
            taken, subs = set(), []
            for _, p in cands:
                ids = [t["id"] for t in members if p in self.ph[t["id"]] and t["id"] not in taken]
                if len(ids) < MIN_SUB:
                    continue
                # an existing topic whose name is this phrase lends its name
                label = next((n for n in names if n != name and self.topic_words[n] and self.topic_words[n] <= set(p.split())),
                             self.show(p))
                if any(s["label"] == label for s in subs):
                    continue
                subs.append({"label": label, "phrase": self.show(p), "ids": ids, "existing": label in names})
                taken.update(ids)
                if len(subs) >= MAX_SUBS:
                    break
            if subs:
                out.append({"topic": name, "size": len(members), "subs": subs})
        return out

    # ---- 2. a topic for tasks without one ----
    def lead_in(self, text):
        """'נגרות שימור : חלון לדוגמה' -> 'נגרות שימור': up to four words before a colon or a dash."""
        m = re.match(r"\s*([^:\-–.\d][^:\-–.]{1,40}?)\s*[:\-–]\s*\S", text or "")
        if not m:
            return None
        head = m.group(1).strip(" .")
        return head if 1 <= len(head.split()) <= 4 else None

    def untopiced_proposals(self, min_score=2.5):
        out = []
        for t in self.by_topic.get(NO_TOPIC, []):
            head = self.lead_in(t["text"])
            if head:
                hit = next((n for n in self.topic_words if _same_name(n, head)), None)
                out.append({"id": t["id"], "topic": hit or head, "alt": None,
                            "why": [f"הנוסח מתחיל ב\"{head}\""], "strong": True})
                continue
            # the text names a topic outright ('שינויי דיירים'): the longest such name wins
            words = set(self.reader.words(t["text"]))
            named = [n for n, w in self.topic_words.items() if w and w <= words]
            if named:
                best_name = max(named, key=lambda n: (len(self.topic_words[n]), len(self.by_topic[n])))
                out.append({"id": t["id"], "topic": best_name, "alt": None,
                            "why": [f"הנוסח מזכיר את \"{best_name}\""], "strong": True})
                continue
            ph = self.ph[t["id"]]
            scored = []
            for name, prof in self.profile.items():
                hits = [p for p in ph if p in prof]
                score = sum(prof[p] for p in hits)
                if hits:
                    scored.append((score, name, hits))
            scored.sort(key=lambda x: -x[0])
            if not scored or scored[0][0] < min_score:
                continue
            if len(scored[0][2]) < 2 and not (set(scored[0][2]) & self.topic_words[scored[0][1]]):
                continue  # one shared word that is not the topic's own name is too little
            best = scored[0]
            if len(scored) > 1 and scored[1][0] > 0.9 * best[0]:
                alt = scored[1][1]  # too close to call: show the runner-up too
            else:
                alt = None
            words = sorted(best[2], key=lambda p: -self.profile[best[1]][p])[:3]
            out.append({"id": t["id"], "topic": best[1], "alt": alt, "why": [self.show(p) for p in words], "strong": False})
        return out

    # ---- 3. one name written differently ----
    def spelling_proposals(self, known_pairs=()):
        known = {frozenset(p) for p in known_pairs}
        names = sorted((n for n in self.by_topic if n != NO_TOPIC), key=lambda n: -len(self.by_topic[n]))
        out = []
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if frozenset((a, b)) in known or not _same_name(a, b):
                    continue
                # the name used more often becomes the canonical one
                out.append({"variant": b, "canonical": a, "n_variant": len(self.by_topic[b]), "n_canonical": len(self.by_topic[a])})
        return out


def new_task_proposals(occurrences, open_by_topic, recent_meetings, min_mentions=2):
    """occurrences: (meeting_id, topic, text) of published protocol rows, topics already read through pairs.
    A topic mentioned in at least min_mentions of the latest protocols, with no open task, is proposed
    as a new task, worded as its latest mention."""
    recent = list(recent_meetings)
    order = {m: i for i, m in enumerate(recent)}
    seen, latest = defaultdict(set), {}
    for mid, topic, text in occurrences:
        if mid not in order:
            continue
        name = (topic or "").strip() or NO_TOPIC
        if name == NO_TOPIC:
            continue
        seen[name].add(mid)
        if name not in latest or order[mid] < order[latest[name][0]]:
            latest[name] = (mid, text)
    out = []
    for name, mids in seen.items():
        if len(mids) >= min_mentions and not open_by_topic.get(name):
            out.append({"topic": name, "mentions": len(mids), "text": latest[name][1] or "", "meeting_id": latest[name][0]})
    out.sort(key=lambda x: (-x["mentions"], x["topic"]))
    return out
