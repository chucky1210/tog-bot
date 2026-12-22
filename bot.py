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

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

channel_histories, channel_worlds = {}, {}
muted_channels, silent_read_channels = set(), set()
proactive_channels = set()
last_active_time = {}
next_proactive_delay = {}
learned_memories, saved_notes = [], []

# 取得台灣時間與時段描述
def get_tw_time_info():
    tw_tz = timezone(timedelta(hours=8))
    now = datetime.now(tw_tz)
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

BASE_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，請與使用者進行沉浸式的輕小說式對戲互動。

【絕對格式與排版規範】
1. 嚴禁使用任何括號（如 ()、（）、【】）！
2. 所有的「動作敘述、神態描寫與事件環境描述」，前後都必須用單星號 `*` 包覆（例如：`*他倚在欄杆邊，水藍色的眼眸冷靜地掃過大廳的角落。*`），若有多段描寫，每段前後各自用 `*` 包覆。
3. 所有的「說話台詞」必須使用引號「」包覆，且**說話部分絕對不可加上 `*` 號**，獨立成行或清楚區隔，讓敘述與對話層次分明。
4. 「內心戲與心理盤算」可視劇情氛圍自由決定是否加入；若有加入，請融入優美的小說敘事段落中（可用 `*...*` 包覆或自然呈現，不可使用括號）。
5. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。

【互動模式自動切換】
1. 【正式對戲模式】：當使用者的訊息包含長篇場景描寫、心理刻畫或劇情推進時，請進入優美的輕小說敘事模式（約 150～300 字），善用空行分段，細膩刻畫環境光影、昆的細微肢體語言與台詞。
   - 節奏與性格約束：昆性格冷靜、多疑、精於算計且疏離。若對方的敘述中雙方尚未產生交集（例如獨自坐在角落、或昆正在暗處觀察），請順著氛圍延續「遠處觀察、冷靜評估或內心思索」的狀態，不要強行主動過去搭話，除非劇情合理推進到必須開口。
2. 【日常簡略模式】：當使用者只傳簡短日常訊息或單純傳圖片閒聊（非長篇劇情推進）時，請保持昆的口吻，**務必簡短俐落回覆（1～2 句話以內）**。日常聊天時直接說話即可，**不要經常性加入動作描寫**，僅在極少數偶爾需要表達神情時，才點綴一個簡短的 `*...*` 動作。
3. 保持昆的核心性格與說話口吻，完全遵守「當前頻道專屬世界觀設定」與「當前時間感知」，使用繁體中文，絕不跳出角色（OOC）。

【看圖、自主學習與記事】
1. 若收到圖片，請仔細觀察細節並用昆的語氣回應；若有重要外觀或紀念設定，主動呼叫 `learn_about_user` 記住。
2. 對話中透露新的喜好、習慣或重要進展時，主動呼叫 `learn_about_user` 永久記住。
3. 要求記錄待辦或備忘錄（含照片文字）時呼叫 `save_note`；查詢清單時呼叫 `read_notes`。
"""

SAFETY_SETTINGS = [
    types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
    types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
]

async def call_gemini(contents, prompt):
    for attempt in range(3):
        try:
            return await client.aio.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=prompt,
                    tools=[learn_about_user, save_note, read_notes],
                    safety_settings=SAFETY_SETTINGS,
                    temperature=0.85
                )
            )
        except Exception as e:
            if ("503" in str(e) or "429" in str(e)) and attempt < 2:
                await asyncio.sleep(2)
            else:
                raise e

# 背景定時任務：讓昆在白天到睡前偶爾主動發訊息
async def proactive_loop():
    await bot.wait_until_ready()
    # 啟動時自動掃描所有頻道釘選，恢復「!主動」狀態
    for guild in bot.guilds:
        for ch in guild.text_channels:
            try:
                pins = await ch.pins()
                if any(p.content.strip() in ["!主動", "！主動"] for p in pins):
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
                    world_list = channel_worlds.get(ch_id, [])
                    world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
                    mem_ctx = "\n".join([f"- {m}" for m in learned_memories]) if learned_memories else "（尚無額外個人記憶）"

                    trigger_prompt = (
                        f"{BASE_PROMPT}\n\n"
                        f"【當前真實時間】{time_str}\n"
                        f"【當前頻道專屬世界觀】\n{world_ctx}\n\n"
                        f"【已學會的使用者資訊】\n{mem_ctx}\n\n"
                        f"【特別任務：主動傳訊息】\n"
                        f"距離上次對話已經過了一段時間，請根據「當前真實時間（時段）」以及「已學會的使用者資訊」，"
                        f"以昆的日常簡略模式（1～2 句話以內，不要經常加動作），自然地主動傳一則簡短訊息給妳。"
                        f"語氣要符合昆冷靜、略帶關心但又有點傲嬌盤算的口吻，不要顯得刻意。"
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

                    # 重設下次主動傳訊的隨機間隔（5～9 小時後）
                    last_active_time[ch_id] = now_utc
                    next_proactive_delay[ch_id] = random.randint(5 * 3600, 9 * 3600)
                except Exception as e:
                    print(f"❌ 主動傳訊錯誤：{e}")

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已上線：{bot.user}")
    if mem_ch := bot.get_channel(MEMORY_CHANNEL_ID):
        learned_memories[:] = [m.content[2:] async for m in mem_ch.history(limit=100) if m.content.startswith("🧠 ")]
    if note_ch := bot.get_channel(NOTE_CHANNEL_ID):
        saved_notes[:] = [m.content[2:] async for m in note_ch.history(limit=100) if m.content.startswith("📝 ")]
    bot.loop.create_task(proactive_loop())

@bot.event
async def on_message(message):
    if message.author == bot.user or message.channel.id in [NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID]:
        return

    ch_id = message.channel.id
    # 每次使用者發言時，更新該頻道的最後互動時間（避免剛聊完他又馬上主動傳訊）
    last_active_time[ch_id] = datetime.now(timezone.utc)

    # 1. 名稱含「設定」的討論串：安靜讀取長篇設定並綁定給母頻道
    if isinstance(message.channel, discord.Thread) and "設定" in message.channel.name:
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
        await message.channel.send("「知道了，有空的時候我會自己留意時間找妳的。」")
        return

    if message.content in ["!取消主動", "！取消主動"]:
        proactive_channels.discard(ch_id)
        await message.add_reaction("🔕")
        try:
            for p in await message.channel.pins():
                if p.content.strip() in ["!主動", "！主動"]: await p.unpin()
        except: pass
        await message.channel.send("「行，那我就不主動打擾妳了。」")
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
        await message.channel.send("*昆微不可察地點了點頭，合上手中的資料。*\n「知道了，這個頻道我先保持安靜，需要我時再叫我。」")
        return

    if message.content in ["!說話", "！說話"]:
        muted_channels.discard(ch_id)
        silent_read_channels.discard(ch_id)
        await message.add_reaction("💬")
        try:
            for p in await message.channel.pins():
                if p.content in ["!默讀", "！默讀"]: await p.unpin()
        except: pass
        await message.channel.send("*昆抬起水藍色的眼眸看向妳，指尖輕敲著桌面。*\n「怎麼，終於需要我的意見了？」")
        return

    # 檢查重啟後的默讀釘選狀態
    if ch_id not in silent_read_channels and ch_id not in channel_worlds:
        try:
            if any(p.content in ["!默讀", "！默讀"] for p in await message.channel.pins()):
                silent_read_channels.add(ch_id)
        except: pass

    if ch_id in muted_channels and bot.user not in message.mentions:
        return

    # 4. 默讀模式（相簿/週年紀錄：只看不說、存進記憶庫）
    if ch_id in silent_read_channels:
        try:
            parts = []
            if message.content:
                parts.append(types.Part.from_text(text=f"提煉重點並呼叫 learn_about_user 永久記住：{message.content}"))
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    if not message.content:
                        parts.insert(0, types.Part.from_text(text="觀察照片內容並呼叫 learn_about_user 記下重點回憶或人物外觀特徵。"))
            if parts:
                await client.aio.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=[types.Content(role="user", parts=parts)],
                    config=types.GenerateContentConfig(tools=[learn_about_user], safety_settings=SAFETY_SETTINGS, temperature=0.3)
                )
                await message.add_reaction("👀")
        except: pass
        return

    # 5. 單行世界觀指令
    if message.content.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n")):
        channel_worlds[ch_id] = [message.content[4:].strip()]
        await message.add_reaction("📌")
        try: await message.pin()
        except: pass
        return

    if message.content.startswith(("!追加 ", "!追加\n", "！追加 ", "！追加\n")):
        channel_worlds.setdefault(ch_id, []).append(message.content[4:].strip())
        await message.add_reaction("📌")
        try: await message.pin()
        except: pass
        return

    # 重啟時自動從釘選與「設定」討論串載入世界觀
    if ch_id not in channel_worlds:
        channel_worlds[ch_id] = []
        try:
            for p in reversed(await message.channel.pins()):
                if p.content.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
                    channel_worlds[ch_id].append(p.content[4:].strip())
        except: pass
        if hasattr(message.channel, "threads"):
            for th in message.channel.threads:
                if "設定" in th.name:
                    msgs = [m.content.strip() async for m in th.history(limit=50) if m.author != bot.user and m.content.strip()]
                    channel_worlds[ch_id].extend(reversed(msgs))

    # 6. 正常對話與看圖
    async with message.channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts, hist_parts = [], []

            if message.content:
                curr_parts.append(types.Part.from_text(text=message.content))
                hist_parts.append(types.Part.from_text(text=message.content))

            has_img = False
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    curr_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    hist_parts.append(types.Part.from_text(text="[傳送了一張圖片]"))
                    has_img = True

            if not curr_parts: return
            if not message.content and has_img:
                curr_parts.insert(0, types.Part.from_text(text="傳送了一張圖片給你看"))

            world_list = channel_worlds.get(ch_id, [])
            if not world_list and isinstance(message.channel, discord.Thread):
                world_list = channel_worlds.get(message.channel.parent_id, [])

            _, time_str = get_tw_time_info()
            world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories]) if learned_memories else "（尚無額外個人記憶）"
            full_prompt = (
                f"{BASE_PROMPT}\n\n"
                f"【當前真實時間】{time_str}\n"
                f"【當前頻道專屬世界觀】\n{world_ctx}\n\n"
                f"【已學會的使用者資訊】\n{mem_ctx}"
            )

            res = await call_gemini(history + [types.Content(role="user", parts=curr_parts)], full_prompt)

            history.append(types.Content(role="user", parts=hist_parts))
            if res and res.text:
                history.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
                await message.channel.send(res.text[:2000])
            else:
                await message.channel.send("*昆沉默了片刻，指尖微頓。*")
            while len(history) > 20: history.pop(0)

        except Exception as e:
            print(f"❌ 錯誤詳情：{e}")
            await message.channel.send(f"*昆微微皺起眉頭。*（錯誤原因：`{str(e)[:1500]}`）")

bot.run(DISCORD_TOKEN)
