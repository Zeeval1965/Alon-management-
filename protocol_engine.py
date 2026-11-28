"""Protocol progress engine (core): compares each protocol with the one before it, per topic.

Pure functions only: no database, no Flask. The app feeds it meetings and task occurrences.
A meeting is a protocol; a task occurrence is one item of that protocol (task_id + topic + text).
"Open" means the task is still in the latest protocol where it appears.
"""
from collections import defaultdict


def _topic_label(raw, canonical_topic):
    key = canonical_topic(raw or "")
    return key or "ללא נושא"


def build_board(meetings, occurrences, canonical_topic):
    """meetings: [{"id", "date"}], occurrences: [{"task_id", "meeting_id", "topic", "text"}].
    canonical_topic: function that maps a raw topic to its canonical name (approved pairs applied).
    Returns one row per topic, sorted by open items (most first) then name."""
    order = sorted(meetings, key=lambda m: (m["date"] or "", m["id"]))
    index = {m["id"]: i for i, m in enumerate(order)}
    by_meeting = defaultdict(dict)  # meeting index -> {task_id: occurrence}
    seen_topic_ids = defaultdict(set)  # topic -> task ids
    for o in occurrences:
        if o["meeting_id"] not in index:
            continue
        topic = _topic_label(o["topic"], canonical_topic)
        by_meeting[index[o["meeting_id"]]].setdefault(o["task_id"], {"topic": topic, "text": o["text"]})
        seen_topic_ids[topic].add(o["task_id"])

    board = []
    last = len(order) - 1
    for topic, task_ids in seen_topic_ids.items():
        first_seen = {}
        appearances = defaultdict(int)
        for i in range(len(order)):
            for tid, occ in by_meeting[i].items():
                if occ["topic"] != topic:
                    continue
                first_seen.setdefault(tid, i)
                appearances[tid] += 1
        latest = by_meeting[last] if last >= 0 else {}
        open_now = {tid for tid, occ in latest.items() if occ["topic"] == topic}
        prev = by_meeting[last - 1] if last >= 1 else {}
        prev_ids = {tid for tid, occ in prev.items() if occ["topic"] == topic}
        new_now = {t for t in open_now if first_seen.get(t) == last}
        carried = open_now - new_now
        closed = prev_ids - open_now
        repeats = sum(1 for t in task_ids if appearances[t] >= 2)
        board.append({
            "topic": topic,
            "open": len(open_now),
            "new": len(new_now),
            "carried": len(carried),
            "closed": len(closed),
            "repeats": repeats,
            "first_meeting": order[min(first_seen.values())]["id"] if first_seen else None,
            "last_meeting": order[last]["id"] if last >= 0 else None,
        })
    board.sort(key=lambda r: (-r["open"], r["topic"]))
    return board
