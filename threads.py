"""Topic threads: the tasks that belong to one main topic, in date order, with their numbered sub-items.

A task joins a thread by its topic (after approved topic pairs). A task with no topic joins a thread
only when the keyword given on the page appears in its text. Similar tasks in different threads are
suggestions for the supervisor; nothing is merged here.
"""
import datetime as dt

import search_engine
import task_hygiene


def parse_date(text):
    """Meeting dates are stored as dd.mm.yy (or dd.mm.yyyy, or ISO). Anything else gives None."""
    for fmt in ("%d.%m.%y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime((text or "").strip(), fmt).date()
        except ValueError:
            pass
    return None


def _raw(task):
    return (task.get("topic") or "").strip(), task.get("text") or ""


def _row(t, latest):
    dates = sorted({d for d in (parse_date(x) for x in t.get("dates", [])) if d})
    return {
        "task": t,
        "first": dates[0] if dates else None,
        "last": dates[-1] if dates else None,
        "trail": dates,
        "in_latest": (latest in dates) if latest else None,
        "split": task_hygiene.split_numbered(t.get("text")),
    }


def build_threads(tasks, keyword="", read=None, latest=None):
    """tasks: dicts with id, public_no, topic, text, status, assignee_text and dates (meeting date strings).
    read(task) -> (topic, text) as the approved pairs read them; defaults to the raw values.
    latest: the date of the newest published protocol. Each row gets its protocol trail (every date the
    task appears in, oldest first) and whether it is in the newest protocol (continuity).
    Returns the threads, largest first, each with rows sorted by the first protocol they appear in."""
    read = read or _raw
    kw = (keyword or "").strip()
    groups = {}
    for t in tasks:
        topic, text = read(t)
        topic = (topic or "").strip()
        if topic:
            name = topic
        elif kw and kw.lower() in (text or "").lower():
            name = kw
        else:
            continue
        groups.setdefault(name, []).append(t)
    threads = []
    for name, items in groups.items():
        rows = [_row(t, latest) for t in items]
        rows.sort(key=lambda r: (r["first"] or dt.date.max, r["task"].get("public_no") or ""))
        threads.append({"name": name, "rows": rows, "count": len(rows)})
    threads.sort(key=lambda g: (-g["count"], g["name"]))
    return threads


def suggestions(threads, read=None, threshold=0.6):
    """Similar tasks that sit in different threads, for the supervisor to decide. Never merged here."""
    read = read or _raw
    owner, records = {}, {}
    for g in threads:
        for r in g["rows"]:
            t = r["task"]
            topic, text = read(t)
            owner[t["id"]] = g["name"]
            records[t["id"]] = {**t, "topic": topic, "text": text}
    pairs = task_hygiene.similar_pairs(list(records.values()), threshold=threshold)
    return [p for p in pairs if owner.get(p["ids"][0]) != owner.get(p["ids"][1])]


def merge_groups(threads, read=None):
    """Tasks inside one thread whose text repeats (the same merge rules as the task-hygiene page).
    Returns a list of (thread name, [task ids]). Dry run: nothing is merged here."""
    read = read or _raw
    out = []
    for g in threads:
        recs = []
        for r in g["rows"]:
            t = r["task"]
            topic, text = read(t)
            recs.append({**t, "topic": topic, "text": text})
        for ids in task_hygiene.find_merge_groups(recs):
            out.append((g["name"], ids))
    return out


def keyword_thread(tasks, keyword, read=None, latest=None, words=None, occurrences=None):
    """The main thread for a keyword, one row per protocol entry that matches the search rule (every term,
    approved word pairs applied), in date order. occurrences maps a task id to (protocol date, topic, text)
    as each published protocol recorded it. A task with no matching protocol entry is shown once, with its
    current wording. Each row carries the task's latest status and responsible person.
    Returns None when no keyword is given."""
    read = read or _raw
    occurrences = occurrences or {}
    terms = search_engine.search_terms(keyword)
    if not terms:
        return None
    rows = []
    for t in tasks:
        topic, text = read(t)
        trail = sorted({d for d in (parse_date(x) for x, _, _ in occurrences.get(t["id"], [])) if d})
        hits = [(parse_date(d), otopic, otext) for d, otopic, otext in occurrences.get(t["id"], [])
                if search_engine.matches(terms, search_engine.haystack([otopic, otext], words), words)]
        if not hits and search_engine.matches(terms, search_engine.haystack([topic, text], words), words):
            hits = [(None, topic, text)]
        for date, _, body in hits:
            rows.append({
                "task": t,
                "date": date,
                "text": body,
                "split": task_hygiene.split_numbered(body),
                "trail": trail,
                "in_latest": bool(latest and date == latest),
            })
    rows.sort(key=lambda r: (r["date"] or dt.date.max, r["task"].get("public_no") or ""))
    return {"name": keyword.strip(), "rows": rows, "count": len({r["task"]["id"] for r in rows})}
