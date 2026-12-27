import os, json, sqlite3, time, hmac, hashlib, asyncio, threading
from urllib.parse import parse_qsl
from flask import Flask, request, jsonify, send_from_directory
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler

TOKEN = os.environ.get("BOT_TOKEN", "")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "")
DB = os.environ.get("DB_PATH", "farm.sqlite3")
app = Flask(__name__, static_folder="web")

def connect():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with connect() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY, name TEXT, points INTEGER DEFAULT 0,
        chickens INTEGER DEFAULT 0, feed INTEGER DEFAULT 0,
        free_used INTEGER DEFAULT 0, last_collect INTEGER DEFAULT 0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS daily_tasks(
        user_id INTEGER, day TEXT, task TEXT, PRIMARY KEY(user_id,day,task))""")

def telegram_user(raw):
    if not TOKEN or not raw:
        return None
    try:
        values = dict(parse_qsl(raw, keep_blank_values=True))
        received = values.pop("hash")
        auth_date = int(values.get("auth_date", "0"))
        if time.time() - auth_date > 86400:
            return None
        check = "\n".join(f"{k}={v}" for k,v in sorted(values.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received, expected):
            return None
        return json.loads(values["user"])
    except Exception:
        return None

def player():
    u = telegram_user(request.headers.get("X-Telegram-Init-Data", ""))
    if not u:
        return None
    uid, name = int(u["id"]), (u.get("first_name") or "لاعب")[:80]
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO players(user_id,name) VALUES(?,?)", (uid,name))
        c.execute("UPDATE players SET name=? WHERE user_id=?", (name,uid))
        row = c.execute("SELECT * FROM players WHERE user_id=?", (uid,)).fetchone()
    return dict(row)

@app.get("/")
def home():
    return send_from_directory("web", "index.html")

@app.get("/api/state")
def state():
    p = player()
    if not p: return jsonify(error="افتح اللعبة من زر البوت داخل تيليجرام."), 401
    elapsed = max(0, int(time.time()) - p["last_collect"])
    ready = min(4, elapsed // 21600) * p["chickens"]
    return jsonify(name=p["name"], points=p["points"], chickens=p["chickens"],
                   feed=p["feed"], eggs_ready=ready, free_used=bool(p["free_used"]))

@app.post("/api/collect")
def collect():
    p = player()
    if not p: return jsonify(error="افتح اللعبة من تيليجرام."), 401
    now = int(time.time())
    with connect() as c:
        row = c.execute("SELECT * FROM players WHERE user_id=?", (p["user_id"],)).fetchone()
        cycles = min(4, max(0, now-row["last_collect"]) // 21600)
        eggs = cycles * row["chickens"]
        if eggs < 1: return jsonify(error="لا يوجد بيض جاهز للجمع بعد."), 400
        c.execute("UPDATE players SET points=points+?,last_collect=? WHERE user_id=?",
                  (eggs,now,p["user_id"]))
    return jsonify(ok=True, collected=eggs)

@app.post("/api/free-chicken")
def free_chicken():
    p = player()
    if not p: return jsonify(error="افتح اللعبة من تيليجرام."), 401
    with connect() as c:
        row = c.execute("SELECT free_used FROM players WHERE user_id=?", (p["user_id"],)).fetchone()
        if row["free_used"]: return jsonify(error="استلمت الدجاجة المجانية سابقاً."), 400
        c.execute("UPDATE players SET chickens=chickens+1,free_used=1 WHERE user_id=?", (p["user_id"],))
    return jsonify(ok=True)

@app.post("/api/daily-task")
def daily_task():
    p = player()
    if not p: return jsonify(error="افتح اللعبة من تيليجرام."), 401
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with connect() as c:
        try:
            c.execute("INSERT INTO daily_tasks VALUES(?,?,?)", (p["user_id"],day,"visit"))
        except sqlite3.IntegrityError:
            return jsonify(error="أنجزت مهمة اليوم بالفعل."), 400
        c.execute("UPDATE players SET feed=feed+1 WHERE user_id=?", (p["user_id"],))
    return jsonify(ok=True)

async def start(update, context):
    if not WEBAPP_URL.startswith("https://"):
        await update.message.reply_text("اللعبة قيد الإعداد. سيتم تفعيل زر المزرعة بعد نشرها برابط HTTPS.")
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("افتح المزرعة الذهبية 🐔",
                    web_app=WebAppInfo(url=WEBAPP_URL))]])
    await update.message.reply_text("أهلاً بك في المزرعة الذهبية!", reply_markup=kb)

def bot_thread():
    async def main():
        bot = Application.builder().token(TOKEN).build()
        bot.add_handler(CommandHandler("start", start))
        await bot.initialize()
        await bot.start()
        await bot.updater.start_polling()
        while True: await asyncio.sleep(3600)
    asyncio.run(main())

if __name__ == "__main__":
    init_db()
    if TOKEN: threading.Thread(target=bot_thread, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT","8080")))
