import hashlib
import hmac
import os

import httpx

# Unified Login (Facebook Login for Business) uses graph.facebook.com and the
# Instagram account ID in the path. Both can be changed in .env if Meta changes things.
GRAPH = os.environ.get("IG_GRAPH_URL", "https://graph.facebook.com/v21.0")


def _env(k: str) -> str:
    return os.environ.get(k, "").strip()


def _me() -> str:
    return _env("IG_ACCOUNT_ID") or "me"


def _headers():
    return {"Authorization": f"Bearer {_env('IG_ACCESS_TOKEN')}"}


def _post_message(body: dict) -> bool:
    """Tries the account ID path first, then 'me' (Meta accepts either depending on setup)."""
    ok = False
    for who in dict.fromkeys([_me(), "me"]):
        r = httpx.post(
            f"{GRAPH}/{who}/messages",
            params={"access_token": _env("IG_ACCESS_TOKEN")},
            json=body,
            timeout=20,
        )
        print("send via", who, "->", r.status_code, r.text[:300], flush=True)
        if r.status_code < 400:
            ok = True
            break
    return ok


def verify_signature(raw_body: bytes, header: str | None) -> bool:
    """Checks that the webhook really came from Meta."""
    secret = _env("IG_APP_SECRET")
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def send_dm(recipient_id: str, text: str) -> bool:
    return _post_message({"recipient": {"id": recipient_id}, "message": {"text": text}})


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
    return _post_message({"recipient": {"comment_id": comment_id}, "message": {"text": text}})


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
