"""Sending email for the outbox through the Gmail API.

Kept apart from gmail_reader.py on purpose: reading stays read-only, and sending uses its own
credentials with the gmail.send scope only.

Environment variables (set in Render, never in code):
  GMAIL_SEND_CLIENT_ID, GMAIL_SEND_CLIENT_SECRET, GMAIL_SEND_REFRESH_TOKEN
  APP_MAIL_SEND_ENABLED   "1" enables real sending. Anything else is a dry run: nothing is sent.
  APP_MAIL_TEST_TO        when set, every message goes to this address instead of the contact (development).
"""
import base64
import os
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


def deliver(to, subject, body):
    """Send one message. Returns ("sent", gmail_message_id) or ("dry_run", None).
    Raises on a network or authorization error, so the caller can retry later."""
    target = os.environ.get("APP_MAIL_TEST_TO") or to
    if os.environ.get("APP_MAIL_SEND_ENABLED") != "1":
        return "dry_run", None
    resp = requests.post(SEND_URL, json={"raw": build_raw(target, subject, body)},
                         headers={"Authorization": f"Bearer {access_token()}"}, timeout=30)
    resp.raise_for_status()
    return "sent", resp.json().get("id")
