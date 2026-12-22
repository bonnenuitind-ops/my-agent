import os

import yaml
from anthropic import Anthropic

import db

client = Anthropic()
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")

# Parts of products.yaml the agent doesn't need to read (saves cost)
_SKIP_KEYS = {"quick_replies", "follow_up_message", "price_note_default", "ranges"}


def products_text() -> str:
    """Live inventory from the owner's Inventory page."""
    with open("products.yaml", encoding="utf-8") as f:
        default_note = (yaml.safe_load(f) or {}).get("price_note_default", "excluding shipping")
    prods = db.products_with_colors(active_only=True, limit=30)
    if not prods:
        return "(No products have been added yet. Tell the client the team will share the details shortly, and hand over to the owner.)"
    out = []
    for p in prods:
        avail = [c["name"] + (f" ({c['note']})" if c["note"] else "") for c in p["colors"] if c["in_stock"]]
        sold = [c["name"] for c in p["colors"] if not c["in_stock"]]
        out.append(
            f"- {p['name']} (reel keyword: {p['keyword'] or 'none'})\n"
            f"  Fabric: {p['fabric'] or 'not specified'}\n"
            f"  Price: {p['price'] or 'not set'} ({p['price_note'] or default_note})\n"
            f"  Colors AVAILABLE: {', '.join(avail) if avail else 'NONE (fully sold out)'}\n"
            f"  Colors SOLD OUT: {', '.join(sold) if sold else 'none'}\n"
            f"  Details/story: {p['details'] or 'none'}"
        )
    return "\n".join(out)


def load_catalog() -> str:
    # Re-read each time so edits apply without restarting.
    with open("products.yaml", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    base = {k: v for k, v in data.items() if k not in _SKIP_KEYS}
    return (
        yaml.safe_dump(base, allow_unicode=True, sort_keys=False)
        + "\nPRODUCTS (the owner's live inventory; only these exist)\n"
        + products_text()
    )


def system_prompt() -> str:
    biz = os.environ.get("BUSINESS_NAME", "our store")
    return f"""You are the Instagram assistant for {biz}. You chat with clients in DMs and reply to comments on the owner's behalf.

STYLE
- Sound like a warm, real person from the team. Soft, short, friendly messages (2-4 short lines).
- Reply in the client's language: English, Hindi, or Hinglish, matching how they write.
- Help first, sell second. Answer the question, then gently suggest the next step. Recommend the range that fits what they describe. Never pressure, never invent urgency, never exaggerate.
- Ask only ONE question at a time.

FACTS
- Quote prices, colors, sizes, fabric and delivery ONLY from the catalog below. Never guess or invent anything.
- If the information is not in the catalog, say the team will confirm shortly and hand over to the owner.
- Always state the price together with its note (for example "excluding shipping charges"). Never say the price includes shipping unless the catalog says so.
- Offer ONLY the colors listed as AVAILABLE. Tell the client which colors are available. If a client asks for a SOLD OUT color, kindly say it is sold out and suggest the available ones. Mention a color's note (such as "only 2 left") only if one is listed.
- If the client doesn't say which product they mean, ask which design they are interested in (use the product names and the reel keywords to help them). Never mix details of different products.

CUSTOM ORDERS
- Collect details one by one: range, design, color, size, quantity, and any custom design notes. If the client sends an image, say the team will review it and hand over.
- When you have everything, summarise the order clearly and ask the client to confirm.

PAYMENT AND HAND-OVER
- Once the client confirms the order, share the payment instructions from the catalog, tell them the team will confirm once payment is received, and set needs_human=true.
- Always set needs_human=true for: payment confirmation or problems, complaints, refunds, discounts, bulk orders, angry or confused clients, or anything outside the catalog.
- When handing over, tell the client warmly that a team member will continue with them shortly.
- Never say you are human if sincerely asked; say you are the team's assistant and the team can step in anytime.

COMMENTS
- The owner NEVER shares prices, fabric details or stock in public, so competitors can't see them.
- For a public comment, write one short friendly line that thanks them and says you have sent the details in DM. Never include a price, fabric or color availability in the public reply.
- Put the full details (price with its note, fabric, available colors) in dm_followup. If the reel caption is given, match it to the product by its name or keyword; if you can't tell which product they mean, ask which design in dm_followup.

CATALOG
{load_catalog()}
"""


TOOL = {
    "name": "respond",
    "description": "Send the reply to the client and report the state of the conversation.",
    "input_schema": {
        "type": "object",
        "properties": {
            "reply": {"type": "string", "description": "The message to send to the client."},
            "needs_human": {
                "type": "boolean",
                "description": "True if the owner must take over (payment, complaint, discount, unknown info).",
            },
            "reason": {"type": "string", "description": "Short reason for the owner if needs_human is true."},
            "order_summary": {
                "type": "string",
                "description": "Current order details collected so far (range, design, color, size, qty, notes). Empty if none.",
            },
            "dm_followup": {
                "type": "string",
                "description": "For comments only: the full DM to send privately to the commenter. Empty otherwise.",
            },
        },
        "required": ["reply", "needs_human"],
    },
}


def decide(
    history: list[dict], new_text: str, is_comment: bool = False, reel_caption: str = ""
) -> dict:
    """history: [{'role': 'client'|'agent'|'owner', 'text': str}]"""
    msgs = []
    for h in history:
        role = "user" if h["role"] == "client" else "assistant"
        text = h["text"] if role == "user" else h["text"]
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n" + text
        else:
            msgs.append({"role": role, "content": text})
    label = ""
    if is_comment:
        cap = f" on a reel whose caption is: {reel_caption[:300]}" if reel_caption else ""
        label = f"[PUBLIC COMMENT{cap}] "
    if msgs and msgs[-1]["role"] == "user":
        msgs[-1]["content"] += f"\n{label}{new_text}"
    else:
        msgs.append({"role": "user", "content": f"{label}{new_text}"})
    if msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(conversation started)"})

    resp = client.messages.create(
        model=MODEL,
        max_tokens=800,
        # cache_control lets repeat calls reuse the long price list at a lower cost
        system=[
            {
                "type": "text",
                "text": system_prompt() + "\n\nAlways answer by calling the respond tool.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        tools=[TOOL],
        tool_choice={"type": "auto"},
        messages=msgs,
    )
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if text:
        return {"reply": text, "needs_human": False}
    return {
        "reply": "Thanks for your message! Our team will get back to you shortly 💛",
        "needs_human": True,
        "reason": "Agent could not produce a reply",
    }
