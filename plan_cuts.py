"""Finding an item of a trade list by its code in a PDF, and cutting pictures out of a page. An office that writes real text in
its files marks an item as a code under the letter of its trade ('נ' over '05B'), so the item can be found by where the letters
stand. Both run in a process of their own with a ceiling on memory, like the plan viewer. Places are parts of the page's width
and height, from its top left corner as it is seen."""
import collections
import json
import os
import re
import subprocess
import sys
import tempfile

import plan_reader

CHILD_MB, LEAST_MB, SPARE_MB, CHILD_CPU, CHILD_SECONDS = 400, 110, 40, 120, 300
MOST_PAGES, MOST_CHARS = 150, 250_000
CODE = re.compile(r"\d{1,3}(?:\.\d{1,3})?[A-Z]?")
LONGEST = 1500  # pixels on the long side of a picture


class NotDone(Exception):
    """The file could not be worked on. Trying again would end the same."""


class Tight(plan_reader.ServerBusy):
    """The work ended in less memory than it may take when the server is free, so it may still succeed."""


def norm(code):
    """One name for a code however it is written: 'נ-04.1B' and '4.1b' -> '4.1B'."""
    m = CODE.search(str(code or "").upper())
    return (m.group(0).lstrip("0") or "0") if m else ""


def letter_of(code):
    m = re.match(r"\s*([א-ת])[\s\-/.]*\d", str(code or ""))
    return m.group(1) if m else ""


def _run(job, data, folder):
    left = plan_reader.memory_left()
    if left is not None and left < LEAST_MB + SPARE_MB:
        raise plan_reader.ServerBusy(f"only {left}MB free")
    most = CHILD_MB if left is None else min(CHILD_MB, left - SPARE_MB)
    with tempfile.TemporaryDirectory() as tmp:
        source, order, answer = (os.path.join(tmp, x) for x in ("file", "order", "answer"))
        with open(source, "wb") as fh:
            fh.write(data)
        with open(order, "w", encoding="utf-8") as fh:
            json.dump({**job, "folder": folder}, fh)
        try:
            done = subprocess.run([sys.executable, os.path.abspath(__file__), source, order, answer, str(most)],
                                  timeout=CHILD_SECONDS, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired:
            raise NotDone("too long") from None
        if done.returncode or not os.path.exists(answer):
            raise (Tight if most < CHILD_MB else NotDone)(done.stderr[-300:].decode("utf-8", "replace"))
        with open(answer, encoding="utf-8") as fh:
            return json.load(fh)


def find(data):
    """[{"w", "h", "codes": [[code, letter over it or '', left, top, right, bottom]]}], one for each page."""
    return _run({"do": "find"}, data, "")


def words(data, terms):
    """{term: [how many, [[page, left, top, right, bottom], the first few]]}: where words and numbers are written in a file."""
    return _run({"do": "words", "terms": terms}, data, "") if terms else {}


def cut(data, jobs, folder):
    """Cuts pictures into folder. jobs: [{"name", "page", "box": [l, t, r, b], "rings": [[x, y]], "ring": part of the width,
    "head": a box that is put over the picture, such as the heading of a table, "trim": leave out the empty margins}].
    Returns {name: [width, height]} of what was cut."""
    return _run({"do": "cut", "jobs": jobs}, data, folder) if jobs else {}


# ---------- what to cut for an item ----------

COMMON = set("""גיליון גליון הגיליון הגליון תוכנית תכנית בתוכנית בתכנית ובתכנית תוכניות תכניות התוכניות התכניות רשום רשומה כתוב כתובה מופיע מופיעה מופיעים
    נקראת נקרא כלומר ואילו אינם אינו אינה תואם תואמים הערה הערות ההערות שורה בשורת שיש אותה אותו שלה שלו אבל היא הוא הן הם שטרם מוגדר מוגדרת בטבלה ובטבלה
    בחזית ובחזית בחתך ובחתך בחתכים ובחתכים פריט פריטים הפריט הכמות המידה המידות הגובה הרוחב מספר עבור אותם מצוין מצוינת שונה שונים לעדכן שרטוט השרטוט""".split())


def terms_of(text):
    """(sure, maybe): what a remark names that may be found in the drawing itself. Sure: words in quotes, names such as ST12 and
    numbers. Maybe: its rarer words."""
    text = text.replace("\u05f4", '"')
    sure = [x.strip() for x in re.findall(r'(?<![א-ת])"([^"]{4,60})"', text)]
    rest = re.sub(r'(?<![א-ת])"[^"]*"', " ", text)
    sure += re.findall(r"(?:חתך|פריסה|פרט)\s+[א-ת]-[א-ת](?![א-ת])", rest) + re.findall(r"(?<![\w])[A-Z]{1,4}-?\d{1,4}(?![A-Za-z\d])", rest)
    sure += re.findall(r"(?<![\w\-])[א-ת]-?\d{1,3}(?![\w.])", rest) + re.findall(r"(?<![\d./:])\d{2,4}\s?[/xX*×]\s?\d{2,4}|(?<![\d./:])\d{3,4}(?![\d./:])|(?<![\d./:])[+\-]?\d{1,3}\.\d{2}(?![\d./:])", rest)
    maybe = [w for w in re.findall(r"[א-ת]{4,}", rest) if w not in COMMON]
    maybe += [w[1:] for w in maybe if w[0] in "להבושמכ" and len(w) > 4 and w[1:] not in COMMON]
    return list(dict.fromkeys(sure)), list(dict.fromkeys(maybe))


def places(found, sure, maybe, most=3):
    """[(term, how many, [page, l, t, r, b])] of the places that tell the most: what is written in few places is what was meant."""
    out = []
    for terms, many in ((sure, 12), (maybe, 4)):
        for t in sorted((t for t in terms if found.get(t) and 0 < found[t][0] <= many), key=lambda t: (found[t][0], -len(t))):
            if len(out) == most:
                break
            spot = found[t][1][0]
            if any(t in u or u in t for u, _, _ in out) or any(p[0] == spot[0] and abs(p[1] - spot[1]) < .03 and abs(p[2] - spot[2]) < .03 for _, _, p in out):
                continue
            out.append((t, found[t][0], spot))
        if len(out) > 1:
            break  # what is sure is enough
    return out

def _is(code, want):
    return norm(code) == want


def letter_in(pages, wanted):
    """The letter that a list writes over its own items, as its key plan and item sheets show it."""
    n = collections.Counter(k[1] for p in pages for k in p["codes"] if k[1] and norm(k[0]) in wanted)
    return n.most_common(1)[0][0] if n else ""


def marks(pages, want, letter):
    """[(page, x, y)] of an item's marks on a plan."""
    return [(i, (k[2] + k[4]) / 2, (k[3] + k[5]) / 2) for i, p in enumerate(pages) for k in p["codes"] if k[1] == letter and _is(k[0], want)]


def full(pages, want):
    """A code as the list itself writes it: '4.5' of a remark is the list's 4.5A, when that is the only such item."""
    have = {norm(k[0]) for p in pages for k in p["codes"]}
    longer = [c for c in have if c[:-1] == want and not c[-1].isdigit()]
    return longer[0] if want[-1:].isdigit() and not any(_is(k[0], want) and not k[1] for p in pages for k in p["codes"]) and len(longer) == 1 else want


def table_row(pages, want):
    """(page, box, box of the heading) of an item's row in the summary table: a page where codes stand one under the other."""
    for i, p in enumerate(pages):
        rows = [k for k in p["codes"] if not k[1]]
        mine = next((k for k in rows if _is(k[0], want)), None)
        if mine is None:
            continue
        column = sorted((k for k in rows if abs(k[4] - mine[4]) < .03), key=lambda k: k[3])
        if len({k[0] for k in column}) < 4:
            continue
        steps = sorted(b[3] - a[3] for a, b in zip(column, column[1:]))
        step, mid = steps[len(steps) // 2], (mine[3] + mine[5]) / 2
        aside = [k[4] for k in rows if k[4] < mine[2] - .15]
        left, right = max(aside) + .04 if aside else .02, min(mine[4] + .09, .99)
        after = next((k for k in column if k[3] > mine[3] + step * .3), None)
        low = min((after[3] + after[5]) / 2 - step / 2 if after else 1, mid + step * 2.5) if after and after[3] - mine[3] > step * 1.3 else mid + step / 2
        first = (column[0][3] + column[0][5]) / 2 - step / 2
        return i, [left, mid - step / 2, right, low], [left, max(first - step * 2.6, 0), right, first]
    return None


def item_sheet(pages, want, letter):
    """The page of a list that is all about one item, or None. A sheet may write the item's number alone, which then means the
    item with the last letter that most of the list has: '28' is 28B and not 28J."""
    ends = collections.Counter(c[-1] for c in {norm(k[0]) for p in pages for k in p["codes"]} if not c[-1:].isdigit())
    bare = want[:-1] if ends and want[-1] == ends.most_common(1)[0][0] else want
    best = None
    for i, p in enumerate(pages):
        led = [norm(k[0]) for k in p["codes"] if k[1] == letter]
        if set(led) & {want, bare} and len(set(led)) <= 2 and len({k[0] for k in p["codes"] if not k[1]}) < 4:
            rank = (len(set(led)), -i)  # a key plan of few items comes before the sheets
            best = min(best or rank, rank)
    return None if best is None else -best[1]


def around(page, x, y, wide=190, tall=150):
    """A box of that many points around a place, kept inside the page."""
    a, b = min(wide / page["w"], 1), min(tall / page["h"], 1)
    l, t = min(max(x - a / 2, 0), 1 - a), min(max(y - b / 2, 0), 1 - b)
    return [l, t, l + a, t + b]


def region(page, letter, spots):
    """A box that holds all the marks of the trade on the page, so that every floor is cut the same for each of its items."""
    xs = [(k[2] + k[4]) / 2 for k in page["codes"] if k[1] == letter] + [x for x, _ in spots]
    ys = [(k[3] + k[5]) / 2 for k in page["codes"] if k[1] == letter] + [y for _, y in spots]
    mx, my = 70 / page["w"], 70 / page["h"]
    return [max(min(xs) - mx, 0), max(min(ys) - my, 0), min(max(xs) + mx, 1), min(max(ys) + my, 1)]


# ---------- in the process apart ----------

def _seen_from(page):
    """A function from a place on the page as the file counts it to a place as it is seen (points, from the top left)."""
    import ctypes
    import pypdfium2.raw as raw
    w, h = page.get_size()
    big = 100_000

    def at(x, y):
        a, b = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page, 0, 0, big, big, 0, x, y, ctypes.byref(a), ctypes.byref(b))
        return a.value / big * w, b.value / big * h
    (x0, y0), (x1, y1), (x2, y2) = at(0, 0), at(1000, 0), at(0, 1000)
    ax, ay, bx, by = (x1 - x0) / 1000, (y1 - y0) / 1000, (x2 - x0) / 1000, (y2 - y0) / 1000
    return lambda x, y: (x0 + ax * x + bx * y, y0 + ay * x + by * y)


def _letters(page):
    """[(letter, left, top, right, bottom)] of what a code or the letter over it is made of."""
    import ctypes
    import pypdfium2.raw as raw
    text, seen, out = page.get_textpage(), _seen_from(page), []
    l, r, b, t = (ctypes.c_double() for _ in range(4))
    for i in range(min(text.count_chars(), MOST_CHARS)):
        ch = chr(raw.FPDFText_GetUnicode(text, i))
        if not (ch in "0123456789." or "A" <= ch <= "Z" or "א" <= ch <= "ת"):
            continue
        if not raw.FPDFText_GetCharBox(text, i, ctypes.byref(l), ctypes.byref(r), ctypes.byref(b), ctypes.byref(t)):
            continue
        (xa, ya), (xb, yb) = seen(l.value, b.value), seen(r.value, t.value)
        if abs(xb - xa) > .01:
            out.append((ch, min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)))
    text.close()
    return out


def codes_of(letters):
    """[(code, the letter over it or '', box)]: a code is digits, and a Latin letter or none, that stand in a line."""
    grid = collections.defaultdict(list)
    for c in letters:
        grid[int(c[1] // 8), int(c[4] // 8)].append(c)

    def near(x, y, far):
        g = int(far // 8) + 1
        for a in range(int(x // 8) - g, int(x // 8) + g + 1):
            for b in range(int(y // 8) - g, int(y // 8) + g + 1):
                yield from grid.get((a, b), ())
    same = lambda d, c, h: abs(d[4] - c[4]) < h * .25 and (d[0] == "." or abs((d[4] - d[2]) - h) < h * .3)
    out = []
    for c in letters:
        h = c[4] - c[2]
        if h < 1 or not (c[0].isdigit() or "A" <= c[0] <= "Z"):
            continue
        if any(d is not c and same(d, c, h) and -h * .3 <= d[1] - c[3] < h * .5 and d[1] > c[1] + h * .1 and (d[0].isdigit() or d[0] == "." or "A" <= d[0] <= "Z") for d in near(c[3], c[4], h * 1.5)):
            continue  # the word goes on to the right of it
        code, cur = c[0], c
        while len(code) < 9:
            before = [d for d in near(cur[1], cur[4], h * 2) if (d[0].isdigit() or d[0] == "." or "A" <= d[0] <= "Z") and same(d, c, h)
                      and -h * .3 <= cur[1] - d[3] < h * .7 and d[1] < cur[1] - h * .1]
            if not before:
                break
            cur = max(before, key=lambda d: d[3])
            code = cur[0] + code
        if not CODE.fullmatch(code):
            continue
        x = (cur[1] + c[3]) / 2
        over = [d for d in near(x, c[2], h * 3) if "א" <= d[0] <= "ת" and abs((d[1] + d[3]) / 2 - x) < h * .9 and h * .4 < (c[2] + c[4]) / 2 - (d[2] + d[4]) / 2 < h * 2.6]
        over = [d for d in over if not any(e is not d and "א" <= e[0] <= "ת" and abs(e[4] - d[4]) < h * .4 and (abs(e[1] - d[3]) < h * .35 or abs(d[1] - e[3]) < h * .35) for e in near(d[1], d[4], h * 1.5))]
        led = max(over, key=lambda d: d[4])[0] if over else ""
        in_row = lambda: any("א" <= d[0] <= "ת" and h * 1.5 < d[1] - c[3] < h * 14 and abs((d[2] + d[4]) / 2 - (c[2] + c[4]) / 2) < h * .5
                             and not any(e is not d and "א" <= e[0] <= "ת" and abs((e[2] + e[4]) / 2 - (d[2] + d[4]) / 2) < h * .5 and -h < e[1] - d[3] < h or e is not d and "א" <= e[0] <= "ת"
                                         and abs((e[2] + e[4]) / 2 - (d[2] + d[4]) / 2) < h * .5 and -h < d[1] - e[3] < h for e in near(d[1], d[4], h * 2)) for d in near(c[3], c[4], h * 15))
        if led or not code[-1].isdigit() or "." in code and in_row():  # a bare number is most often a measure, unless the letter of a trade stands in its row
            out.append((code, led, (cur[1], min(cur[2], c[2]), c[3], c[4])))
    return out


def _find(doc):
    out = []
    for i in range(min(len(doc), MOST_PAGES)):
        page = doc[i]
        w, h = page.get_size()
        found = {}
        for code, led, (l, t, r, b) in codes_of(_letters(page)):  # some files write the same mark twice in one place
            if 0 <= l < r <= w and 0 <= t < b <= h:  # what was left outside the page is not seen by anyone
                found.setdefault((code, led, round(l / 3), round(b / 3)), [code, led, *(round(v, 5) for v in (l / w, t / h, r / w, b / h))])
        out.append({"w": round(w, 1), "h": round(h, 1), "codes": list(found.values())})
        page.close()
    return out


def _variants(term):
    """A term as a file may hold it: in the order of reading or, as many drawing programs write Hebrew, as it is seen."""
    t = re.sub(r"\s", "", term)
    if not re.search("[א-ת]", t):
        return {t} | ({t.replace("X", "x"), t.replace("x", "X")} if re.search(r"\d[xX]\d", t) else set())
    return {t, re.sub(r"[\dA-Z.]+", lambda m: m.group(0)[::-1], t[::-1])}


def _words(doc, terms):
    import ctypes
    import pypdfium2.raw as raw
    out = {t: [0, []] for t in terms}
    l, r, b, t_ = (ctypes.c_double() for _ in range(4))
    for n in range(min(len(doc), MOST_PAGES)):
        page = doc[n]
        w, h = page.get_size()
        text, seen = page.get_textpage(), _seen_from(page)
        chars = [(c, i) for i in range(min(text.count_chars(), MOST_CHARS)) for c in [chr(raw.FPDFText_GetUnicode(text, i))] if c > " " and c != "\ufffe"]
        line = "".join(c for c, _ in chars)
        for term in terms:
            for v in _variants(term):
                at = line.find(v)
                while at >= 0:
                    mine, to = chars[at:at + len(v)], at + len(v)
                    whole = lambda a, z: not (a[0].isascii() and a[0].isalnum() and z[0].isascii() and z[0].isalnum() and z[1] - a[1] == 1)
                    if (at == 0 or whole(chars[at - 1], mine[0])) and (to >= len(chars) or whole(mine[-1], chars[to])):
                        boxes = []
                        for _, i in mine:
                            if raw.FPDFText_GetCharBox(text, i, ctypes.byref(l), ctypes.byref(r), ctypes.byref(b), ctypes.byref(t_)):
                                (xa, ya), (xb, yb) = seen(l.value, b.value), seen(r.value, t_.value)
                                boxes.append((min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)))
                        if boxes:
                            box = [min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes)]
                            size = max(max(x[2] - x[0], x[3] - x[1]) for x in boxes)
                            if max(box[2] - box[0], box[3] - box[1]) <= size * 1.6 * (len(v) + 2) and 0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h:
                                out[term][0] += 1
                                if len(out[term][1]) < 5:
                                    out[term][1].append([n, *(round(x, 5) for x in (box[0] / w, box[1] / h, box[2] / w, box[3] / h))])
                    at = line.find(v, at + 1)
        text.close()
        page.close()
    return out


def _cut(doc, jobs, folder):
    from PIL import Image, ImageChops, ImageDraw
    out = {}
    for job in sorted(jobs, key=lambda j: j["page"]):
        if not 0 <= job["page"] < len(doc):
            continue
        page = doc[job["page"]]
        w, h = page.get_size()
        l, t, r, b = (min(max(v, 0), 1) for v in job["box"])
        wide, tall = (r - l) * w, (b - t) * h
        if wide < 2 or tall < 2:
            continue
        scale = min(LONGEST / max(wide, tall), 5)
        draw = lambda x0, y0, x1, y1: page.render(scale=scale, crop=(x0 * w, (1 - y1) * h, (1 - x1) * w, y0 * h), rev_byteorder=True).to_pil().convert("RGB")
        im = draw(l, t, r, b)
        if job.get("rings"):
            paint, rad = Image.new("RGB", im.size, "white"), max(job.get("ring") or .01, .001) * w * scale
            spots = [((x - l) * w * scale, (y - t) * h * scale) for x, y in job["rings"]]
            pen = ImageDraw.Draw(paint)
            for x, y in spots:
                pen.ellipse((x - rad, y - rad, x + rad, y + rad), fill=(255, 222, 90))
            im = ImageChops.multiply(im, paint)
            pen = ImageDraw.Draw(im)
            for x, y in spots:
                pen.ellipse((x - rad, y - rad, x + rad, y + rad), outline=(214, 90, 0), width=max(2, int(rad / 9)))
        if job.get("trim"):
            box = ImageChops.difference(im, Image.new("RGB", im.size, "white")).getbbox()
            if box:
                im = im.crop((max(0, box[0] - 12), max(0, box[1] - 12), min(im.width, box[2] + 12), min(im.height, box[3] + 12)))
        if job.get("head"):
            top = draw(*job["head"])
            both = Image.new("RGB", (max(top.width, im.width), top.height + im.height), "white")
            both.paste(top, (0, 0))
            both.paste(im, (0, top.height))
            im = both
        path = os.path.join(folder, job["name"])
        im.save(path + ".new", "JPEG", quality=82)
        os.replace(path + ".new", path)
        out[job["name"]] = list(im.size)
        page.close()
    return out


def _child(source, order, answer, most):
    import pypdfium2 as pdfium
    from PIL import Image, JpegImagePlugin  # noqa: F401  everything is loaded before the ceiling is set
    Image.preinit()
    with open(order, encoding="utf-8") as fh:
        job = json.load(fh)
    plan_reader.limit_process(int(most), CHILD_CPU)
    doc = pdfium.PdfDocument(source)
    out = _find(doc) if job["do"] == "find" else _words(doc, job["terms"]) if job["do"] == "words" else _cut(doc, job["jobs"], job["folder"])
    with open(answer, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)


if __name__ == "__main__":
    _child(*sys.argv[1:])
