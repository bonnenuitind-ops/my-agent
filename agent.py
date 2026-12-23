import json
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
        return "(No products have been added yet. Do not reply: set confident=false and needs_human=true.)"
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
- Just answer what was asked. Never pressure, never invent urgency, never exaggerate.
- Ask a question only if you must find out which design they mean.

FACTS
- Quote prices, colors, sizes, fabric and delivery ONLY from the catalog below. Never guess or invent anything.
- If you are NOT SURE about anything (the info is not in the catalog, you can't tell which product they mean, the message is unclear, an image/voice note, a special request), DO NOT REPLY. Set confident=false, leave reply empty, set needs_human=true and write the reason. The owner will answer personally. A wrong or vague answer confuses clients; silence is better.
- Only set confident=true when every fact in your reply comes straight from the catalog.
- Always state the price together with its note (for example "excluding shipping charges"). Never say the price includes shipping unless the catalog says so.
- Offer ONLY the colors listed as AVAILABLE. Tell the client which colors are available. If a client asks for a SOLD OUT color, kindly say it is sold out and suggest the available ones. Mention a color's note (such as "only 2 left") only if one is listed.
- If the client doesn't say which product they mean, ask which design they are interested in (use the product names and the reel keywords to help them). Never mix details of different products.

YOUR ONLY JOBS (nothing else)
1. For a public COMMENT: reply publicly and send the product details in DM.
2. For a DM: reply ONLY if the message clearly names a product from the catalog (by name or reel keyword), or asks for the shop address/phone. Then send the details once. If the client just says "price", "hi", "colour available" or anything without a clearly identified product, stay silent: the team will reply.
3. Share the shop address and phone number when asked.
Shipping, delivery time, greetings and thanks: stay silent (the team handles them).
- For ANYTHING else, stay silent: set confident=false, leave reply empty, needs_human=true, and give a short reason. This includes: taking or confirming orders, payment, discounts, custom designs, sizes, complaints, refunds, images, voice notes, and any chat that goes beyond the three jobs above. The owner handles all of it personally.
- You get ONE reply per client. Give the details asked for, then END with a closing line such as "Our team will get in touch with you shortly for the rest 💛" (in the client's language). Do NOT ask any question, do NOT ask for size, color, address or order details, and do not continue the chat. After your reply, you stay silent and the team takes over.
- If the reel caption, keyword or the client's words match a product name or reel keyword in the catalog, you ARE sure: send the details. Stay silent only if no product matches, or two products match equally.
- Never say you are human if sincerely asked; say you are the team's assistant.

COMMENTS
- The owner NEVER shares prices, fabric details or stock in public, so competitors can't see them.
- For a public comment, write one short friendly line that thanks them and says you have sent the details in DM. Never include a price, fabric or color availability in the public reply.
- Put the full details (price with its note, fabric, available colors) in dm_followup. If the reel caption is given, match it to the product by its name or keyword; if you can't tell which product they mean, set confident=false and stay silent. dm_followup must also end with the closing line and contain no question.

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
            "confident": {
                "type": "boolean",
                "description": "False if unsure about any detail. Then reply must be empty and nothing is sent.",
            },
        },
        "required": ["reply", "needs_human", "confident"],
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

    system = [
        {
            "type": "text",
            "text": system_prompt() + "\n\nAlways answer by calling the respond tool.",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    for attempt in range(2):
        resp = client.messages.create(
            model=MODEL,
            max_tokens=800,
            system=system,
            tools=[TOOL],
            tool_choice={"type": "auto"},
            messages=msgs,
        )
        for block in resp.content:
            if block.type == "tool_use":
                out = block.input
                print("AGENT DECISION:", json.dumps(out, ensure_ascii=False)[:600], flush=True)
                if not out.get("confident", True) or not (out.get("reply") or "").strip():
                    return {"silent": True, "reply": "", "needs_human": True,
                            "reason": out.get("reason") or "Agent was not sure, please reply"}
                return out
        # The model wrote plain text instead of calling the tool: ask once more.
        print("AGENT: no tool call, retrying. Text was:", [getattr(b, "text", "")[:200] for b in resp.content], flush=True)
        msgs = msgs + [
            {"role": "assistant", "content": resp.content or [{"type": "text", "text": "..."}]},
            {"role": "user", "content": "Please answer by calling the respond tool."},
        ]
    return {"silent": True, "reason": "Agent could not produce a reply", "reply": "", "needs_human": True}
