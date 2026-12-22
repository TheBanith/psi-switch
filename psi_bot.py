#!/usr/bin/env python3
"""Psi Switch — Telegram control panel for the psi-rotator pool.
Allowlisted users only. Buttons, country picker, live status."""
import json, os, subprocess, time, urllib.request, urllib.parse

TOKEN = os.environ["BOT_TOKEN"]
ALLOWED = {int(x) for x in os.environ.get("ALLOWED_IDS", "").split(",") if x.strip()}
API = f"https://api.telegram.org/bot{TOKEN}"
CONTROL = "http://127.0.0.1:10812"
FLAGS = {"DE": "🇩🇪", "GB": "🇬🇧", "NL": "🇳🇱", "FR": "🇫🇷", "CH": "🇨🇭", "SE": "🇸🇪"}
NAMES = {"DE": "Germany", "GB": "United Kingdom", "NL": "Netherlands",
         "FR": "France", "CH": "Switzerland", "SE": "Sweden"}
ORDER = ["DE", "GB", "NL", "FR", "CH", "SE"]

def call(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=65) as r:
        return json.loads(r.read())

def control(path, post=False):
    req = urllib.request.Request(CONTROL + path, data=b"" if post else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())

def main_keyboard():
    return json.dumps({
        "keyboard": [[{"text": "🔀 Switch IP"}],
                     [{"text": "📊 Status"}, {"text": "🆔 My exit IP"}],
                     [{"text": "🌍 Choose country"}],
                     [{"text": "⏱ Timer & rotation"}, {"text": "🧪 Test all exits"}],
                     [{"text": "ℹ️ Help"}]],
        "resize_keyboard": True, "is_persistent": True})

def timer_keyboard(s):
    cur = s.get("interval_seconds", 180)
    paused = s.get("paused")
    def btn(label, secs):
        return {"text": ("● " if cur == secs and not paused else "") + label,
                "callback_data": f"interval:{secs}"}
    return inline([
        [btn("1 min", 60), btn("2 min", 120), btn("3 min", 180), btn("5 min", 300)],
        [{"text": "▶️ Resume rotation" if paused else "⏸ Pause rotation",
          "callback_data": "resume" if paused else "pause",
          "style": "success" if paused else "danger"}],
        [{"text": "🏠 Main panel", "callback_data": "status", "style": "primary"}],
    ])

def do_timer(chat_id, edit_id=None):
    s = control("/status")
    state = "⏸ <b>Paused</b> — exit stays until you switch manually" if s.get("paused") else             f"▶️ Rotating every <b>{s.get('interval_seconds',180)//60} min</b> · next in {s.get('seconds_until_switch')}s"
    send(chat_id, f"⏱ <b>Timer & rotation</b>\n━━━━━━━━━━━━━━\n{state}\n"
                  f"<i>Every auto-switch is pre-tested first.</i>",
         timer_keyboard(s), edit_id)

def do_testall(chat_id, edit_id=None):
    send(chat_id, "🧪 Testing all 6 exits…", None, edit_id)
    r = control("/testall", post=True)["results_ms"]
    lines = []
    for cc in ORDER:
        ms = r.get(cc)
        if ms is None:
            lines.append(f"{FLAGS[cc]} {NAMES[cc]:<15} ❌ failed")
        else:
            bar = "▓" * max(1, min(10, 10 - ms // 60)) + "░" * max(0, min(9, ms // 60))
            lines.append(f"{FLAGS[cc]} {NAMES[cc]:<15} {bar} {ms}ms")
    best = min((v, k) for k, v in r.items() if v is not None)[1] if any(r.values()) else None
    send(chat_id, "🧪 <b>Exit test results</b>\n━━━━━━━━━━━━━━\n" + "\n".join(lines) +
         (f"\n\n🏆 Fastest right now: {FLAGS[best]} <b>{NAMES[best]}</b>" if best else ""),
         inline([[{"text": f"🎯 Jump to {FLAGS[best]} {best}", "callback_data": f"goto:{best}"}],
                 [{"text": "🔄 Test again", "callback_data": "testall"},
                  {"text": "🏠 Main panel", "callback_data": "status"}]]) if best else None)

def inline(rows):
    return json.dumps({"inline_keyboard": rows})

def country_keyboard(current):
    rows, row = [], []
    for cc in ORDER:
        mark = "● " if cc == current else ""
        row.append({"text": f"{mark}{FLAGS[cc]} {cc}", "callback_data": f"goto:{cc}"})
        if len(row) == 3:
            rows.append(row); row = []
    if row: rows.append(row)
    rows.append([{"text": "🔀 Next exit", "callback_data": "switch", "style": "success"},
                 {"text": "🔄 Refresh", "callback_data": "status", "style": "primary"}])
    return inline(rows)

def timer_bar(seconds, total=180):
    filled = max(0, min(10, round(10 * seconds / total)))
    return "▓" * filled + "░" * (10 - filled)

def status_text(s):
    cur, nxt = s.get("current"), s.get("next")
    secs = s.get("seconds_until_switch", 0)
    healthy = s.get("healthy", {})
    pool = "  ".join(f"{FLAGS[c]}{'' if healthy.get(c) else '✖'}" for c in ORDER)
    return (f"🛰 <b>Psi Switch</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"Current exit   {FLAGS.get(cur,'')} <b>{NAMES.get(cur, cur)}</b>\n"
            f"Next exit        {FLAGS.get(nxt,'')} {NAMES.get(nxt, nxt)} "
            f"<i>(pre-tested before switching)</i>\n" +
            (f"Auto-switch    ⏸ paused\n" if s.get("paused") else
             f"Auto-switch    {timer_bar(secs, s.get('interval_seconds',180))} {secs}s\n") +
            f"Pool               {pool}")

def send(chat_id, text, markup=None, edit_id=None):
    params = dict(chat_id=chat_id, text=text, parse_mode="HTML")
    if markup: params["reply_markup"] = markup
    try:
        if edit_id:
            call("editMessageText", message_id=edit_id, **params)
        else:
            call("sendMessage", **params)
    except Exception as e:
        print("send failed:", e, flush=True)

def do_status(chat_id, edit_id=None):
    s = control("/status")
    send(chat_id, status_text(s), country_keyboard(s.get("current")), edit_id)

def do_switch(chat_id, edit_id=None):
    r = control("/switch", post=True)
    cur = r.get("switched_to")
    if not cur:
        send(chat_id, "⚠️ No exit passed the pre-test. Staying on current exit — "
                      "try again in a few seconds.", country_keyboard(None), edit_id)
        return
    skipped = r.get("skipped") or []
    note = f"\n<i>Skipped (failed pre-test): {', '.join(skipped)}</i>" if skipped else ""
    send(chat_id,
         f"🔀 <b>Switched → {FLAGS.get(cur,'')} {NAMES.get(cur, cur)}</b>\n"
         f"Pre-test passed in {r.get('pretest_ms')}ms · timer restarted (3 min)\n"
         f"<i>New connections use this exit; open ones are untouched.</i>{note}",
         country_keyboard(cur), edit_id)

def do_goto(chat_id, cc, edit_id=None):
    try:
        r = control(f"/goto?cc={cc}", post=True)
    except Exception:
        send(chat_id, f"⚠️ {FLAGS.get(cc,'')} {NAMES.get(cc, cc)} failed its pre-test. "
                      "Staying on current exit.", country_keyboard(None), edit_id)
        return
    cur = r.get("switched_to")
    send(chat_id,
         f"🎯 <b>Now exiting via {FLAGS.get(cur,'')} {NAMES.get(cur, cur)}</b>\n"
         f"Pre-test passed in {r.get('pretest_ms')}ms · timer restarted (3 min)",
         country_keyboard(cur), edit_id)

def do_ip(chat_id):
    try:
        out = subprocess.run(
            ["curl", "-s", "--max-time", "20", "--socks5-hostname",
             "127.0.0.1:10809", "https://ipinfo.io/json"],
            capture_output=True, text=True, timeout=30).stdout
        d = json.loads(out)
        send(chat_id,
             f"🆔 <b>Your exit IP</b>\n<code>{d.get('ip')}</code>\n"
             f"{FLAGS.get(d.get('country'),'') } {d.get('city')}, {d.get('country')}\n"
             f"<i>{d.get('org','')}</i>", main_keyboard())
    except Exception as e:
        send(chat_id, f"⚠️ Could not fetch exit IP: {e}", main_keyboard())

WELCOME = ("🛰 <b>Psi Switch</b>\n"
           "━━━━━━━━━━━━━━\n"
           "Your multi-exit pool control panel.\n\n"
           "🔀 <b>Switch IP</b> — jump to the next exit now (pre-tested first)\n"
           "📊 <b>Status</b> — current exit, timer, pool health\n"
           "🌍 <b>Choose country</b> — jump straight to a country\n"
           "🆔 <b>My exit IP</b> — see the IP the world sees\n\n"
           "<i>Auto-rotation every 3 minutes: 🇩🇪 → 🇬🇧 → 🇳🇱 → 🇫🇷 → 🇨🇭 → 🇸🇪</i>")

def handle_message(msg):
    chat_id = msg["chat"]["id"]
    user_id = msg.get("from", {}).get("id")
    text = (msg.get("text") or "").strip()
    cmd = text.lower().split("@")[0].split()[0] if text else ""
    entities = msg.get("entities") or []
    custom = [e for e in entities if e.get("type") == "custom_emoji"]
    if custom and user_id in ALLOWED:
        ids = "\n".join(f"<code>{e.get('custom_emoji_id')}</code>" for e in custom)
        send(chat_id, f"🎭 <b>Animated emoji captured!</b>\n{ids}\n"
                      "<i>Send this to Muse and it goes into the buttons.</i>",
             main_keyboard())
        return
    if user_id not in ALLOWED:
        if cmd == "/start":
            print("unauthorized /start from id", user_id, flush=True)
            send(chat_id, f"Your Telegram ID is {user_id}. "
                          "Send it to Muse to get allowlisted, then /switch works.")
        return
    try:
        if cmd in ("/start", "/help", "/menu"):
            send(chat_id, WELCOME, main_keyboard())
            do_status(chat_id)
        elif cmd == "/switch" or text == "🔀 Switch IP":
            do_switch(chat_id)
        elif cmd == "/status" or text == "📊 Status":
            do_status(chat_id)
        elif cmd == "/countries" or text == "🌍 Choose country":
            s = control("/status")
            send(chat_id, "🌍 <b>Choose your exit country</b>\n"
                          "<i>● = current. Every jump is pre-tested first.</i>",
                 country_keyboard(s.get("current")))
        elif cmd == "/ip" or text == "🆔 My exit IP":
            do_ip(chat_id)
        elif cmd == "/timer" or text == "⏱ Timer & rotation":
            do_timer(chat_id)
        elif cmd == "/test" or text == "🧪 Test all exits":
            do_testall(chat_id)
        elif text == "ℹ️ Help":
            send(chat_id, WELCOME, main_keyboard())
        elif cmd.startswith("/goto") and len(text.split()) > 1:
            do_goto(chat_id, text.split()[1].upper()[:2])
    except Exception as e:
        send(chat_id, f"⚠️ Error: {e}", main_keyboard())

def handle_callback(cb):
    user_id = cb.get("from", {}).get("id")
    data = cb.get("data", "")
    msg = cb.get("message", {})
    chat_id = msg.get("chat", {}).get("id")
    edit_id = msg.get("message_id")
    try:
        call("answerCallbackQuery", callback_query_id=cb["id"],
             text="⏳ Pre-testing exit…" if data != "status" else "")
    except Exception:
        pass
    if user_id not in ALLOWED or not chat_id:
        return
    try:
        if data == "switch":
            do_switch(chat_id, edit_id)
        elif data == "status":
            do_status(chat_id, edit_id)
        elif data.startswith("goto:"):
            do_goto(chat_id, data.split(":")[1], edit_id)
        elif data == "testall":
            do_testall(chat_id, edit_id)
        elif data.startswith("interval:"):
            control(f"/interval?seconds={data.split(':')[1]}", post=True)
            do_timer(chat_id, edit_id)
        elif data in ("pause", "resume"):
            control("/" + data, post=True)
            do_timer(chat_id, edit_id)
    except Exception as e:
        send(chat_id, f"⚠️ Error: {e}", main_keyboard())

def setup_profile():
    try:
        call("setMyCommands", commands=json.dumps([
            {"command": "switch", "description": "🔀 Switch exit IP now (pre-tested)"},
            {"command": "status", "description": "📊 Current exit, timer, pool health"},
            {"command": "countries", "description": "🌍 Choose exit country"},
            {"command": "ip", "description": "🆔 Show my exit IP"},
            {"command": "timer", "description": "⏱ Rotation interval / pause"},
            {"command": "test", "description": "🧪 Test all exits, show latency"},
            {"command": "menu", "description": "🛰 Open control panel"},
        ]))
        call("setMyDescription", description=(
            "Psi Switch — control panel for a 6-country rotating exit pool "
            "(🇩🇪 🇬🇧 🇳🇱 🇫🇷 🇨🇭 🇸🇪). Auto-switch every 3 minutes, "
            "every jump pre-tested. Private bot."))
        call("setMyShortDescription",
             short_description="🔀 Rotating exit IP control — 6 countries, pre-tested switches")
        print("profile set", flush=True)
    except Exception as e:
        print("profile setup failed:", e, flush=True)

def main():
    print("psi-bot polling, allowed:", sorted(ALLOWED), flush=True)
    setup_profile()
    offset = 0
    while True:
        try:
            r = call("getUpdates", offset=offset, timeout=50,
                     allowed_updates=json.dumps(["message", "callback_query"]))
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                if "message" in upd:
                    handle_message(upd["message"])
                elif "callback_query" in upd:
                    handle_callback(upd["callback_query"])
        except Exception as e:
            print("poll error:", e, flush=True)
            time.sleep(5)

if __name__ == "__main__":
    main()
