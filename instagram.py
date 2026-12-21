import hashlib
import hmac
import os

import httpx

# Unified Login (Facebook Login for Business) uses graph.facebook.com and the
# Instagram account ID in the path. Both can be changed in .env if Meta changes things.
GRAPH = os.environ.get("IG_GRAPH_URL", "https://graph.facebook.com/v21.0")


def _me() -> str:
    return os.environ.get("IG_ACCOUNT_ID") or "me"


def _headers():
    return {"Authorization": f"Bearer {os.environ['IG_ACCESS_TOKEN']}"}


def verify_signature(raw_body: bytes, header: str | None) -> bool:
    secret = os.environ.get("IG_APP_SECRET", "").strip()

    if not secret or not header:
        return False

    signature = header.strip()

    if not signature.startswith("sha256="):
        return False

    expected = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256
    ).hexdigest()

    received = signature.removeprefix("sha256=")

    return hmac.compare_digest(expected, received)


def send_dm(recipient_id: str, text: str) -> bool:
    r = httpx.post(
        f"{GRAPH}/{_me()}/messages",
        headers=_headers(),
        json={"recipient": {"id": recipient_id}, "message": {"text": text}},
        timeout=20,
    )
    if r.status_code >= 400:
        print("send_dm failed:", r.status_code, r.text)
    return r.status_code < 400


def get_media_caption(media_id: str) -> str:
    """Caption of the reel/post a comment was written on (helps match the product)."""
    try:
        r = httpx.get(
            f"{GRAPH}/{media_id}",
            headers=_headers(),
            params={"fields": "caption"},
            timeout=15,
        )
        if r.status_code < 400:
            return r.json().get("caption", "") or ""
    except Exception as e:
        print("get_media_caption failed:", e)
    return ""


def send_private_reply(comment_id: str, text: str) -> bool:
    """Opens a DM with someone who commented (allowed once per comment, within 7 days)."""
    r = httpx.post(
        f"{GRAPH}/{_me()}/messages",
        headers=_headers(),
        json={"recipient": {"comment_id": comment_id}, "message": {"text": text}},
        timeout=20,
    )
    if r.status_code >= 400:
        print("send_private_reply failed:", r.status_code, r.text)
    return r.status_code < 400


def reply_to_comment(comment_id: str, text: str) -> bool:
    r = httpx.post(
        f"{GRAPH}/{comment_id}/replies",
        headers=_headers(),
        data={"message": text},
        timeout=20,
    )
    if r.status_code >= 400:
        print("reply_to_comment failed:", r.status_code, r.text)
    return r.status_code < 400
