"""Free quick replies: answers common questions without calling Claude.

Edit the `quick_replies` section of products.yaml to change these.
Only used for short messages when the client has no order in progress.
"""
import re

import yaml


def _load():
    with open("products.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s]", " ", text.lower())


def match(text: str, is_new_chat: bool = True) -> str | None:
    words = _norm(text).split()
    if not words or len(words) > 8:
        return None
    padded = " " + " ".join(words) + " "
    for q in _load().get("quick_replies", []) or []:
        if q.get("new_chat_only") and not is_new_chat:
            continue
        for kw in q.get("keywords", []):
            if f" {kw.lower()} " in padded:
                return q["reply"].strip()
    return None


def follow_up_message() -> str:
    return (_load().get("follow_up_message") or "").strip()
