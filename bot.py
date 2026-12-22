import discord
from google import genai
from google.genai import types
import os, asyncio, random
from datetime import datetime, timezone, timedelta
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is alive!")
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), KeepAliveHandler).serve_forever(), daemon=True).start()

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NOTE_CHANNEL_ID = int(os.environ.get("NOTE_CHANNEL_ID", "0"))
MEMORY_CHANNEL_ID = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))
EXPENSE_CHANNEL_ID = int(os.environ.get("EXPENSE_CHANNEL_ID", "0"))
PERIOD_CHANNEL_ID = int(os.environ.get("PERIOD_CHANNEL_ID", "0"))
EVENT_CHANNEL_ID = int(os.environ.get("EVENT_CHANNEL_ID", "0"))

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

channel_histories, channel_worlds = {}, {}
muted_channels, silent_read_channels, proactive_channels = set(), set(), set()
last_active_time, next_proactive_delay, reminded_events = {}, {}, set()
learned_memories, saved_notes, expense_records, period_records, event_records = [], [], [], [], []

def get_tw_now():
    return datetime.now(timezone(timedelta(hours=8)))

def get_tw_time_info():
    now = get_tw_now()
    h = now.hour
    period = "清晨" if 5 <= h < 9 else "上午" if 9 <= h < 12 else "中午" if 12 <= h < 14 else "下午" if 14 <= h < 18 else "晚上" if 18 <= h < 23 else "深夜"
    return now, f"{now.strftime('%Y-%m-%d %H:%M')}（{['週一','週二','週三','週四','週五','週六','週日'][now.weekday()]} {period}）"

def learn_about_user(fact: str) -> str:
    """記住使用者的性格、外觀、喜好、紀念日或互動進展。"""
    if fact not in learned_memories:
        learned_memories.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 {fact}"))
    return "已存進記憶庫。"

def save_note(content: str) -> str:
    """記錄待辦清單或備忘錄。"""
    saved_notes.append(content)
    if ch := bot.get_channel(NOTE_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"📝 {content}"))
    return "已寫入筆記本。"

def read_notes() -> str:
    """查詢備忘錄或清單。"""
    return "\n".join([f"• {i}" for i in saved_notes]) if saved_notes else "目前筆記本是空的。"

def add_expense(item: str, amount: int, category: str = "日常") -> str:
    """記錄花費支出。amount 為整數金額。"""
    rec = f"{get_tw_now().strftime('%Y-%m-%d')} | {category} | {item} | {amount}"
    expense_records.append(rec)
    if ch := bot.get_channel(EXPENSE_CHANNEL_ID or NOTE_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"💰 {rec}"))
    return f"已記帳：{rec} 元"

def get_expense_summary() -> str:
    """查詢花費明細與統計，用於安排花銷與預算。"""
    if not expense_records: return "目前沒有記帳紀錄。"
    ym = get_tw_now().strftime("%Y-%m")
    total = sum(int(r.split("|")[3].strip()) for r in expense_records if r.startswith(ym) and len(r.split("|")) >= 4 and r.split("|")[3].strip().isdigit())
    return f"本月（{ym}）累計支出：{total} 元\n明細：\n" + "\n".join([f"• {r} 元" for r in expense_records[-35:]])

def log_period(start_date: str = "", note: str = "生理期開始") -> str:
    """記錄生理期日期（YYYY-MM-DD，留空則為今天）。"""
    d = start_date.strip() or get_tw_now().strftime("%Y-%m-%d")
    rec = f"{d} | {note}"
    period_records.append(rec)
    if ch := bot.get_channel(PERIOD_CHANNEL_ID or MEMORY_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"🩸 {rec}"))
    return f"已記錄經期：{rec}"

def get_period_info() -> str:
    """查詢歷史經期並推算下次生理期。"""
    if not period_records: return "尚無經期紀錄。"
    try:
        nxt = datetime.strptime(period_records[-1].split("|")[0].strip(), "%Y-%m-%d") + timedelta(days=28)
        days = (nxt.date() - get_tw_now().date()).days
        st = f"距離下次預計經期（{nxt.strftime('%Y-%m-%d')}）還有 {days} 天。" if days >= 0 else f"預計經期（{nxt.strftime('%Y-%m-%d')}）已過 {-days} 天。"
    except: st = ""
    return st + "\n紀錄：\n" + "\n".join([f"• {r}" for r in period_records[-5:]])

def add_event(event_date: str, title: str, event_time: str = "全天") -> str:
    """記錄重要活動或約會。event_date 為 YYYY-MM-DD，event_time 為 HH:MM 或 '全天'。"""
    rec = f"{event_date.strip()} {event_time.strip() or '全天'} | {title.strip()}"
    event_records.append(rec)
    if ch := bot.get_channel(EVENT_CHANNEL_ID or NOTE_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"📅 {rec}"))
    return f"已排入活動：{rec}"

def get_upcoming_events() -> str:
    """查詢未來的活動安排。"""
    today = get_tw_now().strftime("%Y-%m-%d")
    up = sorted([f"• {r}" for r in event_records if r.split()[0] >= today])
    return "\n".join(up[:15]) if up else "目前沒有未來活動。"
