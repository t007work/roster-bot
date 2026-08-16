import os
import asyncio
import logging
import json
from datetime import datetime
from collections import defaultdict

import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, filters, ContextTypes
)

# ── CONFIG ────────────────────────────────────────────────────────────────────
BOT_TOKEN     = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
YOUR_NAME     = os.getenv("YOUR_NAME", "THIRU").upper()
SHEET_ID      = os.getenv("SHEET_ID", "1bhyYNGWzHhNdtFYPWZlDOWWjvK8Haa2nq9iMCpv4b1E")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "60"))
CHAT_ID_FILE  = "chat_ids.json"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ── DUTY CODE LEGEND ──────────────────────────────────────────────────────────
DUTY_CODES = {
    "OFF":    "Off day",
    "OIL":    "Off in lieu",
    "AL":     "Annual leave",
    "MA":     "Medical appointment",
    "B":      "Blocked",
    "S":      "Screening",
    "FCC":    "FCC duty",
    "LSCC":   "LSCC duty",
    "CBRE":   "CBRE duty",
    "AMPT":   "AMPT duty",
    "NDP":    "NDP duty",
    "P1":     "P1 duty",
    "P2":     "P2 duty",
    "P3":     "P3 duty",
    "MC":     "Medical certificate / sick",
    "NAVEX":  "NAVEX duty",
    "FTX":    "Field training exercise",
    "HL":     "Half day leave",
    "WISDOM": "WISDOM duty",
}

# ── COLOR CODE LEGEND ─────────────────────────────────────────────────────────
COLOR_LEGEND = (
    "🟠 Orange  = DB/Mandai\n"
    "🟣 Magenta = Stagmont\n"
    "🩵 Cyan    = Reserve\n"
    "🟡 Yellow  = External\n"
    "🔴 Red     = Sign\n"
    "🟢 Green   = IC"
)

# ── SHIFT FORMATTING ──────────────────────────────────────────────────────────
def decode_shift(raw: str) -> tuple[str, str]:
    """
    Returns (duty_code, shift_label).
    Google Sheets CSV export does NOT preserve underline/strikethrough.
    We detect shift from surrounding markers if present,
    otherwise fall back to full day.
    Markers we look for in raw cell text:
      ~text~  → strikethrough → AM shift
      _text_  → underline     → PM shift
      text    → full day
    """
    s = raw.strip()
    if s.startswith("~") and s.endswith("~") and len(s) > 2:
        return s[1:-1].strip().upper(), "AM"
    if s.startswith("_") and s.endswith("_") and len(s) > 2:
        return s[1:-1].strip().upper(), "PM"
    return s.upper(), "Full day"

def shift_emoji(shift: str) -> str:
    return {"AM": "🌅", "PM": "🌇", "Full day": "🌞"}.get(shift, "🌞")

def explain_code(code: str) -> str:
    return DUTY_CODES.get(code.upper(), code)

def format_duty_entry(e: dict) -> str:
    shift = e.get("shift", "Full day")
    code  = e.get("duty", "")
    dow   = e.get("dow", "")
    day   = e.get("day", 0)
    label = explain_code(code)
    emoji = shift_emoji(shift)
    shift_str = "" if shift == "Full day" else f" ({shift})"
    return f"  {emoji} {dow} {day:02d} — `{code}`{shift_str} _{label}_"

# ── PERSISTENT CHAT ID STORAGE ────────────────────────────────────────────────
def load_chat_ids():
    if os.path.exists(CHAT_ID_FILE):
        with open(CHAT_ID_FILE) as f:
            return set(json.load(f))
    return set()

def save_chat_ids(ids):
    with open(CHAT_ID_FILE, "w") as f:
        json.dump(list(ids), f)

registered_chats = load_chat_ids()

# ── GOOGLE SHEETS CSV FETCH ───────────────────────────────────────────────────
def get_tab_gids(sheet_id):
    import re, urllib.parse

    _headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0"}
    tabs = []
    seen = set()

    # ── Method 1: Parse the /edit page bootstrap JSON (most reliable)
    # Google embeds all sheet titles + IDs as ["Title",null,GID,...] in a JS blob.
    try:
        resp = requests.get(
            f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
            timeout=15, headers=_headers
        )
        if resp.status_code == 200:
            text = resp.text
            # Pattern: ["Sheet Name",null,<numeric GID>,
            for m in re.finditer(r'\["([^"]{1,60})",null,(\d{5,12})', text):
                name, gid = m.group(1).strip(), m.group(2)
                if gid not in seen and name:
                    seen.add(gid)
                    tabs.append({"name": name, "gid": gid})
    except Exception as e:
        logger.warning(f"/edit parse failed: {e}")

    if tabs:
        logger.info(f"Tab discovery via /edit: {[t['name'] for t in tabs]}")
        return tabs

    # ── Method 2: Parse /htmlview anchor links
    try:
        resp = requests.get(
            f"https://docs.google.com/spreadsheets/d/{sheet_id}/htmlview",
            timeout=15, headers=_headers
        )
        if resp.status_code == 200:
            for m in re.finditer(r'#gid=(\d{4,12})[^>]*>\s*([^<\s][^<]{0,58}?)\s*<', resp.text):
                gid, name = m.group(1), m.group(2).strip()
                if gid not in seen and name and name.isprintable():
                    seen.add(gid)
                    tabs.append({"name": name, "gid": gid})
    except Exception as e:
        logger.warning(f"/htmlview parse failed: {e}")

    if tabs:
        logger.info(f"Tab discovery via /htmlview: {[t['name'] for t in tabs]}")
        return tabs

    # ── Method 3: Probe common month-name formats via sheet= export
    logger.warning("HTML parse found no tabs — probing month-name candidates")
    now = datetime.now()
    abbr = now.strftime("%b")
    year = str(now.year)
    candidates = [
        f"{abbr.upper()} {year}",              # AUG 2026
        f"{abbr} {year}",                      # Aug 2026
        f"{now.strftime('%B')} {year}",        # August 2026
        f"{now.strftime('%B').upper()} {year}", # AUGUST 2026
        f"{abbr.upper()}{year}",               # AUG2026
        f"{abbr}{year}",                       # Aug2026
    ]
    for name in candidates:
        try:
            url = (f"https://docs.google.com/spreadsheets/d/{sheet_id}"
                   f"/export?format=csv&sheet={urllib.parse.quote(name)}")
            r = requests.get(url, timeout=10, headers=_headers)
            if r.status_code == 200 and len(r.text) > 20:
                logger.info(f"Found sheet by name probe: '{name}'")
                tabs.append({"name": name, "gid": name})  # name used as gid for export
                break
        except Exception:
            continue

    return tabs if tabs else [{"name": "Sheet1", "gid": "Sheet1"}]

def get_current_month_tab(tabs):
    now        = datetime.now()
    month_str  = now.strftime("%b").upper()
    year_str   = str(now.year)
    for tab in tabs:
        name = tab["name"].upper()
        if month_str in name and year_str in name:
            return tab
    return tabs[-1] if tabs else None

def fetch_sheet_as_rows(sheet_id, gid):
    import csv, io, urllib.parse
    # gid may be a numeric ID (from HTML parsing) or a sheet name (from name probing)
    if str(gid).isdigit():
        param = f"gid={gid}"
    else:
        param = f"sheet={urllib.parse.quote(str(gid))}"
    url  = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&{param}"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    return list(csv.reader(io.StringIO(resp.text)))

# ── ROSTER PARSING ────────────────────────────────────────────────────────────
def parse_roster(rows):
    if not rows or len(rows) < 2:
        return {}, {}

    header_row = rows[0]
    date_row   = rows[1]

    date_cols = []
    for col_idx, val in enumerate(date_row):
        v = val.strip()
        if v.isdigit():
            day_num = int(v)
            dow     = header_row[col_idx].strip() if col_idx < len(header_row) else ""
            date_cols.append((col_idx, day_num, dow))

    roster       = defaultdict(list)
    name_row_map = {}

    for row_idx, row in enumerate(rows[2:], start=2):
        if not row:
            continue
        name     = row[0].strip().upper()
        type_col = row[1].strip() if len(row) > 1 else ""
        if not name or not type_col:
            continue

        name_row_map[name] = row_idx
        for col_idx, day_num, dow in date_cols:
            raw = row[col_idx].strip() if col_idx < len(row) else ""
            if not raw:
                continue
            code, shift = decode_shift(raw)
            if code:
                roster[name].append({
                    "day":   day_num,
                    "dow":   dow,
                    "duty":  code,
                    "shift": shift,
                    "col":   col_idx
                })

    return dict(roster), name_row_map

def format_duty_list(name, entries, tab_name):
    if not entries:
        return f"No duties found for *{name}* in {tab_name}."
    lines = [f"📋 *{name}* — {tab_name}:"]
    for e in sorted(entries, key=lambda x: x["day"]):
        lines.append(format_duty_entry(e))
    return "\n".join(lines)

# ── STATE TRACKING ────────────────────────────────────────────────────────────
last_known_duties: set = set()
last_tab_name: str     = ""

def duties_as_set(entries):
    return {(e["day"], e["duty"], e["shift"]) for e in entries}

# ── MAIN MENU ─────────────────────────────────────────────────────────────────
def main_menu_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📋 My Duties", callback_data="my_duties"),
            InlineKeyboardButton("🔍 Search Name", callback_data="search_prompt"),
        ],
        [
            InlineKeyboardButton("📖 Duty Codes", callback_data="legend"),
            InlineKeyboardButton("🎨 Colour Legend", callback_data="colours"),
        ]
    ])

async def send_main_menu(update_or_message, text="What would you like to do?"):
    kb = main_menu_keyboard()
    if hasattr(update_or_message, "reply_text"):
        await update_or_message.reply_text(text, reply_markup=kb, parse_mode="Markdown")
    else:
        await update_or_message.edit_message_text(text, reply_markup=kb, parse_mode="Markdown")

# ── HANDLERS ──────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    registered_chats.add(chat_id)
    save_chat_ids(registered_chats)
    await send_main_menu(
        update.message,
        f"✅ *Roster bot active!*\nWatching sheet for *{YOUR_NAME}*.\nYou'll be notified of any duty changes."
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data  = query.data

    if data == "my_duties":
        await query.edit_message_text("🔄 Fetching your duties...", parse_mode="Markdown")
        try:
            tabs = get_tab_gids(SHEET_ID)
            tab  = get_current_month_tab(tabs)
            if not tab:
                await query.edit_message_text("❌ Could not find current month tab.")
                return
            rows   = fetch_sheet_as_rows(SHEET_ID, tab["gid"])
            roster, _ = parse_roster(rows)
            entries   = roster.get(YOUR_NAME, [])
            msg = format_duty_list(YOUR_NAME, entries, tab["name"])
            await query.edit_message_text(
                msg, parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("⬅️ Back", callback_data="back_menu")
                ]])
            )
        except Exception as e:
            logger.error(f"my_duties error: {e}")
            await query.edit_message_text(f"❌ Error: {e}")

    elif data == "search_prompt":
        context.user_data["awaiting_search"] = True
        await query.edit_message_text(
            "🔍 Type the name you want to search:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back_menu")
            ]])
        )

    elif data == "legend":
        lines = ["📖 *Duty Code Legend:*\n"]
        for code, meaning in sorted(DUTY_CODES.items()):
            lines.append(f"  `{code}` — {meaning}")
        lines.append("\n*Shift types:*")
        lines.append("  🌅 AM shift  🌇 PM shift  🌞 Full day")
        await query.edit_message_text(
            "\n".join(lines), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back_menu")
            ]])
        )

    elif data == "colours":
        msg = f"🎨 *Colour Code Legend:*\n\n{COLOR_LEGEND}"
        await query.edit_message_text(
            msg, parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back_menu")
            ]])
        )

    elif data == "back_menu":
        await send_main_menu(query)

async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()

    # If bot is waiting for a search name
    if context.user_data.get("awaiting_search"):
        context.user_data["awaiting_search"] = False
        target = text.upper()
        await update.message.reply_text(f"🔄 Searching for *{target}*...", parse_mode="Markdown")
        try:
            tabs = get_tab_gids(SHEET_ID)
            tab  = get_current_month_tab(tabs)
            if not tab:
                await update.message.reply_text("❌ Could not find current month tab.")
                return
            rows   = fetch_sheet_as_rows(SHEET_ID, tab["gid"])
            roster, _ = parse_roster(rows)

            # Exact or partial match
            if target in roster:
                found = target
            else:
                matches = [n for n in roster if target in n]
                if len(matches) == 1:
                    found = matches[0]
                elif len(matches) > 1:
                    await update.message.reply_text(
                        f"Multiple matches: {', '.join(matches)}\nBe more specific.",
                        reply_markup=main_menu_keyboard()
                    )
                    return
                else:
                    await update.message.reply_text(
                        f"❌ '{target}' not found in roster.",
                        reply_markup=main_menu_keyboard()
                    )
                    return

            entries = roster[found]
            msg = format_duty_list(found, entries, tab["name"])
            await update.message.reply_text(
                msg, parse_mode="Markdown",
                reply_markup=main_menu_keyboard()
            )
        except Exception as e:
            logger.error(f"search error: {e}")
            await update.message.reply_text(f"❌ Error: {e}", reply_markup=main_menu_keyboard())
    else:
        # Show menu for any other message
        await send_main_menu(update.message)

# ── POLLING JOB ───────────────────────────────────────────────────────────────
async def poll_sheet(context: ContextTypes.DEFAULT_TYPE):
    global last_known_duties, last_tab_name
    try:
        tabs = get_tab_gids(SHEET_ID)
        tab  = get_current_month_tab(tabs)
        if not tab:
            return

        rows   = fetch_sheet_as_rows(SHEET_ID, tab["gid"])
        roster, _ = parse_roster(rows)

        my_entries    = roster.get(YOUR_NAME, [])
        current       = duties_as_set(my_entries)
        current_tab   = tab["name"]

        if current_tab != last_tab_name:
            logger.info(f"Tab changed to {current_tab}, resetting tracking.")
            last_known_duties = current
            last_tab_name     = current_tab
            return

        new_duties     = current - last_known_duties
        removed_duties = last_known_duties - current

        for (day, duty, shift) in sorted(new_duties):
            dow   = next((e["dow"] for e in my_entries if e["day"] == day and e["duty"] == duty), "")
            emoji = shift_emoji(shift)
            shift_str = "" if shift == "Full day" else f" ({shift})"
            msg = (
                f"🔔 *New duty assigned to {YOUR_NAME}!*\n"
                f"📅 {dow} {day:02d} {current_tab}\n"
                f"📌 {emoji} `{duty}`{shift_str} — _{explain_code(duty)}_"
            )
            for cid in list(registered_chats):
                try:
                    await context.bot.send_message(chat_id=cid, text=msg, parse_mode="Markdown")
                except Exception as e:
                    logger.error(f"Notify error {cid}: {e}")

        for (day, duty, shift) in sorted(removed_duties):
            msg = (
                f"⚠️ *Duty removed for {YOUR_NAME}*\n"
                f"📅 Day {day:02d} {current_tab}\n"
                f"📌 Was: `{duty}` — _{explain_code(duty)}_"
            )
            for cid in list(registered_chats):
                try:
                    await context.bot.send_message(chat_id=cid, text=msg, parse_mode="Markdown")
                except Exception as e:
                    logger.error(f"Notify error {cid}: {e}")

        last_known_duties = current
        last_tab_name     = current_tab
        logger.info(f"Polled. {YOUR_NAME}: {len(my_entries)} duties. New: {len(new_duties)} Removed: {len(removed_duties)}")

    except Exception as e:
        logger.error(f"poll_sheet error: {e}")

# ── MAIN ──────────────────────────────────────────────────────────────────────
def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    app.job_queue.run_repeating(poll_sheet, interval=POLL_INTERVAL, first=10)

    logger.info(f"Bot started. Watching {YOUR_NAME}. Polling every {POLL_INTERVAL}s.")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
