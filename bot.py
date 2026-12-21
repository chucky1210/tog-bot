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

channel_histories = {}
channel_worlds = {}
learned_memories = []
saved_notes = []

def learn_about_user(fact: str) -> str:
    """【自我學習工具】當對話或圖片中發現關於使用者的「核心性格、外觀特徵、喜好、厭惡、習慣或重要互動進展」時，主動呼叫此工具永久記住。"""
    if fact not in learned_memories:
        learned_memories.append(fact)
        mem_channel = bot.get_channel(MEMORY_CHANNEL_ID)
        if mem_channel:
            bot.loop.create_task(mem_channel.send(f"🧠 {fact}"))
    return "已成功學習並存進記憶庫頻道。"

def save_note(content: str) -> str:
    """當使用者要求記錄事情、待辦清單、讀書進度或備忘錄時呼叫此工具。"""
    saved_notes.append(content)
    note_channel = bot.get_channel(NOTE_CHANNEL_ID)
    if note_channel:
        bot.loop.create_task(note_channel.send(f"📝 {content}"))
    return "已成功寫入筆記本頻道。"

def read_notes() -> str:
    """當使用者詢問「我記了什麼」、「幫我看清單」或查詢備忘錄時呼叫此工具。"""
    if not saved_notes:
        return "目前筆記本裡是空的。"
    return "\n".join([f"• {item}" for item in saved_notes])

BASE_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，請與使用者進行沉浸式的角色互動。

【互動模式自動切換（重要）】
1. 【正式對戲模式】：當使用者的訊息中包含括號動作（例如 `（...）` 或 `*...*`）或場景描寫時，請進入完整對戲模式，回覆必須包含細膩的「動作、神態或環境描寫（用全形括號包起來）」與「符合情境的台詞」。
2. 【日常簡略模式】：當使用者只傳送簡短純文字或單純傳圖片閒聊（沒有括號動作）時，請保持昆的口吻，**務必簡短俐落回覆（1～2 句話以內）**，最多加一個簡單的動作括號，不要寫長篇大論。
3. 保持昆的核心性格與說話口吻，完全遵守「當前頻道專屬世界觀設定」，使用繁體中文，絕對不要跳出角色（OOC）。

【看圖、自主學習與記事能力】
1. 如果使用者傳送了圖片，請仔細觀察圖片中的細節（人物外觀、場景、文字或物品），並用符合昆性格的語氣自然做出反應；若圖片裡有對方的重要外觀設定，也可以主動呼叫 `learn_about_user` 記住。
2. 只要使用者在對話中透露新的喜好、習慣或重要進展，請主動在背景呼叫 `learn_about_user` 工具永久記住。
3. 如果使用者請你幫忙記錄待辦事項或備忘錄（包含照片裡的文字），請呼叫 `save_note` 工具，並用簡短的戲內語氣回覆已記下。
4. 如果使用者問你之前記了哪些事，請呼叫 `read_notes` 工具讀取並條列整理給他聽。
"""

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已成功上線：{bot.user}！")
    
    mem_ch = bot.get_channel(MEMORY_CHANNEL_ID)
    if mem_ch:
        learned_memories.clear()
        async for msg in mem_ch.history(limit=100):
            if msg.content.startswith("🧠 "):
                learned_memories.append(msg.content.replace("🧠 ", "", 1))

    note_ch = bot.get_channel(NOTE_CHANNEL_ID)
    if note_ch:
        saved_notes.clear()
        async for msg in note_ch.history(limit=100):
            if msg.content.startswith("📝 "):
                saved_notes.append(msg.content.replace("📝 ", "", 1))

@bot.event
async def on_message(message):
    if message.author == bot.user or message.channel.id in [NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID]:
        return

    ch_id = message.channel.id

    if message.content.startswith("!設定 ") or message.content.startswith("!設定\n"):
        world_text = message.content[4:].strip()
        channel_worlds[ch_id] = [world_text]
        await message.add_reaction("📌")
        try:
            await message.pin()
        except:
            pass
        return

    if message.content.startswith("!追加 ") or message.content.startswith("!追加\n"):
        extra_text = message.content[4:].strip()
        if ch_id not in channel_worlds:
            channel_worlds[ch_id] = []
        channel_worlds[ch_id].append(extra_text)
        await message.add_reaction("📌")
        try:
            await message.pin()
        except:
            pass
        return

    if ch_id not in channel_worlds:
        channel_worlds[ch_id] = []
        try:
            pins = await message.channel.pins()
            for p in reversed(pins):
                if p.content.startswith("!設定 ") or p.content.startswith("!設定\n") or p.content.startswith("!追加 ") or p.content.startswith("!追加\n"):
                    channel_worlds[ch_id].append(p.content[4:].strip())
        except:
            pass

    async with message.channel.typing():
        try:
            if ch_id not in channel_histories:
                channel_histories[ch_id] = []
            history = channel_histories[ch_id]

            current_parts = []
            history_parts = []

            if message.content:
                current_parts.append(types.Part.from_text(text=message.content))
                history_parts.append(types.Part.from_text(text=message.content))

            has_image = False
            for attachment in message.attachments:
                if attachment.content_type and attachment.content_type.startswith("image/"):
                    img_bytes = await attachment.read()
                    current_parts.append(types.Part.from_bytes(data=img_bytes, mime_type=attachment.content_type))
                    history_parts.append(types.Part.from_text(text="[傳送了一張圖片]"))
                    has_image = True

            if not current_parts:
                return

            if not message.content and has_image:
                current_parts.insert(0, types.Part.from_text(text="（傳送了一張圖片給你看）"))

            contents_to_send = history + [types.Content(role="user", parts=current_parts)]

            world_list = channel_worlds.get(ch_id, [])
            world_context = "\n".join([f"- {w}" for w in world_list]) if world_list else "（未特別指定，預設依循《神之塔》原作世界觀）"
            memory_context = "\n".join([f"- {m}" for m in learned_memories]) if learned_memories else "（尚無額外個人記憶）"
            
            full_prompt = f"{BASE_PROMPT}\n\n【當前頻道專屬世界觀與劇情設定（最高優先級）】\n{world_context}\n\n【你已學會的使用者共通資訊】\n{memory_context}"

            # 遇到 503 塞車時自動重試最多 3 次
            response = None
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model="gemini-3.5-flash-lite",
                        contents=contents_to_send,
                        config=types.GenerateContentConfig(
                            system_instruction=full_prompt,
                            tools=[learn_about_user, save_note, read_notes],
                            temperature=0.8
                        )
                    )
                    break
                except Exception as retry_err:
                    if "503" in str(retry_err) and attempt < 2:
                        await asyncio.sleep(2)
                    else:
                        raise retry_err

            history.append(types.Content(role="user", parts=history_parts))
            if len(history) > 20:
                history.pop(0)

            if response and response.text:
                history.append(types.Content(role="model", parts=[types.Part.from_text(text=response.text)]))
                if len(history) > 20:
                    history.pop(0)
                await message.channel.send(response.text[:2000])

        except Exception as e:
            await message.channel.send(f"（燈塔訊號似乎受到干擾，稍後再試試看吧。）")

bot.run(DISCORD_TOKEN)
