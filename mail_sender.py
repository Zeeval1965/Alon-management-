"""Sending email for the outbox through the Gmail API.

Kept apart from gmail_reader.py on purpose: reading stays read-only, and sending uses its own
credentials with the gmail.send scope only.

Environment variables (set in Render, never in code):
  GMAIL_SEND_CLIENT_ID, GMAIL_SEND_CLIENT_SECRET, GMAIL_SEND_REFRESH_TOKEN
  or, when those are not set: GMAIL_USER + GMAIL_APP_PASSWORD (the protocol mailbox's app password),
  sent over SMTP (smtp.gmail.com:465). Render's free plan blocks SMTP; paid plans allow it.
  APP_MAIL_SEND_ENABLED   "1" enables real sending. Anything else is a dry run: nothing is sent, except invitations
                          to the application once the administrator turned them on there (app.py, invite_mail_check).
  APP_MAIL_TEST_TO        when set, every message goes to this address instead of the contact (development).
"""
import base64
import os
import smtplib
from email.message import EmailMessage

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


def build_raw(to, subject, body):
    """The message as the base64url string the Gmail API expects."""
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def access_token():
    """Short-lived access token from the send-only refresh token."""
    resp = requests.post(TOKEN_URL, data={
        "client_id": os.environ["GMAIL_SEND_CLIENT_ID"],
        "client_secret": os.environ["GMAIL_SEND_CLIENT_SECRET"],
        "refresh_token": os.environ["GMAIL_SEND_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }, timeout=20)
    resp.raise_for_status()
    return resp.json()["access_token"]


def has_mailbox():
    """Whether the details of a mailbox to send from are set (they may still be wrong: only a real send tells)."""
    e = os.environ.get
    return bool(e("GMAIL_SEND_REFRESH_TOKEN") or (e("GMAIL_USER") and e("GMAIL_APP_PASSWORD")))


def deliver(to, subject, body, enabled=False):
    """Send one message. Returns ("sent", gmail_message_id) or ("dry_run", None). `enabled` sends this one message even
    without APP_MAIL_SEND_ENABLED: for a message the administrator sends by hand after turning that on in the application.
    Raises on a network or authorization error, so the caller can retry later."""
    target = os.environ.get("APP_MAIL_TEST_TO") or to
    if not enabled and os.environ.get("APP_MAIL_SEND_ENABLED") != "1":
        return "dry_run", None
    if not os.environ.get("GMAIL_SEND_REFRESH_TOKEN") and os.environ.get("GMAIL_USER") \
            and os.environ.get("GMAIL_APP_PASSWORD"):
        return "sent", send_smtp(target, subject, body)
    resp = requests.post(SEND_URL, json={"raw": build_raw(target, subject, body)},
                         headers={"Authorization": f"Bearer {access_token()}"}, timeout=30)
    resp.raise_for_status()
    return "sent", resp.json().get("id")


def send_smtp(to, subject, body):
    """Send through Gmail SMTP with the mailbox's app password. Returns the Message-ID."""
    from email.utils import make_msgid
    user = os.environ["GMAIL_USER"]
    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid()
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, os.environ["GMAIL_APP_PASSWORD"])
        s.send_message(msg)
    return msg["Message-ID"]
