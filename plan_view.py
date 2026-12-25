"""A plan as pictures, for a phone: a big sheet has tens of thousands of lines, and the phone's own PDF viewer may show it
blank. The sheet is drawn once, in a process of its own, into square pictures at a few sizes, the way a map is; the screen
fetches only what it shows. The pictures are kept until their room is needed, and can always be drawn again."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import plan_reader

ROOT = None            # set by the app (a folder on the persistent disk)
TILE = 1024            # pixels on the side of one picture
LONGEST = 10240        # pixels on the long side at the closest size: small print of a big sheet can be read
SMALLEST = 1280        # the whole sheet at once
TRUE_COLOURS = 5120    # pixels on the width from which thin lines no longer hide the colours of a big sheet
STRIP = 2_600_000      # pixels drawn at once
SHARPEST = 3.0         # pixels to a point at most, so a small page is not blown up for nothing
KEEP = 120 * 1024 * 1024
CHILD_MB, LEAST_MB, SPARE_MB, CHILD_CPU, CHILD_SECONDS = 400, 110, 40, 300, 900
AGAIN_MINUTES = 60     # a sheet that could not be drawn is tried again after that: the server may have more room then
VERSION = "3"
_lock = threading.Lock()
_running = {}


def folder_of(sha, page):
    return os.path.join(ROOT, f"{sha}-{VERSION}", str(int(page)))


def state(sha, page):
    """{"pages", "levels": [{"w", "h", "ready"}] smallest first, "failed"}; None when nothing was drawn yet."""
    folder = folder_of(sha, page)
    try:
        with open(os.path.join(folder, "sheet.json"), encoding="utf-8") as fh:
            out = json.load(fh)
        if out.get("failed") and time.time() - os.path.getmtime(os.path.join(folder, "sheet.json")) > AGAIN_MINUTES * 60:
            return None
    except (OSError, ValueError):
        return None
    for i, x in enumerate(out.get("levels", [])):
        x["ready"] = os.path.exists(os.path.join(folder, f"{i}.ok"))
    return out


def finished(s):
    return bool(s) and (bool(s.get("failed")) or all(x["ready"] for x in s["levels"]))


def draw(sha, page, data_of, log):
    """Starts drawing a page unless it is drawn or being drawn now. data_of gives the file's content."""
    if finished(state(sha, page)):
        return
    with _lock:
        if _running.get((sha, page)):
            return
        if len(_running) >= 1:  # one sheet at a time; the screen asks again in a moment
            return
        _running[(sha, page)] = True

    def work():
        try:
            _draw(sha, page, data_of)
        except plan_reader.ServerBusy:
            pass  # the screen asks again
        except Exception:
            log.exception("plan page %s/%s was not drawn", sha, page)
            _failed(sha, page)
        finally:
            with _lock:
                _running.pop((sha, page), None)
    threading.Thread(target=work, name="plan-view", daemon=True).start()


def _failed(sha, page):
    os.makedirs(folder_of(sha, page), exist_ok=True)
    with open(os.path.join(folder_of(sha, page), "sheet.json"), "w", encoding="utf-8") as fh:
        json.dump({"pages": 1, "levels": [], "failed": True}, fh)


def _draw(sha, page, data_of):
    left = plan_reader.memory_left()
    if left is not None and left < LEAST_MB + SPARE_MB:
        raise plan_reader.ServerBusy(f"only {left}MB free")
    data = data_of()
    if data is None:
        raise ValueError("the file is not here")
    make_room(os.path.dirname(folder_of(sha, page)))
    os.makedirs(folder_of(sha, page), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, "file")
        with open(source, "wb") as fh:
            fh.write(data)
        del data
        done = subprocess.run([sys.executable, os.path.abspath(__file__), source, str(page), folder_of(sha, page), str(CHILD_MB if left is None else min(CHILD_MB, left - SPARE_MB))],
                              timeout=CHILD_SECONDS, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if done.returncode and not any(x["ready"] for x in (state(sha, page) or {"levels": []})["levels"]):
        raise RuntimeError(done.stderr[-300:].decode("utf-8", "replace"))
    if done.returncode:  # the closer sizes were too much: what is drawn is what there is
        s = state(sha, page)
        with open(os.path.join(folder_of(sha, page), "sheet.json"), "w", encoding="utf-8") as fh:
            json.dump({"pages": s["pages"], "levels": [{"w": x["w"], "h": x["h"]} for x in s["levels"] if x["ready"]]}, fh)


def make_room(keep):
    """Drops the sheets drawn longest ago when all of them together take too much of the disk."""
    if not os.path.isdir(ROOT):
        return
    sheets = []
    for name in os.listdir(ROOT):
        top = os.path.join(ROOT, name)
        size = sum(os.path.getsize(os.path.join(a, f)) for a, _d, files in os.walk(top) for f in files)
        sheets.append((os.path.getmtime(top), size, top))
    total = sum(s[1] for s in sheets)
    for _when, size, top in sorted(sheets):
        if total <= KEEP and shutil.disk_usage(ROOT).free > KEEP:
            break
        if top != keep:
            shutil.rmtree(top, ignore_errors=True)
            total -= size


class _Sheet:
    """A page being drawn. pdfium keeps the pictures and letters it met, and on some sheets that alone fills the memory
    there is: when it grew too much the file is opened anew, which drops all of it."""

    def __init__(self, source, page, most):
        self.source, self.page, self.most, self.doc = source, page, most, None
        self.open()

    def open(self):
        import pypdfium2 as pdfium
        if self.doc is not None:
            self.sheet.close()
            self.doc.close()
        self.doc = pdfium.PdfDocument(self.source)
        self.sheet = self.doc[self.page]
        self.size, self.pages, self.empty = self.sheet.get_size(), len(self.doc), None

    def part(self, whole, box):
        """A part of the page as a picture: whole = the size of the entire page in pixels, box = left, top, width, height
        in it. A part that is too much for the memory is drawn in two halves."""
        from PIL import Image
        try:
            out = self._render(whole, box)
        except MemoryError:
            self.open()
            left, top, wide, tall = box
            if wide < 200:
                raise
            half, out = wide // 2, Image.new("RGB", (wide, tall))
            for x, w in ((0, half), (half, wide - half)):
                out.paste(self.part(whole, (left + x, top, w, tall)), (x, 0))
        used = _data_mb()
        self.empty = used if self.empty is None else min(self.empty, used)
        if used > self.most * .55 and used > self.empty + 30:
            self.open()
        return out

    def _render(self, whole, box):
        import pypdfium2 as pdfium
        left, top, wide, tall = box
        bitmap = pdfium.PdfBitmap.new_native(wide, tall, pdfium.raw.FPDFBitmap_BGR, rev_byteorder=True)
        bitmap.fill_rect((255, 255, 255, 255), 0, 0, wide, tall)
        pdfium.raw.FPDF_RenderPageBitmap(bitmap, self.sheet, -left, -top, whole[0], whole[1], 0,
                                         pdfium.raw.FPDF_ANNOT | pdfium.raw.FPDF_REVERSE_BYTE_ORDER | pdfium.raw.FPDF_RENDER_LIMITEDIMAGECACHE)
        return bitmap.to_pil()


def _data_mb():
    """MB this process holds, by the count that its ceiling is measured in."""
    try:
        with open("/proc/self/status") as fh:
            return next(int(x.split()[1]) // 1024 for x in fh if x.startswith("VmData"))
    except (OSError, StopIteration):
        return 0


def _band(sheet, wide, high, top, tall, fine):
    """A strip of the sheet, full width. A line is never drawn thinner than one pixel, so on a small picture the lines
    would cover the colours between them: such a picture is drawn larger ('fine' times), a little at a time, and shrunk."""
    from PIL import Image
    step = max(min(STRIP // (wide * fine), TILE // 2) // fine, 1)
    out = Image.new("RGB", (wide, tall), "white")
    for y in range(0, tall, step):
        n = min(step, tall - y)
        part = sheet.part((wide * fine, high * fine), (0, (top + y) * fine, wide * fine, n * fine))
        out.paste(part if fine == 1 else part.resize((wide, n), Image.BOX), (0, y))
        del part
    return out


def _child(source, page, folder, most):
    import math
    import pypdfium2  # noqa: F401  everything is loaded before the ceiling is set
    from PIL import Image, WebPImagePlugin  # noqa: F401
    Image.preinit()
    plan_reader.limit_process(int(most), CHILD_CPU)
    sheet = _Sheet(source, int(page), int(most))
    w, h = sheet.size
    long = min(LONGEST, max(w, h) * SHARPEST)
    sides = [long]
    while sides[0] > SMALLEST * 1.3:
        sides.insert(0, sides[0] / 2)
    levels = [{"w": max(int(w * s / max(w, h)), 1), "h": max(int(h * s / max(w, h)), 1)} for s in sides]
    with open(os.path.join(folder, "sheet.json"), "w", encoding="utf-8") as fh:
        json.dump({"pages": sheet.pages, "levels": levels}, fh)
    for i, x in enumerate(levels):  # the whole sheet comes first, so there is something to look at while the rest is drawn
        fine = max(round(min(TRUE_COLOURS, levels[-1]["w"]) / x["w"]), 1)
        for row in range(math.ceil(x["h"] / TILE)):
            top, tall = row * TILE, min(TILE, x["h"] - row * TILE)
            band = _band(sheet, x["w"], x["h"], top, tall, fine)
            for col in range(math.ceil(x["w"] / TILE)):
                wide = min(TILE, x["w"] - col * TILE)
                part = band.crop((col * TILE, 0, col * TILE + wide, tall))
                part.save(os.path.join(folder, f"{i}-{col}-{row}.webp"), "WEBP", quality=70, method=2)
            del band
        open(os.path.join(folder, f"{i}.ok"), "w").close()


if __name__ == "__main__":
    _child(*sys.argv[1:])
