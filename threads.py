"""Topic threads: the tasks that belong to one main topic, in date order, with their numbered sub-items.

A task joins a thread by its topic (after approved topic pairs). A task with no topic joins a thread
only when the keyword given on the page appears in its text. Similar tasks in different threads are
suggestions for the supervisor; nothing is merged here.
"""
import datetime as dt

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


def build_threads(tasks, keyword="", read=None):
    """tasks: dicts with id, public_no, topic, text, status, assignee_text and dates (meeting date strings).
    read(task) -> (topic, text) as the approved pairs read them; defaults to the raw values.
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
        rows = []
        for t in items:
            dates = [d for d in (parse_date(x) for x in t.get("dates", [])) if d]
            rows.append({
                "task": t,
                "first": min(dates) if dates else None,
                "last": max(dates) if dates else None,
                "split": task_hygiene.split_numbered(t.get("text")),
            })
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
