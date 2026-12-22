import os
import sqlite3
import time
from contextlib import contextmanager

# On Render the disk is mounted at /var/data; set DB_PATH there so chats survive restarts.
DB_PATH = os.environ.get("DB_PATH", "data.db")


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients (
                ig_id TEXT PRIMARY KEY,
                username TEXT,
                agent_on INTEGER DEFAULT 1,
                needs_human INTEGER DEFAULT 0,
                human_reason TEXT,
                order_summary TEXT,
                last_ts REAL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ig_id TEXT,
                role TEXT,          -- client | agent | owner
                text TEXT,
                ts REAL
            );
            CREATE TABLE IF NOT EXISTS seen (
                mid TEXT PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                keyword TEXT,        -- word(s) that appear in the reel caption, helps match comments
                fabric TEXT,
                price TEXT,
                price_note TEXT,     -- e.g. "excluding shipping"; blank = default from products.yaml
                details TEXT,        -- story, sizes, anything else the agent may share
                active INTEGER DEFAULT 1,
                created_ts REAL
            );
            CREATE TABLE IF NOT EXISTS colors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER,
                name TEXT NOT NULL,
                in_stock INTEGER DEFAULT 1,
                note TEXT DEFAULT ''  -- e.g. "only 2 left"
            );
            """
        )
        # Add the follow-up column to databases created by the first version.
        try:
            c.execute("ALTER TABLE clients ADD COLUMN nudged INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass


def already_seen(mid: str) -> bool:
    if not mid:
        return False
    with conn() as c:
        try:
            c.execute("INSERT INTO seen(mid) VALUES (?)", (mid,))
            return False
        except sqlite3.IntegrityError:
            return True


def ensure_client(ig_id: str, username: str | None = None):
    with conn() as c:
        row = c.execute("SELECT ig_id FROM clients WHERE ig_id=?", (ig_id,)).fetchone()
        if not row:
            c.execute(
                "INSERT INTO clients(ig_id, username, last_ts) VALUES (?,?,?)",
                (ig_id, username, time.time()),
            )
        elif username:
            c.execute("UPDATE clients SET username=? WHERE ig_id=?", (username, ig_id))


def add_message(ig_id: str, role: str, text: str):
    with conn() as c:
        c.execute(
            "INSERT INTO messages(ig_id, role, text, ts) VALUES (?,?,?,?)",
            (ig_id, role, text, time.time()),
        )
        c.execute("UPDATE clients SET last_ts=? WHERE ig_id=?", (time.time(), ig_id))
        if role == "client":
            c.execute("UPDATE clients SET nudged=0 WHERE ig_id=?", (ig_id,))


def history(ig_id: str, limit: int = 30):
    with conn() as c:
        rows = c.execute(
            "SELECT role, text, ts FROM messages WHERE ig_id=? ORDER BY id DESC LIMIT ?",
            (ig_id, limit),
        ).fetchall()
    return list(reversed(rows))


def get_client(ig_id: str):
    with conn() as c:
        return c.execute("SELECT * FROM clients WHERE ig_id=?", (ig_id,)).fetchone()


def list_clients():
    with conn() as c:
        return c.execute(
            "SELECT * FROM clients ORDER BY needs_human DESC, last_ts DESC"
        ).fetchall()


def due_for_nudge(min_hours: float = 4, max_hours: float = 22):
    """Quiet clients whose last message was from the agent, still inside Instagram's 24h window."""
    now = time.time()
    with conn() as c:
        rows = c.execute(
            """
            SELECT c.ig_id FROM clients c
            WHERE c.agent_on=1 AND c.needs_human=0 AND COALESCE(c.nudged,0)=0
              AND (SELECT role FROM messages m WHERE m.ig_id=c.ig_id ORDER BY m.id DESC LIMIT 1)='agent'
              AND (SELECT ts FROM messages m WHERE m.ig_id=c.ig_id ORDER BY m.id DESC LIMIT 1) BETWEEN ? AND ?
              AND (SELECT COUNT(*) FROM messages m WHERE m.ig_id=c.ig_id AND m.role='client' AND m.text NOT LIKE '[comment]%') >= 1
            """,
            (now - max_hours * 3600, now - min_hours * 3600),
        ).fetchall()
    return [r["ig_id"] for r in rows]


def stats():
    with conn() as c:
        r = c.execute(
            """SELECT
                 COALESCE(SUM(needs_human),0) AS needs_you,
                 COALESCE(SUM(CASE WHEN order_summary IS NOT NULL AND order_summary!='' THEN 1 ELSE 0 END),0) AS open_orders,
                 COUNT(*) AS total
               FROM clients"""
        ).fetchone()
        today = time.time() - 24 * 3600
        handled = c.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE role='agent' AND ts>?", (today,)
        ).fetchone()["n"]
    return {**dict(r), "agent_replies_24h": handled}


# ---------- Inventory ----------


def add_product(name, keyword="", fabric="", price="", price_note="", details="", colors=()):
    with conn() as c:
        cur = c.execute(
            "INSERT INTO products(name,keyword,fabric,price,price_note,details,active,created_ts)"
            " VALUES (?,?,?,?,?,?,1,?)",
            (name, keyword, fabric, price, price_note, details, time.time()),
        )
        pid = cur.lastrowid
        for col in colors:
            if col.strip():
                c.execute(
                    "INSERT INTO colors(product_id,name,in_stock,note) VALUES (?,?,1,'')",
                    (pid, col.strip()),
                )
    return pid


def update_product(pid: int, **fields):
    allowed = {"name", "keyword", "fabric", "price", "price_note", "details", "active"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE products SET {cols} WHERE id=?", (*fields.values(), pid))


def products_with_colors(active_only: bool = True, limit: int = 30):
    with conn() as c:
        q = "SELECT * FROM products"
        if active_only:
            q += " WHERE active=1"
        q += " ORDER BY id DESC LIMIT ?"
        prods = [dict(r) for r in c.execute(q, (limit,)).fetchall()]
        for p in prods:
            p["colors"] = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM colors WHERE product_id=? ORDER BY id", (p["id"],)
                ).fetchall()
            ]
    return prods


def get_product(pid: int):
    with conn() as c:
        r = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        if not r:
            return None
        p = dict(r)
        p["colors"] = [
            dict(x)
            for x in c.execute(
                "SELECT * FROM colors WHERE product_id=? ORDER BY id", (pid,)
            ).fetchall()
        ]
    return p


def add_color(pid: int, name: str):
    if name.strip():
        with conn() as c:
            c.execute(
                "INSERT INTO colors(product_id,name,in_stock,note) VALUES (?,?,1,'')",
                (pid, name.strip()),
            )


def get_color(cid: int):
    with conn() as c:
        r = c.execute("SELECT * FROM colors WHERE id=?", (cid,)).fetchone()
    return dict(r) if r else None


def toggle_color(cid: int):
    with conn() as c:
        c.execute("UPDATE colors SET in_stock = 1 - in_stock WHERE id=?", (cid,))


def set_color_note(cid: int, note: str):
    with conn() as c:
        c.execute("UPDATE colors SET note=? WHERE id=?", (note.strip(), cid))


def delete_color(cid: int):
    with conn() as c:
        c.execute("DELETE FROM colors WHERE id=?", (cid,))


def set_flags(ig_id: str, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE clients SET {cols} WHERE ig_id=?", (*fields.values(), ig_id))


def claim(ig_id: str) -> bool:
    """Atomically pause the agent for this client. True only for the first caller."""
    with conn() as c:
        cur = c.execute("UPDATE clients SET agent_on=0 WHERE ig_id=? AND agent_on=1", (ig_id,))
        return cur.rowcount == 1
