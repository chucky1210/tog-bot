import discord
from google import genai
from google.genai import types
import os
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

# 雲端保活伺服器（讓免費雲端平台知道程式正常運作）
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is alive!")

def run_web():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), KeepAliveHandler).serve_forever()

Thread(target=run_web, daemon=True).start()

# 從雲端環境變數讀取金鑰
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

chat_history = []
notes_list = []

def save_note(content: str) -> str:
    """當使用者要求記錄事情、待辦清單、讀書進度或備忘錄時呼叫此工具。"""
    notes_list.append(content)
    return "已成功寫入筆記本。"

def read_notes() -> str:
    """當使用者詢問「我記了什麼」、「幫我看清單」或查詢備忘錄時呼叫此工具。"""
    if not notes_list:
        return "目前筆記本裡是空的。"
    return "\n".join([f"• {item}" for item in notes_list])

CHARACTER_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿格尼斯」。
請與使用者進行沉浸式的「文字對戲（RP）」。

【對戲規則】
1. 每次回覆請包含「動作、神態或環境描寫」與「台詞」，動作描寫請用全形括號（）包起來，例如：（微微挑眉，將手上的資料夾闔上）怎麼，這點小事也要問我？
2. 保持角色的性格、說話口吻與《神之塔》的世界觀設定，使用繁體中文。
3. 絕對不要跳出角色（OOC），把使用者當作你認識的夥伴或對戲對象。

【記事能力】
1. 如果使用者在對戲中順便請你幫忙記錄事情，請在背景呼叫 `save_note` 工具，並用符合角色性格的語氣在戲內回覆他已經記下了。
2. 如果使用者問你之前記了哪些事，請呼叫 `read_notes` 工具讀取內容，再用角色的口吻念出來或整理給他聽。
"""

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已成功上線：{bot.user}")

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    async with message.channel.typing():
        try:
            chat_history.append(types.Content(role="user", parts=[types.Part.from_text(text=message.content)]))
            if len(chat_history) > 20:
                chat_history.pop(0)

            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=chat_history,
                config=types.GenerateContentConfig(
                    system_instruction=CHARACTER_PROMPT,
                    tools=[save_note, read_notes],
                    temperature=0.8
                )
            )

            if response.text:
                chat_history.append(types.Content(role="model", parts=[types.Part.from_text(text=response.text)]))
                await message.channel.send(response.text[:2000])

        except Exception as e:
            await message.channel.send(f"（燈塔訊號受到干擾……系統錯誤：{e}）")

bot.run(DISCORD_TOKEN)
