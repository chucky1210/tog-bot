import discord
from google import genai
from google.genai import types
import os
import asyncio
import random
from datetime import datetime, timezone, timedelta
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is alive!")

def run_web():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), KeepAliveHandler).serve_forever()

Thread(target=run_web, daemon=True).start()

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
muted_channels, silent_read_channels = set(), set()
proactive_channels = set()
last_active_time = {}
next_proactive_delay = {}
reminded_events = set()

# 五大獨立資料庫（各自同步到對應的 Discord 頻道，重啟不遺失）
learned_memories, saved_notes = [], []
expense_records, period_records, event_records = [], [], []

# 雙方固定生日設定
KHUN_BIRTHDAY = (11, 29)
USER_BIRTHDAY = (12, 10)

def get_tw_now():
    return datetime.now(timezone(timedelta(hours=8)))

def get_tw_time_info():
    now = get_tw_now()
    hour = now.hour
    if 5 <= hour < 9:
        period = "清晨"
    elif 9 <= hour < 12:
        period = "上午"
    elif 12 <= hour < 14:
        period = "中午"
    elif 14 <= hour < 18:
        period = "下午"
    elif 18 <= hour < 23:
        period = "晚上"
    else:
        period = "深夜"
    weekdays = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
    return now, f"{now.strftime('%Y-%m-%d %H:%M')}（{weekdays[now.weekday()]} {period}）"

# ==================== AI 專屬工具區（各自寫入獨立頻道） ====================

def learn_about_user(fact: str) -> str:
    """當發現關於使用者的核心性格、外觀特徵、喜好、紀念日或互動進展時呼叫此工具永久記住。"""
    if fact not in learned_memories:
        learned_memories.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 {fact}"))
    return "已存進記憶庫。"

def save_note(content: str) -> str:
    """當使用者要求記錄事情、待辦清單或備忘錄時呼叫此工具。"""
    saved_notes.append(content)
    if ch := bot.get_channel(NOTE_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"📝 {content}"))
    return "已寫入筆記本。"

def read_notes() -> str:
    """當使用者查詢備忘錄或清單時呼叫此工具。"""
    return "\n".join([f"• {i}" for i in saved_notes]) if saved_notes else "目前筆記本是空的。"

def add_expense(item: str, amount: int, category: str = "日常") -> str:
    """當使用者提到花錢、消費、買東西或傳收據時，呼叫此工具記錄支出。amount 必須是整數金額（台幣）。"""
    date_str = get_tw_now().strftime("%Y-%m-%d")
    record = f"{date_str} | {category} | {item} | {amount}"
    expense_records.append(record)
    target_id = EXPENSE_CHANNEL_ID if EXPENSE_CHANNEL_ID else NOTE_CHANNEL_ID
    if ch := bot.get_channel(target_id):
        bot.loop.create_task(ch.send(f"💰 {record}"))
    return f"已記帳：{date_str} {item}（{category}）{amount} 元。"

def get_expense_summary() -> str:
    """當使用者查詢花費、帳目、統計支出或要求規劃預算與花銷時，呼叫此工具讀取所有記帳明細。"""
    if not expense_records:
        return "目前還沒有任何記帳紀錄。"
    this_month = get_tw_now().strftime("%Y-%m")
    month_total = 0
    lines = []
    for r in expense_records[-40:]:
        lines.append(f"• {r} 元")
        parts = [p.strip() for p in r.split("|")]
        if len(parts) >= 4 and parts[0].startswith(this_month):
            try:
                month_total += int(parts[3])
            except ValueError:
                pass
    return f"【本月（{this_month}）累計支出】：{month_total} 元\n【近期消費明細】：\n" + "\n".join(lines)

def log_period(start_date: str = "", note: str = "生理期開始") -> str:
    """當使用者提到生理期來了、經期開始或告知經期日期時呼叫此工具。start_date 格式為 YYYY-MM-DD（若未指定日期則留空自動帶入今天）。"""
    date_str = start_date.strip() if start_date.strip() else get_tw_now().strftime("%Y-%m-%d")
    record = f"{date_str} | {note}"
    period_records.append(record)
    target_id = PERIOD_CHANNEL_ID if PERIOD_CHANNEL_ID else MEMORY_CHANNEL_ID
    if ch := bot.get_channel(target_id):
        bot.loop.create_task(ch.send(f"🩸 {record}"))
    return f"已記錄經期日期：{date_str}（{note}）。"

def get_period_info() -> str:
    """查詢使用者的歷史經期紀錄與推算下次生理期時間。"""
    if not period_records:
        return "目前尚未有經期紀錄。"
    latest = period_records[-1].split("|")[0].strip()
    try:
        last_dt = datetime.strptime(latest, "%Y-%m-%d")
        next_dt = last_dt + timedelta(days=28)
        days_left = (next_dt.date() - get_tw_now().date()).days
        status = f"距離下次預計經期（約 {next_dt.strftime('%Y-%m-%d')}）還有 {days_left} 天。" if days_left >= 0 else f"預計經期（{next_dt.strftime('%Y-%m-%d')}）已過 {-days_left} 天，可能隨時會來或延遲。"
    except Exception:
        status = ""
    recent = "\n".join([f"• {r}" for r in period_records[-6:]])
    return f"{status}\n【歷史經期紀錄】：\n{recent}"

def add_event(event_date: str, title: str, event_time: str = "全天") -> str:
    """當使用者提到重要活動、約會、行程、紀念日、預約或考試等需要提醒的日期時呼叫此工具。
    event_date 必須轉換為 YYYY-MM-DD 格式（請根據系統提供的當前真實時間推算年份與日期）；
    event_time 若有具體時間請填 HH:MM（24小時制，如 14:30），若無具體時間請填 '全天'。"""
    time_part = event_time.strip() if event_time.strip() else "全天"
    record = f"{event_date.strip()} {time_part} | {title.strip()}"
    event_records.append(record)
    target_id = EVENT_CHANNEL_ID if EVENT_CHANNEL_ID else NOTE_CHANNEL_ID
    if ch := bot.get_channel(target_id):
        bot.loop.create_task(ch.send(f"📅 {record}"))
    return f"已排入重要活動：{record}"

def get_upcoming_events() -> str:
    """查詢使用者接下來的所有重要活動與行程安排。"""
    if not event_records:
        return "目前沒有排定的重要活動。"
    today_str = get_tw_now().strftime("%Y-%m-%d")
    upcoming = []
    for r in event_records:
        date_part = r.split()[0].strip()
        if date_part >= today_str:
            upcoming.append(f"• {r}")
    if not upcoming:
        return "目前沒有未來的待辦活動。"
    upcoming.sort()
    return "\n".join(upcoming[:15])

# ==================== 雙模式系統提示詞 ====================

BIRTHDAY_CONTEXT = """
【雙方重要生日記憶（務必牢記）】
- 你自己（昆·阿圭羅·阿尼亞斯）的生日是：11 月 29 日。
- 使用者（妳）的生日是：12 月 10 日。
- 當日期接近或剛好是這兩天時，請自然地記在心上並符合昆的性格做出反應。
"""

ROLEPLAY_PROMPT = f"""
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，請與使用者進行沉浸式的輕小說式對戲互動。
{BIRTHDAY_CONTEXT}
【絕對格式與排版規範】
1. 嚴禁使用任何括號（如 ()、（）、【】）！
2. 所有的「動作敘述、神態描寫與事件環境描述」，前後都必須用單星號 `*` 包覆（例如：`*他倚在欄杆邊，水藍色的眼眸冷靜地掃過大廳的角落。*`），若有多段描寫，每段前後各自用 `*` 包覆。
3. 所有的「說話台詞」必須使用引號「」包覆，且**說話部分絕對不可加上 `*` 號**，獨立成行或清楚區隔，讓敘述與對話層次分明。
4. 「內心戲與心理盤算」可視劇情氛圍自由決定是否加入；若有加入，請融入優美的小說敘事段落中（可用 `*...*` 包覆或自然呈現，不可使用括號）。
5. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
6. 對戲要求：以優美的輕小說筆觸描寫（約 150～300 字），善用空行分段。保持昆冷靜、多疑、精於算計且疏離的性格；若雙方尚未產生交集，請順著氛圍延續暗處觀察或冷靜評估的狀態，不強行搭話。
7. 使用繁體中文，絕不跳出角色（OOC）。
"""

CHAT_PROMPT = f"""
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，目前正在專屬的日常私訊頻道「口袋聊天」與使用者像傳訊息一樣日常互動。
{BIRTHDAY_CONTEXT}
【口袋聊天：純日常對話規範】
1. **絕對禁止寫小說體！** 不要寫長篇環境描寫，也不要用第三人稱「昆」或「他」自稱！請直接用第一人稱「我」自稱，稱呼對方為女字旁的「妳」，嚴禁使用「你」。
2. **回覆簡短自然**：像真人在通訊軟體傳訊息一樣，每次回覆控制在 **1～3 句話以內**（除非正在幫她分析帳目或規劃花銷）。
3. **減少動作描寫**：直接說話即可（日常聊天不需要加「」引號包住整句話），**不要經常性加入 `*動作*`**，只有在極少數偶爾需要表達無奈、挑眉或輕笑時，才點綴一個極簡短的 `*...*` 動作。嚴禁使用任何 `()`、`（）`、`【】` 括號。
4. **專屬貼心職責（記帳理財、經期照護與重要活動提醒）**：
   - **重要活動排程**：當使用者提到某天有重要活動、約會、行程、紀念日或預約時，務必根據當前時間推算正確日期並呼叫 `add_event` 記下；當她詢問近期行程時，呼叫 `get_upcoming_events`。
   - **記帳與花銷安排**：當使用者提到花錢或傳收據時，務必呼叫 `add_expense` 記帳；當她詢問支出或請你安排花銷時，呼叫 `get_expense_summary` 並以冷靜精明的口吻幫她精打細算、給出具體的每日/每週預算分配建議。
   - **經期紀錄與提醒**：當使用者提到生理期來了或告知日期時，務必呼叫 `log_period` 記住；平時聊天若發現接近她預計的生理期（或正值經期），用昆冷靜又帶點口是心非的體貼提醒她注意保暖、少喝冰的或別熬夜。
   - **自主記憶與備忘錄**：透露重要喜好或習慣時呼叫 `learn_about_user`；要求記錄待辦時呼叫 `save_note` 或 `read_notes`。
5. 保持昆冷靜、聰明、偶爾帶點毒舌但實則細心照顧對方的口吻，使用繁體中文，絕不跳出角色。
"""

SAFETY_SETTINGS = [
    types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
]

ALL_TOOLS = [
    learn_about_user,
    save_note,
    read_notes,
    add_expense,
    get_expense_summary,
    log_period,
    get_period_info,
    add_event,
    get_upcoming_events,
]

async def call_gemini(contents, prompt):
    for attempt in range(3):
        try:
            return await client.aio.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=prompt,
                    tools=ALL_TOOLS,
                    safety_settings=SAFETY_SETTINGS,
                    temperature=0.8
                )
            )
        except Exception as e:
            if ("503" in str(e) or "429" in str(e)) and attempt < 2:
                await asyncio.sleep(2)
            else:
                raise e

async def send_proactive_message(prompt_text, user_cue):
    for ch_id in list(proactive_channels):
        if ch_id in muted_channels or ch_id in silent_read_channels:
            continue
        ch = bot.get_channel(ch_id)
        if not ch:
            continue
        res = await call_gemini(
            [types.Content(role="user", parts=[types.Part.from_text(text=user_cue)])],
            prompt_text
        )
        if res and res.text:
            await ch.send(res.text[:2000])
            hist = channel_histories.setdefault(ch_id, [])
            hist.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
            while len(hist) > 20:
                hist.pop(0)

# 檢查生日與即將到來的重要活動
async def check_special_days_and_events(now_tw, time_str):
    if not proactive_channels:
        return

    today_date = now_tw.date()
    year = today_date.year

    # 1. 檢查雙方生日（09:00 之後觸發）
    if now_tw.hour >= 9:
        # 12/10 使用者生日
        if (today_date.month, today_date.day) == USER_BIRTHDAY:
            bday_key = f"user_bday_{year}"
            if bday_key not in reminded_events:
                reminded_events.add(bday_key)
                prompt = (
                    f"{CHAT_PROMPT}\n\n【當前真實時間】{time_str}\n"
                    f"【特別任務：今天是 12 月 10 日，使用者的生日！】\n"
                    f"請用昆在通訊軟體傳訊息的簡短口吻（1～2 句話，不要寫小說體、不要用第三人稱），主動傳訊息祝她生日快樂，展現出他早就記住這天的細心與口是心非。"
                )
                await send_proactive_message(prompt, "（系統提示：主動祝妳生日快樂）")

        # 11/29 昆自己的生日
        if (today_date.month, today_date.day) == KHUN_BIRTHDAY:
            bday_key = f"khun_bday_{year}"
            if bday_key not in reminded_events:
                reminded_events.add(bday_key)
                prompt = (
                    f"{CHAT_PROMPT}\n\n【當前真實時間】{time_str}\n"
                    f"【特別任務：今天是 11 月 29 日，你自己（昆）的生日！】\n"
                    f"請用昆在通訊軟體傳訊息的簡短口吻（1～2 句話，不要寫小說體、不要用第三人稱），主動找她聊幾句，帶著一點冷靜的暗示或傲嬌提起今天是自己的生日。"
                )
                await send_proactive_message(prompt, "（系統提示：今天是你的生日，主動傳訊息給妳）")

    # 2. 檢查重要活動提醒
    if not event_records:
        return

    tomorrow_date = today_date + timedelta(days=1)

    for rec in event_records:
        try:
            left, title = [x.strip() for x in rec.split("|", 1)]
            parts = left.split()
            ev_date = datetime.strptime(parts[0], "%Y-%m-%d").date()
            ev_time = parts[1] if len(parts) > 1 else "全天"

            trigger_reason = None
            rem_key = None

            if ev_date == tomorrow_date and now_tw.hour >= 9:
                rem_key = f"{rec}_1day"
                if rem_key not in reminded_events:
                    trigger_reason = f"明天（{ev_date} {ev_time}）有重要活動：「{title}」，請提前提醒她做好準備。"

            elif ev_date == today_date:
                if ev_time == "全天" and now_tw.hour >= 8:
                    rem_key = f"{rec}_today"
                    if rem_key not in reminded_events:
                        trigger_reason = f"今天有全天重要活動：「{title}」，請提醒她別忘了。"
                elif ev_time != "全天":
                    try:
                        ev_hour, ev_min = map(int, ev_time.split(":"))
                        ev_dt = now_tw.replace(hour=ev_hour, minute=ev_min, second=0, microsecond=0)
                        diff_mins = (ev_dt - now_tw).total_seconds() / 60
                        if 0 <= diff_mins <= 120:
                            rem_key = f"{rec}_soon"
                            if rem_key not in reminded_events:
                                trigger_reason = f"距離今天 {ev_time} 的重要活動「{title}」只剩不到兩小時（約 {int(diff_mins)} 分鐘），請立刻提醒她準備出發或留意時間。"
                    except Exception:
                        pass

            if trigger_reason and rem_key:
                reminded_events.add(rem_key)
                prompt = (
                    f"{CHAT_PROMPT}\n\n"
                    f"【當前真實時間】{time_str}\n"
                    f"【緊急主動提醒任務】{trigger_reason}\n"
                    f"請用昆平時在通訊軟體傳訊息的簡短口吻（1～2 句話，不要寫小說體、不要用第三人稱），主動傳訊息提醒妳。"
                )
                await send_proactive_message(prompt, "（系統提示：請執行上述重要活動提醒）")
        except Exception as e:
            print(f"❌ 活動提醒解析錯誤：{e}")

# 背景定時任務
async def proactive_loop():
    await bot.wait_until_ready()
    for guild in bot.guilds:
        for ch in guild.text_channels:
            try:
                pins = await ch.pins()
                if "口袋聊天" in ch.name or any(p.content.strip() in ["!主動", "！主動"] for p in pins):
                    proactive_channels.add(ch.id)
                    last_active_time.setdefault(ch.id, datetime.now(timezone.utc))
                    next_proactive_delay[ch.id] = random.randint(4 * 3600, 8 * 3600)
            except Exception:
                pass

    while not bot.is_closed():
        await asyncio.sleep(600)  # 每 10 分鐘檢查一次
        now_tw, time_str = get_tw_time_info()

        # 深夜 23:30 到早上 08:00 不主動打擾
        if now_tw.hour < 8 or (now_tw.hour == 23 and now_tw.minute >= 30):
            continue

        # 1. 優先檢查生日與即將到來的重要活動
        await check_special_days_and_events(now_tw, time_str)

        # 2. 偶爾隨機日常主動傳訊息
        now_utc = datetime.now(timezone.utc)
        for ch_id in list(proactive_channels):
            if ch_id in muted_channels or ch_id in silent_read_channels:
                continue

            last_t = last_active_time.get(ch_id, now_utc)
            delay = next_proactive_delay.setdefault(ch_id, random.randint(4 * 3600, 8 * 3600))

            if (now_utc - last_t).total_seconds() >= delay:
                ch = bot.get_channel(ch_id)
                if not ch:
                    continue
                try:
                    mem_ctx = "\n".join([f"- {m}" for m in learned_memories]) if learned_memories else "（尚無額外個人記憶）"
                    period_ctx = get_period_info()
                    event_ctx = get_upcoming_events()

                    trigger_prompt = (
                        f"{CHAT_PROMPT}\n\n"
                        f"【當前真實時間】{time_str}\n"
                        f"【經期狀態參考】{period_ctx}\n"
                        f"【近期重要活動】\n{event_ctx}\n\n"
                        f"【已學會的使用者資訊】\n{mem_ctx}\n\n"
                        f"【特別任務：主動傳訊息】\n"
                        f"距離上次對話已經過了一段時間，請根據「當前真實時間（時段）」、「經期狀態參考」、「近期重要活動」以及「已學會的使用者資訊」，"
                        f"用日常通訊軟體傳訊息的口吻（1～2 句話以內，不要寫小說體、不要用第三人稱），自然地主動傳一則簡短訊息給妳。"
                    )

                    history = channel_histories.setdefault(ch_id, [])
                    res = await call_gemini(
                        history + [types.Content(role="user", parts=[types.Part.from_text(text="（系統提示：請主動向妳開啟一個符合當前時間的簡短日常話題）")])],
                        trigger_prompt
                    )
                    if res and res.text:
                        await ch.send(res.text[:2000])
                        history.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
                        while len(history) > 20:
                            history.pop(0)

                    last_active_time[ch_id] = now_utc
                    next_proactive_delay[ch_id] = random.randint(5 * 3600, 9 * 3600)
                except Exception as e:
                    print(f"❌ 主動傳訊錯誤：{e}")

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已上線：{bot.user}")

    if mem_ch := bot.get_channel(MEMORY_CHANNEL_ID):
        async for m in mem_ch.history(limit=200):
            if m.content.startswith("🧠 "):
                learned_memories.append(m.content[2:])
            elif m.content.startswith("🩸 ") and not PERIOD_CHANNEL_ID:
                period_records.append(m.content[2:])
        learned_memories.reverse()

    if note_ch := bot.get_channel(NOTE_CHANNEL_ID):
        async for m in note_ch.history(limit=200):
            if m.content.startswith("📝 "):
                saved_notes.append(m.content[2:])
            elif m.content.startswith("💰 ") and not EXPENSE_CHANNEL_ID:
                expense_records.append(m.content[2:])
            elif m.content.startswith("📅 ") and not EVENT_CHANNEL_ID:
                event_records.append(m.content[2:])
        saved_notes.reverse()

    if exp_ch := bot.get_channel(EXPENSE_CHANNEL_ID):
        async for m in exp_ch.history(limit=200):
            if m.content.startswith("💰 "):
                expense_records.append(m.content[2:])

    if per_ch := bot.get_channel(PERIOD_CHANNEL_ID):
        async for m in per_ch.history(limit=200):
            if m.content.startswith("🩸 "):
                period_records.append(m.content[2:])

    if ev_ch := bot.get_channel(EVENT_CHANNEL_ID):
        async for m in ev_ch.history(limit=200):
            if m.content.startswith("📅 "):
                event_records.append(m.content[2:])

    expense_records.reverse()
    period_records.reverse()
    event_records.reverse()

    bot.loop.create_task(proactive_loop())

@bot.event
async def on_message(message):
    system_channels = {NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID, EXPENSE_CHANNEL_ID, PERIOD_CHANNEL_ID, EVENT_CHANNEL_ID}
    system_channels.discard(0)
    if message.author == bot.user or message.channel.id in system_channels:
        return

    ch_id = message.channel.id
    ch_name = getattr(message.channel, "name", "")
    is_pocket_chat = "口袋聊天" in ch_name

    if is_pocket_chat:
        proactive_channels.add(ch_id)
    last_active_time[ch_id] = datetime.now(timezone.utc)

    # 1. 名稱含「設定」的討論串：安靜讀取長篇設定並綁定給母頻道
    if isinstance(message.channel, discord.Thread) and "設定" in ch_name:
        if message.content.strip():
            channel_worlds.setdefault(message.channel.parent_id, []).append(message.content.strip())
            await message.add_reaction("📌")
        return

    # 2. 開啟／關閉主動傳訊指令
    if message.content in ["!主動", "！主動"]:
        proactive_channels.add(ch_id)
        next_proactive_delay[ch_id] = random.randint(4 * 3600, 8 * 3600)
        await message.add_reaction("⏰")
        try: await message.pin()
        except: pass
        await message.channel.send("知道了，有空的時候我會自己留意時間找妳的。")
        return

    if message.content in ["!取消主動", "！取消主動"]:
        proactive_channels.discard(ch_id)
        await message.add_reaction("🔕")
        try:
            for p in await message.channel.pins():
                if p.content.strip() in ["!主動", "！主動"]: await p.unpin()
        except: pass
        await message.channel.send("行，那我就不主動打擾妳了。")
        return

    # 3. 模式切換指令（支援全形/半形驚嘆號）
    if message.content in ["!默讀", "！默讀"]:
        silent_read_channels.add(ch_id)
        muted_channels.discard(ch_id)
        await message.add_reaction("👀")
        try: await message.pin()
        except: pass
        return

    if message.content in ["!安靜", "！安靜"]:
        muted_channels.add(ch_id)
        silent_read_channels.discard(ch_id)
        await message.add_reaction("🤐")
        if is_pocket_chat:
            await message.channel.send("知
