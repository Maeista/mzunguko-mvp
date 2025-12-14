"""Mzunguko WhatsApp MVP Backend - Phase 1 (Production-safe)
Africa Mitaa Digital Services (Pty) Ltd
Support: +27 82 000 0000

Notes:
- All currency stored in cents.
- WhatsApp Cloud API integration included.
- Rate limiting is in-memory (MVP).
"""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from collections import defaultdict

import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

# =============================================================================
# CONFIG
# =============================================================================

DB_PATH = os.environ.get("MZ_DB_PATH", "mzunguko.db")

WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_VERIFY_TOKEN = os.environ.get("WHATSAPP_VERIFY_TOKEN", "mzunguko-verify-token")

ENABLE_RATE_LIMITING = os.environ.get("ENABLE_RATE_LIMITING", "true").lower() == "true"
DEBUG = os.environ.get("DEBUG", "false").lower() == "true"

SUPERADMIN_PHONE = os.environ.get("SUPERADMIN_PHONE", "")
SUPERADMIN_NAME = os.environ.get("SUPERADMIN_NAME", "System_Admin")

SUPPORT_PHONE = "+27 82 000 0000"

ROLE_TRADER = "trader"
ROLE_COMMUNITY = "community_member"
ROLE_DIGITAL_AGENT = "digital_agent"
ROLE_SUPPORT = "support_agent"
ROLE_ADMIN = "admin"
ROLE_SUPERADMIN = "superadmin"

VALID_ROLES = {ROLE_TRADER, ROLE_COMMUNITY, ROLE_DIGITAL_AGENT, ROLE_SUPPORT, ROLE_ADMIN, ROLE_SUPERADMIN}
SELF_REGISTER_ROLES = {ROLE_TRADER, ROLE_COMMUNITY}

# =============================================================================
# LOGGING
# =============================================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler("mzunguko.log"), logging.StreamHandler()],
)
logger = logging.getLogger("mzunguko")

# =============================================================================
# APP
# =============================================================================

app = FastAPI(title="Mzunguko WhatsApp MVP Backend", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =============================================================================
# WHATSAPP CLIENT
# =============================================================================

class WhatsAppClient:
    def __init__(self) -> None:
        self.access_token = WHATSAPP_ACCESS_TOKEN
        self.phone_number_id = WHATSAPP_PHONE_NUMBER_ID
        self.base_url = "https://graph.facebook.com/v17.0"

    def is_configured(self) -> bool:
        return bool(self.access_token and self.phone_number_id)

    def send_message(self, to_number: str, message: str, reply_to: Optional[str] = None) -> bool:
        if not self.is_configured():
            logger.warning(f"WhatsApp API not configured. Would send to {to_number}: {message[:120]}...")
            if DEBUG:
                logger.info(f"[DEBUG MESSAGE]\n{message}")
            return False

        url = f"{self.base_url}/{self.phone_number_id}/messages"
        headers = {"Authorization": f"Bearer {self.access_token}", "Content-Type": "application/json"}
        payload: Dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to_number,
            "type": "text",
            "text": {"body": message},
        }
        if reply_to:
            payload["context"] = {"message_id": reply_to}

        try:
            r = requests.post(url, headers=headers, json=payload, timeout=10)
            r.raise_for_status()
            logger.info(f"✓ WhatsApp message sent to {to_number[:10]}...")
            return True
        except requests.exceptions.RequestException as e:
            logger.error(f"✗ WhatsApp API error: {e}")
            try:
                if getattr(e, "response", None) is not None:
                    logger.error(f"Response: {e.response.text[:400]}")
            except Exception:
                pass
            return False

whatsapp = WhatsAppClient()

# =============================================================================
# RATE LIMITING
# =============================================================================

_rate_limit_store: defaultdict[str, list[datetime]] = defaultdict(list)
RATE_LIMIT_COMMANDS = 10
RATE_LIMIT_WINDOW = 60

def check_rate_limit(wa_id: str) -> bool:
    if not ENABLE_RATE_LIMITING:
        return True
    now = datetime.now()
    window_start = now - timedelta(seconds=RATE_LIMIT_WINDOW)
    _rate_limit_store[wa_id] = [ts for ts in _rate_limit_store[wa_id] if ts > window_start]
    if len(_rate_limit_store[wa_id]) >= RATE_LIMIT_COMMANDS:
        logger.warning(f"Rate limit exceeded for {wa_id[:10]}...")
        return False
    _rate_limit_store[wa_id].append(now)
    return True

# =============================================================================
# DB
# =============================================================================

def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("""        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            role TEXT NOT NULL,
            phone_number TEXT,
            whatsapp_id TEXT UNIQUE,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS inventory_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            price INTEGER NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            item_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            price_at_sale INTEGER NOT NULL,
            timestamp TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (item_id) REFERENCES inventory_items(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS wallets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            balance_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'inactive',
            activated_at TIMESTAMP,
            deactivated_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS wallet_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            resolved_by INTEGER,
            note TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (resolved_by) REFERENCES users(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS vouchers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            voucher_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'issued',
            issued_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            redeemed_at TIMESTAMP,
            expires_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS wallet_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet_id INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            actor_user_id INTEGER,
            reference TEXT,
            notes TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (wallet_id) REFERENCES wallets(id),
            FOREIGN KEY (actor_user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notification_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unread',
            metadata TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            read_at TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    conn.commit()
    conn.close()
    logger.info("Database initialized")

def bootstrap_superadmin() -> None:
    if not SUPERADMIN_PHONE:
        logger.warning("SUPERADMIN_PHONE not set - skipping superadmin bootstrap")
        return
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE role = ?", (ROLE_SUPERADMIN,))
    if cur.fetchone():
        conn.close()
        logger.info("Superadmin already exists")
        return
    cur.execute(
        "INSERT INTO users (username, role, phone_number, whatsapp_id) VALUES (?, ?, ?, ?)",
        (SUPERADMIN_NAME, ROLE_SUPERADMIN, SUPERADMIN_PHONE, SUPERADMIN_PHONE),
    )
    conn.commit()
    conn.close()
    logger.info(f"Superadmin bootstrapped: {SUPERADMIN_NAME} ({SUPERADMIN_PHONE})")

@app.on_event("startup")
def on_startup() -> None:
    logger.info("Starting Mzunguko")
    init_db()
    bootstrap_superadmin()
    logger.info(f"WhatsApp API configured: {whatsapp.is_configured()}")
    logger.info(f"Support: {SUPPORT_PHONE}")

# =============================================================================
# HELPERS
# =============================================================================

def parse_int(s: str) -> Optional[int]:
    try:
        return int(s)
    except Exception:
        return None

def format_cents(amount_cents: int) -> str:
    return f"R{amount_cents/100:.2f}"

def parse_rands(amount_str: str) -> Tuple[bool, int, str]:
    try:
        amount = float(amount_str)
        if amount <= 0:
            return False, 0, "Amount must be positive"
        return True, int(round(amount*100)), ""
    except Exception:
        return False, 0, "Invalid amount. Use e.g. 10.50"

def get_user_by_whatsapp_id(wa_id: str) -> Optional[sqlite3.Row]:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE whatsapp_id = ?", (wa_id,))
    row = cur.fetchone()
    conn.close()
    return row

def get_user_by_id(user_id: int) -> Optional[sqlite3.Row]:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row

def ensure_wallet_row(user_id: int) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM wallets WHERE user_id = ?", (user_id,))
    if not cur.fetchone():
        cur.execute("INSERT INTO wallets (user_id, balance_cents, status) VALUES (?, 0, 'inactive')", (user_id,))
        conn.commit()
    conn.close()

def get_wallet(user_id: int) -> Optional[sqlite3.Row]:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM wallets WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row

def can_approve_wallet(role: str) -> bool:
    return role in {ROLE_SUPPORT, ROLE_ADMIN, ROLE_SUPERADMIN}

def send_notification(user_id: int, ntype: str, title: str, message: str, metadata: Optional[Dict[str, Any]] = None) -> None:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO notifications (user_id, notification_type, title, message, metadata) VALUES (?, ?, ?, ?, ?)",
        (user_id, ntype, title, message, json.dumps(metadata) if metadata else None),
    )
    conn.commit()
    conn.close()

# =============================================================================
# WHATSAPP WEBHOOK
# =============================================================================

@app.get("/whatsapp/webhook")
def whatsapp_verify(request: Request):
    """Validate a webhook subscription request from Meta.

    Meta sends three query parameters when verifying a webhook URL:
      - ``hub.mode`` (should be ``subscribe``)
      - ``hub.verify_token`` (should equal our configured WHATSAPP_VERIFY_TOKEN)
      - ``hub.challenge`` (an opaque string we must echo back)

    Some testing tools or legacy implementations still send the parameters as
    ``mode``, ``token`` and ``challenge``.  To maximise compatibility and
    reduce setup friction, we support both naming conventions.  Unknown or
    mismatched tokens will return HTTP 403.
    """
    qp = request.query_params
    mode = qp.get("hub.mode") or qp.get("mode") or ""
    token = qp.get("hub.verify_token") or qp.get("token") or ""
    challenge = qp.get("hub.challenge") or qp.get("challenge") or ""
    if mode == "subscribe" and token == WHATSAPP_VERIFY_TOKEN and challenge:
        return PlainTextResponse(content=challenge)
    # Minimal response to avoid leaking tokens via the response body
    raise HTTPException(status_code=403, detail="Verification failed")

@app.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request):
    try:
        body = await request.json()
        entry = body.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])

        if not messages:
            return JSONResponse({"status": "ignored"})

        message = messages[0]
        wa_id = (message.get("from", "") or "").strip()
        message_id = message.get("id", "")

        text = ""
        if "text" in message:
            text = (message.get("text", {}) or {}).get("body", "").strip()
        elif "interactive" in message:
            interactive = message.get("interactive", {}) or {}
            if "button_reply" in interactive:
                text = (interactive.get("button_reply", {}) or {}).get("title", "").strip()
            elif "list_reply" in interactive:
                text = (interactive.get("list_reply", {}) or {}).get("title", "").strip()

        if not wa_id or not text:
            return JSONResponse({"status": "no_text"})

        if ENABLE_RATE_LIMITING and not check_rate_limit(wa_id):
            whatsapp.send_message(wa_id, "⏳ Too many requests. Please wait a minute and try again.", reply_to=message_id)
            return JSONResponse({"status": "rate_limited"})

        reply = handle_whatsapp_command(wa_id, text)

        if whatsapp.is_configured():
            whatsapp.send_message(wa_id, reply, reply_to=message_id)
        elif DEBUG:
            return JSONResponse({"status": "debug", "reply": reply})

        return JSONResponse({"status": "success"})
    except Exception as e:
        logger.error(f"Webhook error: {e}", exc_info=True)
        # Meta expects a 200 response even on failures; otherwise it will retry aggressively.
        # We log the error but still respond with HTTP 200 to indicate the request was processed.
        return JSONResponse({"status": "error"}, status_code=200)

# =============================================================================
# COMMANDS (Phase 1)
# =============================================================================

def help_text_for(user: Optional[sqlite3.Row]) -> str:
    if not user:
        return (
            "👋 Welcome to Mzunguko\n\n"
            "REGISTER <name> trader | community_member\n"
            "HELP\n"
        )
    lines = ["📌 COMMANDS:"]
    lines += ["WHOAMI", "PROFILE SETUP (coming soon)", "REQUEST WALLET", "BAL", "VOUCHER LIST", "VOUCHER REDEEM <code>", "TRANSACTIONS [n]"]
    if user["role"] == ROLE_TRADER:
        lines += ["ADDITEM <name> <qty> <price>", "LISTSTOCK", "SELL <item_id> <qty>", "LOWSTOCK [threshold]", "SALES [days]"]
    if user["role"] == ROLE_DIGITAL_AGENT:
        lines += ["CASH IN <phone> <amount>", "CASH OUT <phone> <amount>", "AGENT STATS"]
    if can_approve_wallet(user["role"]):
        lines += ["WALLET REQUESTS", "WALLET APPROVE <user_id>", "VOUCHER ISSUE <user_id> <amount> <type> [expiry_days]", "VOUCHER VOID <code>", "USERS LIST [role]"]
    if user["role"] in {ROLE_ADMIN, ROLE_SUPERADMIN}:
        lines += ["ADMIN CREATE <name> <role> <phone>", "STATS", "HEALTH"]
    return "\n".join(lines)

def handle_whoami(user: sqlite3.Row) -> str:
    return f"You are {user['username']} ({user['role']}). Your ID is {user['id']}."


def handle_whatsapp_command(wa_id: str, text: str) -> str:
    msg = (text or "").strip()
    parts = msg.split()
    cmd = parts[0].upper() if parts else ""

    if cmd == "HELP":
        return help_text_for(get_user_by_whatsapp_id(wa_id))

    if cmd in {"WHOAMI", "MYROLE", "ROLE"}:
        user = get_user_by_whatsapp_id(wa_id)
        if not user:
            return "You are not registered. Use: REGISTER <name> trader | community_member"
        return handle_whoami(user)

    if cmd == "REGISTER":
        if len(parts) < 3:
            return "Usage: REGISTER <name> trader | community_member"
        name = parts[1]
        role = parts[2].lower()
        if role in {"community", "member"}:
            role = ROLE_COMMUNITY
        if role not in SELF_REGISTER_ROLES:
            return "That role cannot be self-registered. Use trader or community_member."
        if get_user_by_whatsapp_id(wa_id):
            return "You are already registered. Send WHOAMI."
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO users (username, role, phone_number, whatsapp_id) VALUES (?, ?, ?, ?)", (name, role, wa_id, wa_id))
        conn.commit()
        conn.close()
        return f"✅ Registered as {name} ({role}). Send HELP for next steps."

    user = get_user_by_whatsapp_id(wa_id)
    if not user:
        return "You are not registered. Use: REGISTER <name> trader | community_member"

    if cmd == "REQUEST" and len(parts) >= 2 and parts[1].upper() == "WALLET":
        return handle_request_wallet(user)

    if cmd == "BAL":
        return handle_bal(user)

    if cmd == "WALLET" and len(parts) >= 2 and parts[1].upper() == "REQUESTS":
        return handle_wallet_requests_list(user)

    if cmd == "WALLET" and len(parts) >= 2 and parts[1].upper() == "APPROVE":
        return handle_wallet_approve(user, parts)

    if cmd == "VOUCHER":
        if len(parts) >= 2 and parts[1].upper() == "LIST":
            return handle_voucher_list(user)
        if len(parts) >= 2 and parts[1].upper() == "REDEEM":
            if len(parts) < 3:
                return "Usage: VOUCHER REDEEM <code>"
            return handle_voucher_redeem(user, parts[2])
        if len(parts) >= 2 and parts[1].upper() == "ISSUE":
            return handle_voucher_issue_staff(user, parts)
        if len(parts) >= 2 and parts[1].upper() == "VOID":
            if len(parts) < 3:
                return "Usage: VOUCHER VOID <code>"
            return handle_voucher_void(user, parts[2])
        return "Usage: VOUCHER LIST | VOUCHER REDEEM <code>"

    if cmd == "CASH":
        if user["role"] != ROLE_DIGITAL_AGENT:
            return "Only digital agents can perform cash operations."
        if len(parts) >= 3 and parts[1].upper() == "IN":
            return handle_cash_in(user, parts)
        if len(parts) >= 3 and parts[1].upper() == "OUT":
            return handle_cash_out(user, parts)
        return "Usage: CASH IN <phone> <amount> | CASH OUT <phone> <amount>"

    if cmd == "TRANSACTIONS":
        limit = parse_int(parts[1]) if len(parts) >= 2 else 10
        return handle_transaction_history(user, limit or 10)

    if cmd == "LOWSTOCK":
        threshold = parse_int(parts[1]) if len(parts) >= 2 else 5
        return handle_low_stock_alerts(user, threshold or 5)

    if cmd == "SALES":
        days = parse_int(parts[1]) if len(parts) >= 2 else 7
        return handle_sales_summary(user, days or 7)

    if cmd == "ADDITEM":
        return handle_additem(user, parts)
    if cmd == "LISTSTOCK":
        return handle_liststock(user)
    if cmd == "SELL":
        return handle_sell(user, parts)

    if cmd == "NOTIFICATIONS":
        return handle_notifications_list(user)

    if cmd == "AGENT" and len(parts) >= 2 and parts[1].upper() == "STATS":
        return handle_agent_stats(user)

    if cmd == "USERS" and len(parts) >= 2 and parts[1].upper() == "LIST":
        role = parts[2] if len(parts) >= 3 else None
        return handle_users_list(user, role)

    if cmd == "STATS":
        return handle_admin_stats(user)

    if cmd == "HEALTH":
        return handle_system_health(user)

    if cmd == "ADMIN":
        return handle_admin_create(user, parts)

    return "Unknown command. Send HELP."

# =============================================================================
# COMMAND IMPLEMENTATIONS
# =============================================================================

def handle_request_wallet(user: sqlite3.Row) -> str:
    ensure_wallet_row(user["id"])
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM wallet_requests WHERE user_id = ? AND status = 'pending'", (user["id"],))
    if cur.fetchone():
        conn.close()
        return "You already have a pending wallet request."
    cur.execute("INSERT INTO wallet_requests (user_id, status) VALUES (?, 'pending')", (user["id"],))
    conn.commit()
    conn.close()
    return "✅ Wallet requested. A staff member will approve it."

def handle_wallet_requests_list(actor: sqlite3.Row) -> str:
    if not can_approve_wallet(actor["role"]):
        return "Only staff can view wallet requests."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT wr.user_id, wr.created_at, u.username, u.phone_number
        FROM wallet_requests wr
        JOIN users u ON u.id = wr.user_id
        WHERE wr.status = 'pending'
        ORDER BY wr.created_at DESC
        LIMIT 20
    """)
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "No pending wallet requests."
    out = ["⏳ PENDING WALLET REQUESTS:"]
    for r in rows:
        out.append(f"• User ID {r['user_id']} - {r['username']} ({r['phone_number']}) [{r['created_at'][:10]}]\n  Approve: WALLET APPROVE {r['user_id']}")
    return "\n".join(out)

def handle_wallet_approve(actor: sqlite3.Row, parts: list[str]) -> str:
    if not can_approve_wallet(actor["role"]):
        return "Only staff can approve wallets."
    if len(parts) < 3:
        return "Usage: WALLET APPROVE <user_id>"
    uid = parse_int(parts[2])
    if not uid:
        return "Invalid user_id"
    ensure_wallet_row(uid)
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE wallets SET status='active', activated_at=CURRENT_TIMESTAMP WHERE user_id = ?", (uid,))
    cur.execute("UPDATE wallet_requests SET status='approved', resolved_at=CURRENT_TIMESTAMP, resolved_by=? WHERE user_id=? AND status='pending'", (actor["id"], uid))
    conn.commit()
    conn.close()
    send_notification(uid, "wallet_approved", "Wallet Activated", "Your wallet is now active.", {"approved_by": actor["id"]})
    return f"✅ Wallet approved for user {uid}."

def handle_bal(user: sqlite3.Row) -> str:
    ensure_wallet_row(user["id"])
    w = get_wallet(user["id"])
    if not w:
        return "No wallet found."
    return f"Wallet status: {w['status']}\nBalance: {format_cents(int(w['balance_cents']))}"

def handle_voucher_list(user: sqlite3.Row) -> str:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT code, amount_cents, voucher_type, status, issued_at, expires_at
        FROM vouchers WHERE user_id=? ORDER BY issued_at DESC LIMIT 10
    """, (user["id"],))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "You have no vouchers."
    out = ["💰 YOUR VOUCHERS:"]
    for v in rows:
        exp = f" (expires {v['expires_at'][:10]})" if v['expires_at'] else ""
        out.append(f"• {v['code']}: {format_cents(int(v['amount_cents']))} ({v['voucher_type']}) - {v['status']}{exp}")
    return "\n".join(out)

def handle_voucher_redeem(user: sqlite3.Row, code: str) -> str:
    ensure_wallet_row(user["id"])
    w = get_wallet(user["id"])
    if not w or w["status"] != "active":
        return "Your wallet is not active. Send REQUEST WALLET."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT * FROM vouchers
        WHERE code=? AND status='issued'
          AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
    """, (code.upper(),))
    v = cur.fetchone()
    if not v:
        conn.close()
        return "Invalid, used, or expired voucher."
    new_bal = int(w["balance_cents"]) + int(v["amount_cents"])
    cur.execute("UPDATE wallets SET balance_cents=? WHERE user_id=?", (new_bal, user["id"]))
    cur.execute("UPDATE vouchers SET status='redeemed', redeemed_at=CURRENT_TIMESTAMP WHERE id=?", (v["id"],))
    cur.execute("INSERT INTO wallet_transactions (wallet_id, amount_cents, transaction_type, actor_user_id, notes) VALUES (?, ?, 'voucher_redeem', ?, ?)",
                (w["id"], int(v["amount_cents"]), user["id"], f"Voucher redemption {code.upper()}" ))
    txid = cur.lastrowid
    conn.commit()
    conn.close()
    return f"✅ Voucher redeemed: {format_cents(int(v['amount_cents']))}\nNew balance: {format_cents(new_bal)}\nTransaction ID: {txid}"

def handle_voucher_issue_staff(actor: sqlite3.Row, parts: list[str]) -> str:
    if not can_approve_wallet(actor["role"]):
        return "Only staff can issue vouchers."
    if len(parts) < 5:
        return "Usage: VOUCHER ISSUE <user_id> <amount> <type> [expiry_days]"
    uid = parse_int(parts[2])
    ok, cents, err = parse_rands(parts[3])
    vtype = parts[4]
    days = parse_int(parts[5]) if len(parts) >= 6 else 30
    if not uid:
        return "Invalid user_id"
    if not ok:
        return err
    if not get_user_by_id(uid):
        return "User not found"
    ts = int(datetime.utcnow().timestamp())
    code = f"MZ-{uid}-{cents}-{ts}"
    expiry_sql = f"datetime('now', '+{days} days')" if days else "NULL"
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(f"INSERT INTO vouchers (code, user_id, amount_cents, voucher_type, expires_at) VALUES (?, ?, ?, ?, {expiry_sql})", (code, uid, cents, vtype))
    conn.commit()
    conn.close()
    send_notification(uid, "voucher_issued", "New Voucher", f"Voucher {code} for {format_cents(cents)} ({vtype})", {"code": code})
    return f"✅ Voucher issued to user {uid}: {code} ({format_cents(cents)} {vtype})"

def handle_voucher_void(actor: sqlite3.Row, code: str) -> str:
    if not can_approve_wallet(actor["role"]):
        return "Only staff can void vouchers."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("UPDATE vouchers SET status='void', redeemed_at=CURRENT_TIMESTAMP WHERE code=? AND status='issued'", (code.upper(),))
    if cur.rowcount == 0:
        conn.close()
        return "Voucher not found or already used/voided."
    conn.commit()
    conn.close()
    return f"✅ Voucher {code.upper()} voided."

def _find_user_by_phone(cur: sqlite3.Cursor, phone: str) -> Optional[sqlite3.Row]:
    cur.execute("SELECT * FROM users WHERE phone_number=? OR whatsapp_id=?", (phone, phone))
    return cur.fetchone()

def handle_cash_in(agent: sqlite3.Row, parts: list[str]) -> str:
    if len(parts) < 4:
        return "Usage: CASH IN <phone> <amount>"
    phone = parts[2]
    ok, cents, err = parse_rands(parts[3])
    if not ok:
        return err
    conn = get_db_connection()
    cur = conn.cursor()
    tgt = _find_user_by_phone(cur, phone)
    if not tgt:
        conn.close()
        return "User not found."
    ensure_wallet_row(tgt["id"])
    w = get_wallet(tgt["id"])
    if not w or w["status"] != "active":
        conn.close()
        return "User wallet is not active."
    new_bal = int(w["balance_cents"]) + cents
    cur.execute("UPDATE wallets SET balance_cents=? WHERE user_id=?", (new_bal, tgt["id"]))
    cur.execute("INSERT INTO wallet_transactions (wallet_id, amount_cents, transaction_type, actor_user_id, notes) VALUES (?, ?, 'cash_in', ?, ?)",
                (w["id"], cents, agent["id"], f"Cash IN by {agent['username']}" ))
    txid = cur.lastrowid
    conn.commit()
    conn.close()
    send_notification(tgt["id"], "cash_in", "Cash Deposit", f"Deposited {format_cents(cents)} by agent {agent['username']}", {"txid": txid})
    return f"✅ Cash IN complete. New balance: {format_cents(new_bal)} (TX {txid})"

def handle_cash_out(agent: sqlite3.Row, parts: list[str]) -> str:
    if len(parts) < 4:
        return "Usage: CASH OUT <phone> <amount>"
    phone = parts[2]
    ok, cents, err = parse_rands(parts[3])
    if not ok:
        return err
    conn = get_db_connection()
    cur = conn.cursor()
    tgt = _find_user_by_phone(cur, phone)
    if not tgt:
        conn.close()
        return "User not found."
    ensure_wallet_row(tgt["id"])
    w = get_wallet(tgt["id"])
    if not w or w["status"] != "active":
        conn.close()
        return "User wallet is not active."
    if int(w["balance_cents"]) < cents:
        conn.close()
        return f"Insufficient balance. Available: {format_cents(int(w['balance_cents']))}"
    new_bal = int(w["balance_cents"]) - cents
    cur.execute("UPDATE wallets SET balance_cents=? WHERE user_id=?", (new_bal, tgt["id"]))
    cur.execute("INSERT INTO wallet_transactions (wallet_id, amount_cents, transaction_type, actor_user_id, notes) VALUES (?, ?, 'cash_out', ?, ?)",
                (w["id"], cents, agent["id"], f"Cash OUT by {agent['username']}" ))
    txid = cur.lastrowid
    conn.commit()
    conn.close()
    send_notification(tgt["id"], "cash_out", "Cash Withdrawal", f"Withdrew {format_cents(cents)} by agent {agent['username']}", {"txid": txid})
    return f"✅ Cash OUT complete. New balance: {format_cents(new_bal)} (TX {txid})"

def handle_transaction_history(user: sqlite3.Row, limit: int = 10) -> str:
    ensure_wallet_row(user["id"])
    w = get_wallet(user["id"])
    if not w:
        return "No wallet."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT t.created_at, t.transaction_type, t.amount_cents, u.username as actor_name
        FROM wallet_transactions t
        LEFT JOIN users u ON u.id = t.actor_user_id
        WHERE t.wallet_id=?
        ORDER BY t.created_at DESC
        LIMIT ?
    """, (w["id"], min(max(limit, 1), 50)))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "No transactions yet."
    out = [f"📊 TRANSACTIONS (last {len(rows)}):"]
    for r in rows:
        sign = "+" if r["transaction_type"] in {"cash_in", "voucher_redeem"} else "-"
        actor = f" by {r['actor_name']}" if r["actor_name"] else ""
        out.append(f"{r['created_at'][:16]}: {sign}{format_cents(abs(int(r['amount_cents'])))} - {r['transaction_type']}{actor}")
    return "\n".join(out)

def handle_low_stock_alerts(user: sqlite3.Row, threshold: int = 5) -> str:
    if user["role"] != ROLE_TRADER:
        return "Only traders can check low stock."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, name, quantity, price FROM inventory_items WHERE user_id=? AND quantity<=? ORDER BY quantity ASC LIMIT 10", (user["id"], threshold))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return f"✅ All stock above {threshold}."
    out = [f"⚠️ LOW STOCK (<= {threshold}):"]
    for r in rows:
        out.append(f"• {r['id']} {r['name']}: {r['quantity']} left ({format_cents(int(r['price']))})")
    return "\n".join(out)

def handle_sales_summary(user: sqlite3.Row, days: int = 7) -> str:
    if user["role"] != ROLE_TRADER:
        return "Only traders can view sales."
    days = 7 if days <= 0 or days > 365 else days
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT COUNT(*) as tx, SUM(quantity) as items, SUM(price_at_sale*quantity) as revenue_cents
        FROM sales WHERE user_id=? AND timestamp >= datetime('now', ?)
    """, (user["id"], f"-{days} days"))
    s = cur.fetchone()
    conn.close()
    if not s or not s["tx"]:
        return f"No sales in last {days} days."
    return "\n".join([
        f"📊 SALES SUMMARY (last {days} days)",
        f"Transactions: {s['tx']}",
        f"Items sold: {s['items'] or 0}",
        f"Revenue: {format_cents(int(s['revenue_cents'] or 0))}",
    ])

def handle_additem(user: sqlite3.Row, parts: list[str]) -> str:
    if user["role"] != ROLE_TRADER:
        return "Only traders can manage inventory."
    if len(parts) < 4:
        return "Usage: ADDITEM <name> <qty> <price>"
    name = parts[1]
    qty = parse_int(parts[2])
    ok, cents, err = parse_rands(parts[3])
    if not qty or qty < 0:
        return "Invalid quantity"
    if not ok:
        return err
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("INSERT INTO inventory_items (user_id, name, quantity, price) VALUES (?, ?, ?, ?)", (user["id"], name, qty, cents))
    conn.commit()
    item_id = cur.lastrowid
    conn.close()
    return f"✅ Added item {item_id}: {name} x{qty} @ {format_cents(cents)}"

def handle_liststock(user: sqlite3.Row) -> str:
    if user["role"] != ROLE_TRADER:
        return "Only traders can view inventory."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, name, quantity, price FROM inventory_items WHERE user_id=? ORDER BY id DESC LIMIT 50", (user["id"],))
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "No stock items yet."
    out = ["📦 STOCK:"] + [f"• {r['id']}: {r['name']} - {r['quantity']} @ {format_cents(int(r['price']))}" for r in rows]
    return "\n".join(out)

def handle_sell(user: sqlite3.Row, parts: list[str]) -> str:
    if user["role"] != ROLE_TRADER:
        return "Only traders can sell."
    if len(parts) < 3:
        return "Usage: SELL <item_id> <qty>"
    item_id = parse_int(parts[1])
    qty = parse_int(parts[2])
    if not item_id or not qty or qty <= 0:
        return "Invalid item_id or qty"
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM inventory_items WHERE id=? AND user_id=?", (item_id, user["id"]))
    item = cur.fetchone()
    if not item:
        conn.close()
        return "Item not found"
    if int(item["quantity"]) < qty:
        conn.close()
        return f"Insufficient stock. Available: {item['quantity']}"
    new_qty = int(item["quantity"]) - qty
    cur.execute("UPDATE inventory_items SET quantity=? WHERE id=?", (new_qty, item_id))
    cur.execute("INSERT INTO sales (user_id, item_id, quantity, price_at_sale) VALUES (?, ?, ?, ?)", (user["id"], item_id, qty, int(item["price"]) ))
    conn.commit()
    conn.close()
    return f"✅ Sale recorded. {item['name']} sold {qty}. Remaining: {new_qty}"

def handle_notifications_list(user: sqlite3.Row) -> str:
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, title, message, created_at FROM notifications WHERE user_id=? AND status='unread' ORDER BY created_at DESC LIMIT 10", (user["id"],))
    rows = cur.fetchall()
    if not rows:
        conn.close()
        return "📭 No new notifications."
    ids = [r["id"] for r in rows]
    placeholders = ",".join(["?"]*len(ids))
    cur.execute(f"UPDATE notifications SET status='read', read_at=CURRENT_TIMESTAMP WHERE id IN ({placeholders})", ids)
    conn.commit()
    conn.close()
    out = ["📬 NOTIFICATIONS:"] + [f"• {r['title']}: {r['message']}" for r in rows] + [f"\n✅ Marked {len(rows)} as read"]
    return "\n".join(out)

def handle_agent_stats(agent: sqlite3.Row) -> str:
    if agent["role"] != ROLE_DIGITAL_AGENT:
        return "Only digital agents."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT COUNT(*) as c,
               SUM(CASE WHEN transaction_type='cash_in' THEN amount_cents ELSE 0 END) as deposits,
               SUM(CASE WHEN transaction_type='cash_out' THEN amount_cents ELSE 0 END) as withdrawals
        FROM wallet_transactions
        WHERE actor_user_id=? AND DATE(created_at)=DATE('now')
    """, (agent["id"],))
    r = cur.fetchone()
    conn.close()
    dep = int(r["deposits"] or 0)
    wdr = int(r["withdrawals"] or 0)
    return "\n".join([
        "📊 AGENT STATISTICS",
        f"Agent: {agent['username']}",
        f"Today TX: {r['c'] or 0}",
        f"Deposits: {format_cents(dep)}",
        f"Withdrawals: {format_cents(wdr)}",
        f"Net: {format_cents(dep-wdr)}",
    ])

def handle_users_list(actor: sqlite3.Row, role_filter: Optional[str] = None) -> str:
    if not can_approve_wallet(actor["role"]):
        return "Only staff can list users."
    conn = get_db_connection()
    cur = conn.cursor()
    if role_filter:
        cur.execute("SELECT id, username, role, phone_number, created_at FROM users WHERE role=? ORDER BY id DESC LIMIT 50", (role_filter,))
    else:
        cur.execute("SELECT id, username, role, phone_number, created_at FROM users ORDER BY id DESC LIMIT 50")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "No users."
    out = [f"👥 USERS ({len(rows)}):"]
    for u in rows:
        w = get_wallet(u["id"])
        out.append(f"• {u['id']}: {u['username']} ({u['role']}) | {u['phone_number']} | wallet={w['status'] if w else 'none'}")
    return "\n".join(out)

def can_create_role(actor_role: str, target_role: str) -> bool:
    if actor_role == ROLE_SUPERADMIN:
        return target_role in VALID_ROLES and target_role != ROLE_SUPERADMIN
    if actor_role == ROLE_ADMIN:
        return target_role in {ROLE_SUPPORT, ROLE_DIGITAL_AGENT, ROLE_TRADER, ROLE_COMMUNITY}
    return False

def handle_admin_create(actor: sqlite3.Row, parts: list[str]) -> str:
    if actor["role"] not in {ROLE_ADMIN, ROLE_SUPERADMIN}:
        return "Only Admin/SuperAdmin can create users."
    if len(parts) < 5:
        return "Usage: ADMIN CREATE <name> <role> <phone>"
    name = parts[2]
    role = parts[3].lower()
    phone = parts[4]
    if role not in VALID_ROLES:
        return "Invalid role"
    if not can_create_role(actor["role"], role):
        return "Not allowed by governance rules."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM users WHERE whatsapp_id=?", (phone,))
    if cur.fetchone():
        conn.close()
        return "User already exists."
    cur.execute("INSERT INTO users (username, role, phone_number, whatsapp_id) VALUES (?, ?, ?, ?)", (name, role, phone, phone))
    conn.commit()
    uid = cur.lastrowid
    conn.close()
    return f"✅ Created user {uid}: {name} ({role})"

def handle_admin_stats(actor: sqlite3.Row) -> str:
    if actor["role"] not in {ROLE_ADMIN, ROLE_SUPERADMIN}:
        return "Admin access required."
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT role, COUNT(*) as c FROM users GROUP BY role")
    roles = cur.fetchall()
    cur.execute("SELECT status, COUNT(*) as c FROM wallets GROUP BY status")
    wallets = cur.fetchall()
    cur.execute("SELECT SUM(balance_cents) as total FROM wallets WHERE status='active'")
    total = int((cur.fetchone()["total"] or 0))
    conn.close()
    out = ["📊 SYSTEM STATS", "Users by role:"] + [f"• {r['role']}: {r['c']}" for r in roles] + ["", "Wallets:"] + [f"• {w['status']}: {w['c']}" for w in wallets] + ["", f"Total active balance: {format_cents(total)}"]
    return "\n".join(out)

def handle_system_health(actor: sqlite3.Row) -> str:
    if actor["role"] not in {ROLE_ADMIN, ROLE_SUPERADMIN}:
        return "Admin access required."
    checks = []
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT 1")
        conn.close()
        checks.append(("✅ Database", "ok"))
    except Exception as e:
        checks.append(("❌ Database", str(e)[:60]))
    checks.append(("✅ WhatsApp" if whatsapp.is_configured() else "❌ WhatsApp", "configured" if whatsapp.is_configured() else "not configured"))
    checks.append(("✅ Rate limiting" if ENABLE_RATE_LIMITING else "⚠️ Rate limiting", "enabled" if ENABLE_RATE_LIMITING else "disabled"))
    out = ["🔧 HEALTH"] + [f"{c}: {s}" for c, s in checks] + [f"Support: {SUPPORT_PHONE}"]
    return "\n".join(out)

# =============================================================================
# PUBLIC ENDPOINTS
# =============================================================================

@app.get("/")
def root():
    return {"status": "ok", "message": "Mzunguko backend is running", "support": SUPPORT_PHONE}

@app.get("/health")
def health():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT 1")
        conn.close()
        return {
            "status": "healthy",
            "timestamp": datetime.utcnow().isoformat(),
            "service": "mzunguko",
            "support": SUPPORT_PHONE,
            "whatsapp_configured": whatsapp.is_configured(),
        }
    except Exception as e:
        return {"status": "unhealthy", "error": str(e)[:200], "timestamp": datetime.utcnow().isoformat()}

@app.get("/export/sales")
def export_sales():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT s.id, s.user_id, u.username, s.item_id, i.name as item_name,
               s.quantity, s.price_at_sale, s.timestamp
        FROM sales s
        JOIN users u ON s.user_id = u.id
        JOIN inventory_items i ON s.item_id = i.id
        ORDER BY s.timestamp DESC
    """)
    rows = cur.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["sale_id", "user_id", "username", "item_id", "item_name", "quantity", "price_at_sale", "timestamp"])
    for r in rows:
        writer.writerow([r["id"], r["user_id"], r["username"], r["item_id"], r["item_name"], r["quantity"], r["price_at_sale"], r["timestamp"]])

    return PlainTextResponse(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="sales.csv"'})

@app.get("/export/inventory")
def export_inventory():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""        SELECT i.id, i.user_id, u.username, i.name, i.quantity, i.price, i.created_at
        FROM inventory_items i
        JOIN users u ON i.user_id = u.id
        ORDER BY i.created_at DESC
    """)
    rows = cur.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["item_id", "user_id", "username", "name", "quantity", "price", "created_at"])
    for r in rows:
        writer.writerow([r["id"], r["user_id"], r["username"], r["name"], r["quantity"], r["price"], r["created_at"]])

    return PlainTextResponse(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="inventory.csv"'})

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
