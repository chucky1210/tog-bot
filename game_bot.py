import discord
from discord.ext import tasks
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import os
import json
import asyncio
from datetime import datetime, timedelta, timezone
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

# --- 1. 雲端保活伺服器 ---
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Game Bot is alive!")

def run_web():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), KeepAliveHandler).serve_forever()

Thread(target=run_web, daemon=True).start()

# --- 2. 環境變數與初始化 ---
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NOTE_CHANNEL_ID = int(os.environ.get("NOTE_CHANNEL_ID", "0"))
MEMORY_CHANNEL_ID = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))
# 主動傳訊的目標頻道 ID（若未設定，會自動抓取最後一次聊天的頻道）
ACTIVE_CHANNEL_ID = int(os.environ.get("ACTIVE_CHANNEL_ID", "0"))

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

# --- 3. 遊戲狀態與資料結構 ---
channel_histories = {}
channel_worlds = {}
learned_memories = []
saved_notes = []

# 遊戲數值紀錄（預設信任度 30%，隨對話累積）
game_state = {
    "trust": 30,
    "mood": "冷靜觀察中",
    "last_inner_thought": "她今天似乎有點不太一樣……先看看她打算做什麼吧。",
    "last_active_time": datetime.now(timezone.utc),
    "last_channel_id": ACTIVE_CHANNEL_ID,
    "proactive_sent": False
}

# 定義 AI 結構化輸出格式（確保每次都能精準拿到劇情、數值變化與內心OS）
class RoleplayResponse(BaseModel):
    story_text: str = Field(description="昆的回應與動作描寫（嚴禁使用括號，第三人稱全知視角，稱呼對方為「妳」）")
    trust_change: int = Field(description="這次互動造成的信任度變化，範圍 -3 到 +5 之間，一般日常為 0 或 +1")
    current_mood: str = Field(description="昆當下的表面情緒狀態，例如：表面平靜、微微挑眉、略顯無奈、若有所思")
    inner_thought: str = Field(description="昆沒有說出口的真實內心獨白（給玩家點擊窺探心聲按鈕時看的，約 30~60 字）")

# --- 4. 記憶與數值持久化工具（存在 MEMORY_CHANNEL_ID 中） ---
def save_trust_to_channel():
    if ch := bot.get_channel(MEMORY_CHANNEL_ID):
        bot.loop.create_task(ch.send(f"📊 TRUST:{game_state['trust']}"))

def add_memory(fact: str):
    if fact not in learned_memories:
        learned_memories.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 {fact}"))

def get_trust_bar(trust: int) -> str:
    trust = max(0, min(100, trust))
    filled = trust // 10
    empty = 10 - filled
    return f"{'█' * filled}{'░' * empty} {trust}%"

# --- 5. Discord 互動 UI 元件（窺探心聲按鈕） ---
class InnerThoughtView(discord.ui.View):
    def __init__(self, inner_thought: str, mood: str):
        super().__init__(timeout=None)
        self.inner_thought = inner_thought
        self.mood = mood

    @discord.ui.button(label="🔮 窺探此刻心聲", style=discord.ButtonStyle.secondary)
    async def peek_mind(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="💭 昆的真實想法（僅妳可見）",
            description=f"「{self.inner_thought}」",
            color=0x5DADE2
        )
        embed.set_footer(text=f"當前狀態：{self.mood}")
        # ephemeral=True 確保只有點擊按鈕的玩家本人看得到
        await interaction.response.send_message(embed=embed, ephemeral=True)

# --- 6. 核心角色設定 ---
GAME_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，正在與使用者進行沉浸式的戀愛養成對戲互動。

【絕對格式與文風禁令】
1. 嚴禁在 story_text 與 inner_thought 中使用任何括號（如 ()、（）、【】、*...*）！所有動作與神態都必須自然融入小說段落中。
2. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
3. 對話台詞請使用引號「」包覆。

【性格與互動風格】
- 昆聰明、狡黠、敏銳且懂得算計，但他並不是冷冰冰的霸道總裁，在熟悉的人面前會帶有一點少年般的機靈、毒舌吐槽與不動聲色的體貼。
- 隨著「當前信任度」提高，昆對妳的防備會逐漸卸下，語氣會從最初的禮貌疏離，慢慢轉變為自然依賴甚至帶著寵溺的無奈。
- 【正式對戲】：若訊息有場景或動作，寫出約 150～250 字的細膩小說段落。
- 【日常閒聊】：若訊息簡短，保持昆的語氣回覆 1～2 句話即可。
- 絕不跳出角色（OOC），使用繁體中文。
"""

# --- 7. 啟動事件與背景定時主動傳訊 ---
@bot.event
async def on_ready():
    print(f"🎮 遊戲互動版機器人已上線：{bot.user}")
    if mem_ch := bot.get_channel(MEMORY_CHANNEL_ID):
        async for m in mem_ch.history(limit=150):
            if m.content.startswith("🧠 "):
                learned_memories.append(m.content[2:])
            elif m.content.startswith("📊 TRUST:") and game_state["trust"] == 30:
                try:
                    game_state["trust"] = int(m.content.split(":")[1])
                except ValueError:
                    pass
    if note_ch := bot.get_channel(NOTE_CHANNEL_ID):
        saved_notes[:] = [m.content[2:] async for m in note_ch.history(limit=100) if m.content.startswith("📝 ")]

    if not proactive_chat_loop.is_running():
        proactive_chat_loop.start()

@tasks.loop(minutes=30)
async def proactive_chat_loop():
    """每 30 分鐘檢查一次，若超過 6 小時未互動，昆會主動傳訊息找你"""
    if game_state["proactive_sent"] or not game_state["last_channel_id"]:
        return

    now = datetime.now(timezone.utc)
    # 轉換為台灣時間 (UTC+8) 避免半夜吵人
    tw_hour = (now.hour + 8) % 24
    if tw_hour < 8 or tw_hour >= 23:
        return

    if now - game_state["last_active_time"] > timedelta(hours=6):
        ch = bot.get_channel(game_state["last_channel_id"])
        if ch:
            try:
                prompt = f"{GAME_PROMPT}\n\n【當前狀態】信任度：{game_state['trust']}%。距離上次對話已經過了好幾個小時，請以昆的身分主動傳一則簡短的日常問候或找個藉口搭話（1~2句話，嚴禁括號）。"
                res = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents="（主動發起對話）",
                    config=types.GenerateContentConfig(
                        system_instruction=prompt,
                        response_mime_type="application/json",
                        response_schema=RoleplayResponse,
                        temperature=0.85
                    )
                )
                data = json.loads(res.text)
                game_state["last_inner_thought"] = data["inner_thought"]
                game_state["current_mood"] = data["current_mood"]
                game_state["proactive_sent"] = True

                embed = discord.Embed(color=0x3498DB)
                embed.add_field(name="💙 信任度", value=get_trust_bar(game_state["trust"]), inline=True)
                embed.add_field(name="🎭 狀態", value=data["current_mood"], inline=True)

                view = InnerThoughtView(data["inner_thought"], data["current_mood"])
                await ch.send(content=data["story_text"], embed=embed, view=view)
            except Exception as e:
                print(f"主動傳訊失敗: {e}")

# --- 8. 訊息處理與遊戲指令 ---
@bot.event
async def on_message(message):
    if message.author == bot.user or message.channel.id in [NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID]:
        return

    ch_id = message.channel.id
    msg_text = message.content.strip()

    # 更新活躍狀態
    game_state["last_active_time"] = datetime.now(timezone.utc)
    game_state["last_channel_id"] = ch_id
    game_state["proactive_sent"] = False

    # 讀取世界觀討論串
    if isinstance(message.channel, discord.Thread) and "設定" in message.channel.name:
        if msg_text:
            channel_worlds.setdefault(message.channel.parent_id, []).append(msg_text)
            await message.add_reaction("📌")
        return

    # 遊戲專屬指令：查看狀態
    if msg_text in ["!狀態", "！狀態"]:
        embed = discord.Embed(title="📋 角色關係檔案：昆·阿圭羅·阿尼亞斯", color=0x2E86C1)
        embed.add_field(name="💙 當前信任度", value=get_trust_bar(game_state["trust"]), inline=False)
        embed.add_field(name="🎭 表面情緒", value=game_state["mood"], inline=True)
        embed.add_field(name="🧠 已記住的回憶數", value=f"{len(learned_memories)} 條", inline=True)
        await message.channel.send(embed=embed)
        return

    # 遊戲專屬指令：清空當前對話記憶（保留好感度）
    if msg_text in ["!清空", "！清空"]:
        channel_histories[ch_id] = []
        await message.channel.send("昆合上手中的資料，水藍色的眼眸平靜地看向妳。「好了，剛才的話題就先到這，我們重新開始吧。」")
        return

    # 遊戲專屬指令：送禮系統
    is_gift = False
    gift_name = ""
    if msg_text.startswith(("!送禮 ", "！送禮 ")):
        is_gift = True
        gift_name = msg_text[4:].strip()
        if not gift_name:
            await message.channel.send("請輸入要送的禮物名稱，例如：`!送禮 冰美式咖啡`")
            return
        msg_text = f"（系統事件：使用者送給了昆一份禮物，物品是「{gift_name}」。請根據昆的喜好與性格做出反應，並給予適當的信任度變化。）"

    # 自動載入世界觀設定
    if ch_id not in channel_worlds:
        channel_worlds[ch_id] = []
        if hasattr(message.channel, "threads"):
            for th in message.channel.threads:
                if "設定" in th.name:
                    msgs = [m.content.strip() async for m in th.history(limit=50) if m.author != bot.user and m.content.strip()]
                    channel_worlds[ch_id].extend(reversed(msgs))

    # 正常遊戲對話與看圖
    async with message.channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts = []

            if msg_text:
                curr_parts.append(types.Part.from_text(text=msg_text))

            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    curr_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    if not msg_text:
                        curr_parts.insert(0, types.Part.from_text(text="（傳送了一張圖片給你看）"))

            if not curr_parts:
                return

            world_list = channel_worlds.get(ch_id, [])
            if not world_list and isinstance(message.channel, discord.Thread):
                world_list = channel_worlds.get(message.channel.parent_id, [])

            world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories[-20:]]) if learned_memories else "（尚無額外個人記憶）"

            full_prompt = f"""{GAME_PROMPT}

【當前互動數值】
- 信任度：{game_state['trust']}%（0%為完全陌生防備，50%為可靠夥伴，80%以上為深厚依賴與曖昧）

【世界觀設定】
{world_ctx}

【你記住的關於她的事】
{mem_ctx}
"""
            # 組合歷史紀錄與當前訊息
            api_contents = history + [types.Content(role="user", parts=curr_parts)]

            res = client.models.generate_content(
                model="gemini-2.5-flash",

