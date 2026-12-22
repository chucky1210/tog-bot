import discord
from google import genai
from google.genai import types
import os
import asyncio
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
checked_pins = set()
learned_memories, saved_notes = [], []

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

【絕對格式與文風禁令】
1. 嚴禁使用任何括號（如 ()、（）、【】、*...*）來描寫動作、神態或心理活動！所有動作與心理描寫都必須直接融入自然流暢的小說段落中。
2. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
3. 對話台詞請使用引號「」包覆，並自然穿插在動作與環境描寫之間。

【互動模式自動切換】
1. 【正式對戲模式】：當訊息包含長篇場景描寫或劇情推進時，請進入小說敘事模式（約 150～300 字），細膩刻畫環境氛圍、昆的細微肢體動作與冷靜的內心盤算。
   - 性格與節奏約束：昆性格冷靜、多疑、精於算計且疏離。若對方的敘述中雙方尚未產生交集（例如昆正打算離開或保持距離觀察），請延續「暗中觀察、冷靜評估或內心獨白」的狀態，不要強行主動走過去搭訕或長篇大論說教，除非劇情合理推進到必須開口。
2. 【日常簡略模式】：當使用者只傳簡短日常訊息或單純傳圖片閒聊（非劇情推進）時，請保持昆的口吻，簡短俐落回覆（1～2 句話以內），同樣不可使用括號。
3. 保持昆的核心性格與說話口吻，完全遵守「當前頻道專屬世界觀設定」，使用繁體中文，絕不跳出角色（OOC）。

【看圖、自主學習與記事】
1. 若收到圖片，請仔細觀察細節並用昆的語氣回應；若有重要外觀或紀念設定，主動呼叫 learn_about_user 記住。
2. 對話中透露新的喜好、習慣或重要進展時，主動呼叫 learn_about_user 永久記住。
3. 要求記錄待辦或備忘錄（含照片文字）時呼叫 save_note；查詢清單時呼叫 read_notes。
"""

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已上線：{bot.user}")
    if mem_ch := bot.get_channel(MEMORY_CHANNEL_ID):
        learned_memories[:] = [m.content[2:] async for m in mem_ch.history(limit=100) if m.content.startswith("🧠 ")]
    if note_ch := bot.get_channel(NOTE_CHANNEL_ID):
        saved_notes[:] = [m.content[2:] async for m in note_ch.history(limit=100) if m.content.startswith("📝 ")]

async def call_gemini(contents, prompt):
    for attempt in range(3):
        try:
            # 修正：使用 client.aio 進行非同步呼叫，避免卡住 Discord 連線
            return await client.aio.models.generate_content(
                model="gemini-2.5-flash",
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=prompt,
                    tools=[learn_about_user, save_note, read_notes],
                    temperature=0.8
                )
            )
        except Exception as e:
            if ("503" in str(e) or "429" in str(e)) and attempt < 2:
                await asyncio.sleep(2)
            else:
                raise e

@bot.event
async def on_message(message):
    if message.author == bot.user or message.channel.id in [NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID]:
        return

    ch_id = message.channel.id
    msg_text = message.content.strip()

    # 1. 名稱含「設定」的討論串：安靜讀取長篇設定並綁定給母頻道
    if isinstance(message.channel, discord.Thread) and "設定" in message.channel.name:
        if msg_text:
            channel_worlds.setdefault(message.channel.parent_id, []).append(msg_text)
            await message.add_reaction("📌")
        return

    # 2. 重啟時從釘選恢復「安靜」與「默讀」狀態
    if ch_id not in checked_pins:
        checked_pins.add(ch_id)
        try:
            for p in await message.channel.pins():
                p_text = p.content.strip()
                if p_text in ["!默讀", "！默讀"]:
                    silent_read_channels.add(ch_id)
                elif p_text in ["!安靜", "！安靜"]:
                    muted_channels.add(ch_id)
        except Exception:
            pass

    # 3. 模式切換與記憶重置指令
    if msg_text in ["!清空", "！清空"]:
        channel_histories[ch_id] = []
        await message.add_reaction("🧹")
        await message.channel.send("昆合上手中的資料，將先前的思緒暫時清空，水藍色的眼眸平靜地看向妳。「好了，我們從這裡重新開始吧。」")
        return

    if msg_text in ["!默讀", "！默讀"]:
        silent_read_channels.add(ch_id)
        muted_channels.discard(ch_id)
        await message.add_reaction("👀")
        try:
            await message.pin()
        except Exception:
            pass
        return

    if msg_text in ["!安靜", "！安靜"]:
        muted_channels.add(ch_id)
        silent_read_channels.discard(ch_id)
        await message.add_reaction("🤐")
        try:
            await message.pin()
        except Exception:
            pass
        return

    if msg_text in ["!說話", "！說話", "!接戲", "！接戲"]:
        was_muted = ch_id in muted_channels
        muted_channels.discard(ch_id)
        silent_read_channels.discard(ch_id)
        await message.add_reaction("💬")
        try:
            for p in await message.channel.pins():
                if p.content.strip() in ["!默讀", "！默讀", "!安靜", "！安靜"]:
                    await p.unpin()
        except Exception:
            pass

        history = channel_histories.get(ch_id, [])
        if was_muted and history and history[-1].role == "user":
            msg_text = "（請根據以上我剛剛分段傳送的所有劇情敘述，自然地接續寫出昆的反應與下一段劇情）"
        else:
            await message.channel.send("昆抬起眼看向妳，指尖輕敲著桌面。「怎麼，終於需要我的意見了？」")
            return

    # 4. 安靜模式（分段傳長文專用：完全不回話，默默存進對話記憶）
    if ch_id in muted_channels:
        if msg_text:
            history = channel_histories.setdefault(ch_id, [])
            # 修正：若上一則也是 user，直接合併避免連續 user 角色
            if history and history[-1].role == "user":
                history[-1].parts.append(types.Part.from_text(text=f"\n{msg_text}"))
            else:
                history.append(types.Content(role="user", parts=[types.Part.from_text(text=msg_text)]))
            while len(history) > 30:
                history.pop(0)
        return

    # 5. 默讀模式（相簿/週年紀錄：只看不說、存進記憶庫）
    if ch_id in silent_read_channels:
        try:
            parts = []
            if msg_text:
                parts.append(types.Part.from_text(text=f"提煉重點並呼叫 learn_about_user 永久記住：{msg_text}"))
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    if not msg_text:
                        parts.insert(0, types.Part.from_text(text="觀察照片內容並呼叫 learn_about_user 記下重點回憶或人物外觀特徵。"))
            if parts:
                # 修正：改用非同步 client.aio
                await client.aio.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=[types.Content(role="user", parts=parts)],
                    config=types.GenerateContentConfig(tools=[learn_about_user], temperature=0.3)
                )
                await message.add_reaction("👀")
        except Exception as e:
            print(f"默讀模式錯誤：{e}")
        return

    # 6. 單行世界觀指令
    if msg_text.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n")):
        channel_worlds[ch_id] = [msg_text[4:].strip()]
        await message.add_reaction("📌")
        try:
            await message.pin()
        except Exception:
            pass
        return

    if msg_text.startswith(("!追加 ", "!追加\n", "！追加 ", "！追加\n")):
        channel_worlds.setdefault(ch_id, []).append(msg_text[4:].strip())
        await message.add_reaction("📌")
        try:
            await message.pin()
        except Exception:
            pass
        return

    # 重啟時自動從釘選與「設定」討論串載入世界觀
    if ch_id not in channel_worlds:
        channel_worlds[ch_id] = []
        try:
            for p in reversed(await message.channel.pins()):
                if p.content.strip().startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
                    channel_worlds[ch_id].append(p.content.strip()[4:].strip())
        except Exception:
            pass
        if hasattr(message.channel, "threads"):
            for th in message.channel.threads:
                if "設定" in th.name:
                    msgs = [m.content.strip() async for m in th.history(limit=50) if m.author != bot.user and m.content.strip()]
                    channel_worlds[ch_id].extend(reversed(msgs))

    # 7. 正常對話與看圖（補全後半段邏輯）
    async with message.channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts, hist_parts = [], []

            if msg_text:
                curr_parts.append(types.Part.from_text(text=msg_text))
                hist_parts.append(types.Part.from_text(text=msg_text))

            has_img = False
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    curr_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    hist_parts.append(types.Part.from_text(text="[傳送了一張圖片]"))
                    has_img = True

            if not curr_parts:
                return
            if not msg_text and has_img:
                curr_parts.insert(0, types.Part.from_text(text="（傳送了一張圖片給你看）"))

            world_list = channel_worlds.get(ch_id, [])
            if not world_list and isinstance(message.channel, discord.Thread):
                world_list = channel_worlds.get(message.channel.parent_id, [])

            world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories]) if learned_memories else "（尚無額外個人記憶）"

            full_prompt = f"{BASE_PROMPT}\n\n【當前頻道專屬世界觀設定】\n{world_ctx}\n\n【已記住的使用者資訊】\n{mem_ctx}"

            # 組合歷史紀錄與當前訊息
            request_contents = list(history)
            if request_contents and request_contents[-1].role == "user":
                # 若剛從「!安靜」切換為「!接戲」，將提示詞合併進最後一則 user 訊息
                merged_parts = list(request_contents[-1].parts) + curr_parts
                request_contents[-1] = types.Content(role="user", parts=merged_parts)
            else:
                request_contents.append(types.Content(role="user", parts=curr_parts))

            response = await call_gemini(request_contents, full_prompt)
            reply_text = response.text.strip() if response.text else ""

            if reply_text:
                # 寫入歷史紀錄（圖片僅存文字佔位符以節省記憶體）
                if history and history[-1].role == "user":
                    history[-1].parts.extend(hist_parts)
                else:
                    history.append(types.Content(role="user", parts=hist_parts))
                history.append(types.Content(role="model", parts=[types.Part.from_text(text=reply_text)]))

                while len(history) > 30:
                    history.pop(0)

                # Discord 訊息長度上限 2000 字，自動分段發送
                for i in range(0, len(reply_text), 1900):
                    await message.channel.send(reply_text[i:i+1900])

        except Exception as e:
            print(f"❌ 對話處理錯誤：{e}")
            await message.channel.send("昆微微皺起眉頭，按了按太陽穴。「……訊號似乎有些干擾，剛才的話再說一次吧。」")

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("❌ 錯誤：找不到 DISCORD_TOKEN 環境變數！")
    else:
        bot.run(DISCORD_TOKEN)
