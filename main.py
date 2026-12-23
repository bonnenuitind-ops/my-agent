import asyncio
import json
import os
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

import agent, db, instagram, rules

app = FastAPI()
templates = Jinja2Templates(directory=".")
security = HTTPBasic()
db.init()


def owner_only(creds: HTTPBasicCredentials = Depends(security)):
    ok_user = secrets.compare_digest(creds.username, "owner")
    ok_pass = secrets.compare_digest(
        creds.password, os.environ.get("DASHBOARD_PASSWORD", "")
    )
    if not (ok_user and ok_pass and os.environ.get("DASHBOARD_PASSWORD")):
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


# ---------- Instagram webhook ----------


@app.get("/webhook")
def verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == os.environ.get(
        "IG_VERIFY_TOKEN", ""
    ).strip():
        return PlainTextResponse(q.get("hub.challenge", ""))
    print(
        "WEBHOOK VERIFY FAILED: mode=%r token_matches=%s (token in Meta must equal IG_VERIFY_TOKEN in Render)"
        % (q.get("hub.mode"), q.get("hub.verify_token") == os.environ.get("IG_VERIFY_TOKEN")),
        flush=True,
    )
    raise HTTPException(403)


@app.get("/health")
def health():
    keys = ["ANTHROPIC_API_KEY", "IG_ACCESS_TOKEN", "IG_ACCOUNT_ID", "IG_APP_SECRET", "IG_VERIFY_TOKEN", "DASHBOARD_PASSWORD"]
    d = {k: bool(os.environ.get(k, "").strip()) for k in keys}
    d["version"] = "pause-v3"
    return d


@app.post("/webhook")
async def receive(request: Request, bg: BackgroundTasks):
    raw = await request.body()
    if not instagram.verify_signature(raw, request.headers.get("X-Hub-Signature-256")):
        print("WEBHOOK POST REJECTED: signature mismatch. Check IG_APP_SECRET = App secret in Meta App settings > Basic", flush=True)
        raise HTTPException(403, "bad signature")
    print("WEBHOOK EVENT:", raw[:500], flush=True)
    payload = json.loads(raw)
    for entry in payload.get("entry", []):
        my_id = entry.get("id")
        for m in entry.get("messaging", []):
            bg.add_task(handle_dm, m, my_id)
        for ch in entry.get("changes", []):
            if ch.get("field") == "comments":
                bg.add_task(handle_comment, ch.get("value", {}), my_id)
    return {"ok": True}


def handle_dm(m: dict, my_id: str):
    msg = m.get("message") or {}
    sender = m.get("sender", {}).get("id")
    if msg.get("is_echo") or (sender and sender == my_id):
        # A message sent FROM the shop account. If the agent didn't write it, the owner
        # typed it in the Instagram app: pause the agent for that client.
        client = m.get("recipient", {}).get("id")
        etext = (msg.get("text") or "").strip()
        if client and etext:
            time.sleep(4)  # let the agent finish logging its own message first
            if db.get_client(client):
                known = {r["text"].strip() for r in db.history(client, 10) if r["role"] in ("agent", "owner")}
                if etext not in known:
                    db.add_message(client, "owner", etext)
                    db.set_flags(client, agent_on=0)
        return
    if not sender:
        return
    if db.already_seen(msg.get("mid", "")):
        return
    text = msg.get("text")
    if not text:
        # Screenshots, shared reels, voice notes: the agent never answers these. The owner does.
        db.ensure_client(sender)
        db.add_message(sender, "client", "[Client sent an image/shared reel/voice note]")
        db.set_flags(sender, needs_human=1, human_reason="Client sent an image/reel. Please reply")
        return
    db.ensure_client(sender)
    hist = [{"role": r["role"], "text": r["text"]} for r in db.history(sender)]
    db.add_message(sender, "client", text)
    c = db.get_client(sender)
    if not c["agent_on"]:
        db.set_flags(sender, needs_human=1, human_reason="Agent is paused; client wrote")
        return
    if not db.claim(sender):  # paused first, so a quick second message can't get a second reply
        return
    try:
        out = agent.decide(hist, text)
    except Exception as e:  # never leave a client hanging silently
        print("agent error:", e)
        db.set_flags(sender, needs_human=1, human_reason="Agent error, please reply")
        return
    if out.get("silent"):
        apply_flags(sender, out)
        db.set_flags(sender, agent_on=1)  # not sure: stay open for a later clear message
        return
    send_and_log(sender, out)
    _hand_to_team(sender)  # one reply only; the team continues


def _hand_to_team(ig_id: str):
    db.set_flags(ig_id, agent_on=0, needs_human=1, human_reason="Details sent. Team to follow up")


def handle_comment(v: dict, my_id: str):
    cid = v.get("id")
    text = v.get("text") or ""
    frm = v.get("from", {})
    uid, uname = frm.get("id"), frm.get("username")
    if not cid or not uid or uid == my_id or db.already_seen("c" + cid):
        return
    db.ensure_client(uid, uname)
    hist = [{"role": r["role"], "text": r["text"]} for r in db.history(uid)]
    db.add_message(uid, "client", f"[comment] {text}")
    if not db.claim(uid):
        return
    media_id = (v.get("media") or {}).get("id")
    caption = instagram.get_media_caption(media_id) if media_id else ""
    try:
        out = agent.decide(hist, text, is_comment=True, reel_caption=caption)
    except Exception as e:
        print("agent error:", e)
        db.set_flags(uid, agent_on=1)
        return
    if out.get("silent"):
        apply_flags(uid, out)
        db.set_flags(uid, agent_on=1)
        return
    instagram.reply_to_comment(cid, out["reply"])
    db.add_message(uid, "agent", f"[public reply] {out['reply']}")
    dm = out.get("dm_followup")
    if dm and instagram.send_private_reply(cid, dm):
        db.add_message(uid, "agent", dm)
    apply_flags(uid, out)
    _hand_to_team(uid)


def apply_flags(ig_id: str, out: dict):
    fields = {}
    if out.get("needs_human"):
        fields["needs_human"] = 1
        fields["human_reason"] = out.get("reason") or "Agent asked for you"
    if out.get("order_summary"):
        fields["order_summary"] = out["order_summary"]
    db.set_flags(ig_id, **fields)


def send_and_log(ig_id: str, out: dict):
    if out.get("silent"):
        apply_flags(ig_id, out)
        return False
    sent = instagram.send_dm(ig_id, out["reply"])
    if sent:
        db.add_message(ig_id, "agent", out["reply"])
    apply_flags(ig_id, out)
    return sent


# ---------- Follow-up for quiet clients ----------


def run_nudges():
    msg = rules.follow_up_message()
    if not msg:
        return
    hour = datetime.now(ZoneInfo("Asia/Kolkata")).hour
    if not 9 <= hour < 21:  # don't message clients at night
        return
    for ig_id in db.due_for_nudge():
        db.set_flags(ig_id, nudged=1)  # mark first so we never send it twice
        if instagram.send_dm(ig_id, msg):
            db.add_message(ig_id, "agent", msg)


async def nudge_loop():
    while True:
        await asyncio.sleep(600)
        try:
            await asyncio.to_thread(run_nudges)
        except Exception as e:
            print("nudge error:", e)


@app.on_event("startup")
async def start_background():
    asyncio.create_task(nudge_loop())


# ---------- Owner inbox ----------


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(owner_only)])
def inbox(request: Request):
    return templates.TemplateResponse(
        request, "inbox.html", {"clients": db.list_clients(), "stats": db.stats()}
    )


# ---------- Inventory (products, colors, availability) ----------


def _back(back: int | None):
    return RedirectResponse(f"/products/{back}" if back else "/products", status_code=303)


@app.get("/products", response_class=HTMLResponse, dependencies=[Depends(owner_only)])
def products_page(request: Request):
    return templates.TemplateResponse(
        request, "products.html", {"products": db.products_with_colors(True, 50)}
    )


@app.get("/products/new", response_class=HTMLResponse, dependencies=[Depends(owner_only)])
def product_new(request: Request):
    return templates.TemplateResponse(request, "product_form.html", {"p": None})


@app.post("/products", dependencies=[Depends(owner_only)])
def product_create(
    name: str = Form(...),
    keyword: str = Form(""),
    fabric: str = Form(""),
    price: str = Form(""),
    price_note: str = Form(""),
    details: str = Form(""),
    colors: str = Form(""),
):
    db.add_product(
        name.strip(), keyword.strip(), fabric.strip(), price.strip(),
        price_note.strip(), details.strip(), colors.split(","),
    )
    return RedirectResponse("/products", status_code=303)


@app.get("/products/{pid}", response_class=HTMLResponse, dependencies=[Depends(owner_only)])
def product_edit(request: Request, pid: int):
    p = db.get_product(pid)
    if not p:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "product_form.html", {"p": p})


@app.post("/products/{pid}", dependencies=[Depends(owner_only)])
def product_update(
    pid: int,
    name: str = Form(...),
    keyword: str = Form(""),
    fabric: str = Form(""),
    price: str = Form(""),
    price_note: str = Form(""),
    details: str = Form(""),
):
    db.update_product(
        pid, name=name.strip(), keyword=keyword.strip(), fabric=fabric.strip(),
        price=price.strip(), price_note=price_note.strip(), details=details.strip(),
    )
    return RedirectResponse(f"/products/{pid}", status_code=303)


@app.post("/products/{pid}/archive", dependencies=[Depends(owner_only)])
def product_archive(pid: int):
    db.update_product(pid, active=0)
    return RedirectResponse("/products", status_code=303)


@app.post("/products/{pid}/color", dependencies=[Depends(owner_only)])
def color_add(pid: int, name: str = Form(...)):
    db.add_color(pid, name)
    return RedirectResponse(f"/products/{pid}", status_code=303)


@app.post("/color/{cid}/toggle", dependencies=[Depends(owner_only)])
def color_toggle(cid: int, back: int | None = None):
    db.toggle_color(cid)
    return _back(back)


@app.post("/color/{cid}/note", dependencies=[Depends(owner_only)])
def color_note(cid: int, note: str = Form(""), back: int | None = None):
    db.set_color_note(cid, note)
    return _back(back)


@app.post("/color/{cid}/delete", dependencies=[Depends(owner_only)])
def color_delete(cid: int, back: int | None = None):
    db.delete_color(cid)
    return _back(back)


# ---------- Chats ----------


@app.get("/chat/{ig_id}", response_class=HTMLResponse, dependencies=[Depends(owner_only)])
def chat(request: Request, ig_id: str):
    c = db.get_client(ig_id)
    if not c:
        raise HTTPException(404)
    return templates.TemplateResponse(
        request, "chat.html", {"c": c, "msgs": db.history(ig_id, 200)}
    )


@app.post("/chat/{ig_id}/send", dependencies=[Depends(owner_only)])
def owner_send(ig_id: str, text: str = Form(...)):
    text = text.strip()
    if text and instagram.send_dm(ig_id, text):
        db.add_message(ig_id, "owner", text)
        db.set_flags(ig_id, agent_on=0)  # you took over; agent stays quiet
    return RedirectResponse(f"/chat/{ig_id}", status_code=303)


@app.post("/chat/{ig_id}/toggle", dependencies=[Depends(owner_only)])
def toggle(ig_id: str):
    c = db.get_client(ig_id)
    db.set_flags(ig_id, agent_on=0 if c["agent_on"] else 1)
    return RedirectResponse(f"/chat/{ig_id}", status_code=303)


@app.post("/chat/{ig_id}/resolve", dependencies=[Depends(owner_only)])
def resolve(ig_id: str):
    db.set_flags(ig_id, needs_human=0, human_reason=None)
    return RedirectResponse(f"/chat/{ig_id}", status_code=303)
