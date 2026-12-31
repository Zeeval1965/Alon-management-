"""Reading the protocol mailbox over IMAP without losing a mail and without loading it whole.

Everything is read with BODY.PEEK, so looking at a mail never marks it as read: the intake marks it only after the result
is saved. Of a mail with heavy photos only the headers and the PDF files are brought, never the photos."""
import datetime as dt
import hashlib
from email import message_from_bytes
from email.header import decode_header, make_header

MAX_PARTS = 80  # a mail is never walked further than this
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _section(M, num, what):
    """The bytes of one section of a mail, b'' when the mail has no such section."""
    typ, data = M.fetch(num, f"(BODY.PEEK[{what}])")
    if typ not in (None, "OK"):
        return b""
    return next((x[1] for x in data or [] if isinstance(x, tuple)), b"") or b""


def headers(M, num):
    """(the mail's headers as sent, the same as a message, its id). A mail with no Message-ID gets a fixed one made of its headers."""
    raw = _section(M, num, "HEADER")
    if not raw:
        raise OSError("the mail's headers could not be read")
    msg = message_from_bytes(raw)
    return raw, msg, (msg.get("Message-ID") or "").strip() or "no-id-" + hashlib.sha1(raw).hexdigest()


def pdf_parts(M, num, head):
    """[(file name, bytes)] of the PDF files attached to a mail, forwarded mails inside it included."""
    out, seen = [], [0]

    def take(path, raw, mime):
        name = str(make_header(decode_header(mime.get_filename() or "")))
        if name.lower().endswith(".pdf"):
            whole = message_from_bytes(raw.rstrip(b"\r\n") + b"\r\n\r\n" + _section(M, num, path))
            out.append((name, whole.get_payload(decode=True) or b""))

    def walk(prefix):
        i = 0
        while seen[0] < MAX_PARTS:
            i, seen[0] = i + 1, seen[0] + 1
            path = f"{prefix}{i}"
            raw = _section(M, num, path + ".MIME")
            if not raw.strip():
                return
            mime = message_from_bytes(raw)
            if mime.get_content_maintype() == "multipart" or mime.get_content_type() == "message/rfc822":
                walk(path + ".")
            else:
                take(path, raw, mime)

    msg = message_from_bytes(head)
    if msg.get_content_maintype() == "multipart":
        walk("")
    else:
        take("1", head, msg)
    return out


def to_look_at(M, days):
    """[(number, was it already read)]: every unread mail, and those of the last days that somebody has opened."""
    unread = M.search(None, "UNSEEN")[1][0].split()
    day = dt.date.today() - dt.timedelta(days=days)
    recent = M.search(None, "SINCE", f"{day.day}-{MONTHS[day.month - 1]}-{day.year}")[1][0].split()
    return [(n, False) for n in unread] + [(n, True) for n in recent if n not in set(unread)]
