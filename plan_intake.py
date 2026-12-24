"""How the intake of plans is going: every file found in the site's Drive folder or uploaded is one row of plan_intake, from the
moment it is known until it is read, so a big batch shows how much is done, how fast it goes and what did not get in."""
import datetime as dt
import json

import plan_docs as P

# found: waits to be fetched from Drive; reading: waits to be read, or is read now; read; unread: is in the app, its details were
# not read; same: the same content is already here; failed: did not get in; skipped: a kind of file that is not taken
OPEN = ("found", "reading")
SAME_BATCH_MINUTES = 60   # files that come within this time of the last one belong to the same batch
PACE_MINUTES = 30         # the pace is measured over the last half hour
STUCK_MINUTES = 15        # nothing moved for this long while files wait: say so
BIG_BATCH = 10            # from here on a file the reading service did not answer for is tried again by itself
MAX_TRIES = 3
SLOW_MINUTES = 4          # most files are read in a minute or two: from here on the screen says what one waits for


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _ago(minutes):
    return (dt.datetime.now() - dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")


def batch_of(site_id):
    """The batch a file found now belongs to."""
    last = P.db().execute("SELECT COALESCE(MAX(batch),0) FROM plan_intake WHERE site_id=?", (site_id,)).fetchone()[0]
    if not last:
        return 1
    alive = P.db().execute("SELECT 1 FROM plan_intake WHERE site_id=? AND batch=? AND (state IN ('found','reading') OR COALESCE(done_at,found_at)>=?) LIMIT 1",
                           (site_id, last, _ago(SAME_BATCH_MINUTES))).fetchone()
    return last if alive else last + 1


def add(site_id, name, source, state="found", why="", path="", discipline="", file_id=None, md5=None):
    """One more file that is known. Returns its row's id."""
    return P.db().execute(
        "INSERT INTO plan_intake(site_id, batch, source, name, path, discipline, file_id, md5, state, why, found_at, done_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (site_id, batch_of(site_id), source, name, path, discipline, file_id, md5, state, why, now(), None if state in OPEN else now())).lastrowid


def taken(row_id, what, info):
    """What P.ingest answered for the file: it waits to be read, is already here, or did not get in."""
    if what == "new":
        P.db().execute("UPDATE plan_intake SET state='reading', edition_id=?, why='' WHERE id=?", (info, row_id))
    else:
        state, why = ("failed", info or "הקובץ לא התקבל. ננסה שוב בסריקה הבאה") if what == "refused" else ("same", "")
        P.db().execute("UPDATE plan_intake SET state=?, why=?, edition_id=?, done_at=? WHERE id=?",
                       (state, why, None if what == "refused" else info, now(), row_id))


def was_read(edition_id, trouble=""):
    P.db().execute("UPDATE plan_intake SET state=?, why=?, done_at=? WHERE edition_id=? AND state='reading'",
                   ("unread" if trouble else "read", trouble, now(), edition_id))


def try_later(edition_id):
    """The reading service did not answer. In a big batch the file waits and is tried again, a few times, before a person is asked."""
    r = P.db().execute("""SELECT i.id, i.tries, (SELECT COUNT(*) FROM plan_intake x WHERE x.site_id=i.site_id AND x.batch=i.batch) n
                          FROM plan_intake i WHERE i.edition_id=? AND i.state='reading'""", (edition_id,)).fetchone()
    if r is None or r["n"] < BIG_BATCH or r["tries"] + 1 >= MAX_TRIES:
        return False
    P.db().execute("UPDATE plan_intake SET tries=tries+1 WHERE id=?", (r["id"],))
    return True


def retry(site_id):
    """Everything of the last batch that did not work, once more. Returns (how many files are read again, whether Drive has to be scanned)."""
    d = P.db()
    last = d.execute("SELECT MAX(batch) FROM plan_intake WHERE site_id=?", (site_id,)).fetchone()[0]
    ids = [r[0] for r in d.execute("""SELECT i.edition_id FROM plan_intake i JOIN plan_editions e ON e.id=i.edition_id
                                      WHERE i.site_id=? AND i.batch=? AND i.state='unread' AND e.state='review'""", (site_id, last))]
    for eid in ids:
        d.execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, doc_id=NULL WHERE id=?", (eid,))
        d.execute("UPDATE plan_intake SET state='reading', why='', tries=0, done_at=NULL WHERE edition_id=?", (eid,))
    drive = [r[0] for r in d.execute("SELECT file_id FROM plan_intake WHERE site_id=? AND batch=? AND state='failed' AND file_id IS NOT NULL", (site_id, last))]
    for f in drive:
        d.execute("DELETE FROM plan_drive_seen WHERE site_id=? AND file_id=? AND edition_id IS NULL", (site_id, f))
    P.end_pause()
    d.commit()
    return len(ids), bool(drive)


# ---------- the numbers of the screen ----------

def _clock(when):
    """A server time as the clock on the wall in Israel."""
    try:
        from zoneinfo import ZoneInfo
        when = when.astimezone(ZoneInfo("Asia/Jerusalem"))
    except Exception:  # no time zone data on this machine: the server's own clock
        pass
    return when


def time_left(minutes):
    """'כ-20 דקות', 'כשעה וחצי', 'כ-5 שעות', 'כיומיים'."""
    if minutes < 5:
        return "כמה דקות"
    if minutes < 55:
        return f"כ-{5 * round(minutes / 5)} דקות"
    halves = round(minutes / 30)
    if halves < 48:
        h, half = divmod(halves, 2)
        words = "כשעה" if h == 1 else "כשעתיים" if h == 2 else f"כ-{h} שעות"
        return words + (" וחצי" if half else "")
    days = round(minutes / 1440)
    return "כיום" if days <= 1 else "כיומיים" if days == 2 else f"כ-{days} ימים"


def pace(rows, at=None):
    """Files read an hour, over the last half hour of the batch; None while there is too little to measure by."""
    at = at or dt.datetime.now()
    done = [dt.datetime.fromisoformat(r["done_at"]) for r in rows if r["state"] in ("read", "unread") and r["done_at"]]
    if not done:
        return None
    start = max(min(dt.datetime.fromisoformat(r["found_at"]) for r in rows if r["found_at"]), at - dt.timedelta(minutes=PACE_MINUTES))
    n, minutes = sum(1 for x in done if x >= start), (at - start).total_seconds() / 60
    return n / minutes * 60 if n >= 3 and minutes >= 1 else None


def _slow(r, at):
    """Why a file is still not read, in words, once it takes longer than usual; '' before that. The time it says is when
    the file goes to a person at the latest."""
    if r["now_state"] != "reading":
        return ""
    when = lambda text, minutes: _clock(dt.datetime.fromisoformat(text) + dt.timedelta(minutes=minutes)).strftime("%H:%M")
    if r["wait_since"]:
        return f"מחכה לזיכרון פנוי בשרת. אם לא יתפנה עד {when(r['wait_since'], P.WAIT_LIMIT_MINUTES)}, יעבור לבדיקה ידנית"
    if not r["read_started"]:
        return ""
    past = (at - dt.datetime.fromisoformat(r["read_started"])).total_seconds() / 60
    most = P.plan_reader.CHILD_SECONDS // 60
    if past >= most:  # nobody reads it now: _claim takes it when its time comes
        again = when(r["read_started"], P.STALE_READ_MINUTES)
        return f"הקריאה לא הצליחה, ניסיון {r['tries'] + 1} מתוך {MAX_TRIES} אחרי {again}" if r["tries"] else f"הקריאה נקטעה, ותתחיל שוב אחרי {again}"
    return f"בקריאה מאז {when(r['read_started'], 0)}. אם לא תסתיים עד {when(r['read_started'], most)}, יעבור לבדיקה ידנית" if past >= SLOW_MINUTES else ""


def progress(site_id):
    """The last batch of the site in numbers, or None when nothing was ever taken in this way."""
    d = P.db()
    last = d.execute("SELECT MAX(batch) FROM plan_intake WHERE site_id=?", (site_id,)).fetchone()[0]
    if last is None:
        return None
    rows = d.execute("""SELECT i.*, e.state AS now_state, e.fields, e.reasons, e.title AS e_title, e.file_path, e.read_started, e.wait_since FROM plan_intake i LEFT JOIN plan_editions e ON e.id=i.edition_id
                        WHERE i.site_id=? AND i.batch=? ORDER BY i.id""", (site_id, last)).fetchall()
    of = lambda *states: [r for r in rows if r["state"] in states]
    wanted = [r for r in rows if r["state"] != "skipped"]
    left, at = of(*OPEN), dt.datetime.now()
    moved = max((r["done_at"] or r["found_at"] for r in rows), default="")
    speed = pace(rows, at)
    out = {"batch": last, "total": len(wanted), "done": len(wanted) - len(left), "left": len(left), "found": len(of("found")), "reading": len(of("reading")),
           "same": len(of("same")), "failed": len(of("failed")), "pct": int(100 * (len(wanted) - len(left)) / len(wanted)) if wanted else 100,
           "started": _clock(dt.datetime.fromisoformat(rows[0]["found_at"])), "moved": _clock(dt.datetime.fromisoformat(moved)), "at": _clock(at),
           "speed": max(round(speed), 1) if speed else None, "left_words": "", "until": None, "stuck": bool(left) and moved < _ago(STUCK_MINUTES)}
    out["slow"] = [{"name": r["name"], "why": why} for r in left for why in [_slow(r, at)] if why]
    if left and speed and not out["stuck"] and len(out["slow"]) < len(left):  # the pace says nothing about files that are held up
        minutes = len(left) / speed * 60
        out.update(left_words=time_left(minutes), until=_clock(at + dt.timedelta(minutes=minutes)))
    live = [r["now_state"] for r in rows if r["state"] in ("read", "unread")]
    out["states"] = {k: live.count(k) for k in ("review", "pending", "current", "replaced", "rejected")}
    # one confirmed file of an office lets in the rest of that office's files: the quickest thing a person can do now
    offices = {}
    for r in rows:
        if r["now_state"] == "review" and any(x[0] == "office" for x in json.loads(r["reasons"] or "[]")):
            office = json.loads(r["fields"] or "{}").get("office") or ""
            if office:
                offices.setdefault(P.office_key(office), {"office": office, "edition_id": r["edition_id"], "n": 0})["n"] += 1
    out["offices"] = sorted(offices.values(), key=lambda x: -x["n"])
    trades = {}
    for r in wanted:
        name = json.loads(r["fields"] or "{}").get("discipline") or r["discipline"] or "עוד לא ידוע"
        t = trades.setdefault(name, {"name": name, "n": 0, "done": 0})
        t["n"] += 1
        t["done"] += r["state"] not in OPEN
    out["trades"] = sorted(trades.values(), key=lambda t: (t["name"] == "עוד לא ידוע", -t["n"]))
    out["bad"] = [{"name": r["name"], "path": r["path"], "why": r["why"], "edition_id": r["edition_id"] if r["now_state"] == "review" else None} for r in of("failed", "unread")
                  if r["state"] == "failed" or r["now_state"] == "review"]
    kinds = {}
    for r in of("skipped"):
        kinds.setdefault(r["why"], []).append(r["name"])
    out["skipped"] = [{"why": k, "names": v} for k, v in kinds.items()]
    out["last"] = [{"title": r["e_title"] or r["name"], "discipline": json.loads(r["fields"] or "{}").get("discipline") or "", "state": r["now_state"], "edition_id": r["edition_id"],
                    "at": _clock(dt.datetime.fromisoformat(r["done_at"]))}
                   for r in sorted((r for r in of("read", "unread") if r["now_state"]), key=lambda r: r["done_at"], reverse=True)[:6]]
    out["drive_only"] = sum(1 for r in rows if r["now_state"] and not r["file_path"])
    pause = P.reader_paused_until()
    out["paused_why"] = P.pause_why() if pause else ""
    out["paused"] = _clock(dt.datetime.fromisoformat(pause)) if pause and left else None
    return out
