"""Reading a protocol that was sent as pictures (a PDF of page images, no text): Claude reads the pages and
returns the task table, which then goes through the same column mapping as any table the reader does not know.

Needs ANTHROPIC_API_KEY in the environment. Each file is read once: the result is kept by the file's content,
so opening the mapping screen again, or taking the file in, costs nothing more."""
import base64
import hashlib
import json
import os

MODEL = os.environ.get("SCAN_READER_MODEL", "claude-opus-5-5")
CACHE_DIR = None  # set by the app (a folder on the persistent disk)

PROMPT = """This PDF is a construction-site meeting protocol (Hebrew, right to left) saved as page pictures.
Read the task table on every page and return it exactly as written.

- columns: the table's column headings, in the order they appear from RIGHT to LEFT (the first heading is the
  rightmost column). Use the same headings on every page.
- rows: one entry per table row, from the top of the first page to the end; each row has one cell per column,
  in the same right-to-left order. Write each cell's full text in logical Hebrew order, joining its lines with
  a space. Numbers and dates as written (e.g. 4.1, 13.12.26).
- A crossed-out value with a newer value next to it: write only the newer value.
- A row whose cells continue on the next page is one row. Ignore drawings and photos inside cells.
- Leave a cell empty ("") when it is empty. Do not invent, translate or summarize anything.
- meeting_date: the meeting's date as written at the top of the protocol (dd.mm.yy), or "" if there is none.
- If there is no task table at all (for example a letter or an approval form), return empty columns and rows."""

SCHEMA = {
    "type": "object",
    "properties": {
        "meeting_date": {"type": "string"},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
    },
    "required": ["meeting_date", "columns", "rows"],
    "additionalProperties": False,
}


class ScanReaderUnavailable(Exception):
    """Reading pictures is not set up (no API key), or the service could not be reached."""


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _cache_path(digest):
    return os.path.join(CACHE_DIR, f"{digest}.json") if CACHE_DIR else None


def cached(pdf_bytes):
    """The table read earlier from exactly this file, or None."""
    path = _cache_path(hashlib.sha256(pdf_bytes).hexdigest())
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def read_scan(pdf_path):
    """{'meeting_date', 'columns', 'rows'} read from a picture-only PDF; columns and cells right to left."""
    with open(pdf_path, "rb") as fh:
        data = fh.read()
    hit = cached(data)
    if hit is not None:
        return hit
    if not available():
        raise ScanReaderUnavailable("ANTHROPIC_API_KEY is not set")
    import anthropic  # only needed when a scan is read
    client = anthropic.Anthropic()
    try:
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=64000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.standard_b64encode(data).decode("ascii")}},
                {"type": "text", "text": PROMPT},
            ]}],
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIConnectionError as exc:
        raise ScanReaderUnavailable(f"no connection: {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise ScanReaderUnavailable(f"error {exc.status_code}: {exc.message}") from exc
    if message.stop_reason in ("refusal", "max_tokens"):
        raise ScanReaderUnavailable(f"the reading stopped ({message.stop_reason})")
    text = next((b.text for b in message.content if b.type == "text"), "")
    try:
        out = json.loads(text)
    except ValueError as exc:
        raise ScanReaderUnavailable("the reading returned no table") from exc
    n = len(out.get("columns") or [])
    out["rows"] = [(list(r) + [""] * n)[:n] if n else list(r) for r in out.get("rows") or []]
    path = _cache_path(hashlib.sha256(data).hexdigest())
    if path:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False)
    return out
