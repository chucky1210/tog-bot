import discord
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import os
import json
import random
import asyncio
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

# --- 1. 雲端保活伺服器 ---
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Multiverse Auto-Categorized Bot is alive!")

def run_web():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), KeepAliveHandler).serve_forever()

Thread(target=run_web, daemon=True).start()

# --- 2. 環境變數與初始化 ---
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NOTE_CHANNEL_ID = int(os.environ.get("NOTE_CHANNEL_ID", "0"))
MEMORY_CHANNEL_ID = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

# --- 3. 分頻道獨立存檔與狀態系統 ---
channel_histories = {}
channel_worlds = {}
channel_states = {}
channel_memories = {}

MONTHS = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"]
TIME_SLOTS = ["🌅 清晨", "☀️ 正午", "🌇 黃昏", "🌙 深夜"]
WEATHERS = ["晴朗無雲", "微風徐徐", "薄霧瀰漫", "細雨綿綿", "星空璀璨", "陰雲密布"]

def get_channel_state(ch_id: int, channel_name: str = "") -> dict:
    """自動取得或初始化該頻道的專屬世界存檔"""
    if ch_id not in channel_states:
        default_theme = f"《{channel_name}》專屬世界觀" if channel_name else "《神之塔》原作世界觀"
        channel_states[ch_id] = {
            "world_theme": default_theme,
            "currency": "積分",
            "month_idx": 2,
            "day": 15,
            "time_idx": 1,
            "weather": "微風徐徐",
            "location": "初始據點",
            "location_desc": "安靜舒適的起點，隨時準備展開新的探索。",
            "trust": 35,
            "hp": 100,
            "points": 5000,
            "mood": "冷靜觀察中",
            "inner_thought": "新的環境嗎？先觀察一下周圍的狀況再說吧。"
        }
    return channel_states[ch_id]

def advance_calendar(state: dict, steps: int = 1):
    for _ in range(steps):
        state["time_idx"] += 1
        if state["time_idx"] >= len(TIME_SLOTS):
            state["time_idx"] = 0
            state["day"] += 1
            if random.random() < 0.65:
                state["weather"] = random.choice(WEATHERS)
            if state["day"] > 30:
                state["day"] = 1
                state["month_idx"] = (state["month_idx"] + 1) % 12

def get_calendar_str(state: dict) -> str:
    m_name = MONTHS[state["month_idx"]]
    t_name = TIME_SLOTS[state["time_idx"]]
    return f"{m_name}{state['day']}日 ｜ {t_name} ｜ {state['weather']}"

# --- 4. AI 結構化輸出模型 ---
class MultiverseResponse(BaseModel):
    story_text: str = Field(description="高度隨機且符合當前頻道世界觀的劇情描寫與昆的對話（嚴禁括號，第三人稱全知視角，稱呼對方為「妳」，約 160~280 字）")
    updated_world_theme: str = Field(description="若本次觸發了世界觀切換或初次適應頻道主題，填寫該世界觀簡稱（例如：現代都市校園、西幻魔法帝國）；否則留空字串")
    updated_currency: str = Field(description="若切換了新世界觀，填寫該世界的貨幣名稱（例如：金幣、信用點、日圓）；否則留空字串")
    new_location_name: str = Field(description="若移動到了新地點或切換了世界觀，自動生成一個完全貼合該世界觀的具體地點名稱；若留在原地則留空字串")
    new_location_desc: str = Field(description="若生成了新地點，用一句話生動描述該地點的環境與氛圍；否則留空字串")
    time_passed: int = Field(description="消耗的時間段數量（一般對話為 0，移動、逛街或戰鬥為 1，休息睡覺為 2）")
    trust_change: int = Field(description="信任度變化（-3 到 +5 之間）")
    hp_change: int = Field(description="體力/狀態變化（受傷為負數，休息或進食為正數，無變化為 0）")
    points_change: int = Field(description="金錢/積分變化（消費為負數，賺取或獲得獎勵為正數，無變化為 0）")
    current_mood: str = Field(description="昆當下的表面情緒")
    inner_thought: str = Field(description="昆沒說出口的真實內心獨白（30~60 字，嚴禁括號）")
    new_memory: str = Field(description="若發生了值得永久記住的重要事件或關鍵物品，寫成一句簡短紀錄；否則留空字串")

# --- 5. 分頻道持久化存檔與 UI 卡片 ---
def save_channel_state(ch_id: int, state: dict):
    if ch := bot.get_channel(MEMORY_CHANNEL_ID):
        data_str = (
            f"🌌 CH[{ch_id}]:{state['world_theme']}|{state['currency']}|"
            f"{state['month_idx']}|{state['day']}|{state['time_idx']}|"
            f"{state['weather']}|{state['trust']}|{state['hp']}|"
            f"{state['points']}|{state['location']}|{state['location_desc']}"
        )
        bot.loop.create_task(ch.send(data_str))

def add_channel_memory(ch_id: int, fact: str):
    if not fact:
        return
    mem_list = channel_memories.setdefault(ch_id, [])
    if fact not in mem_list:
        mem_list.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 CH[{ch_id}]:{fact}"))

def make_bar(val: int) -> str:
    val = max(0, min(100, val))
    filled = val // 10
    return f"{'█' * filled}{'░' * (10 - filled)} {val}%"

def build_hud_embed(state: dict, t_diff=0, h_diff=0, p_diff=0) -> discord.Embed:
    t_str = f" ({t_diff:+d})" if t_diff != 0 else ""
    h_str = f" ({h_diff:+d})" if h_diff != 0 else ""
    p_str = f" ({p_diff:+d})" if p_diff != 0 else ""

    embed = discord.Embed(
        title=f"📍 {state['location']}",
        description=f"🌌 **獨立世界觀**：{state['world_theme']}\n📅 **時間軸**：{get_calendar_str(state)}\n*{state['location_desc']}*",
        color=0x3498DB
    )
    embed.add_field(name="💙 信任度", value=f"{make_bar(state['trust'])}{t_str}", inline=True)
    embed.add_field(name="❤️ 狀態體力", value=f"{make_bar(state['hp'])}{h_str}", inline=True)
    embed.add_field(name=f"💰 持有{state['currency']}", value=f"{state['points']:,}{p_str}", inline=True)
    embed.set_footer(text=f"🎭 昆的狀態：{state['mood']} ｜ 本頻道獨立自動存檔中")
    return embed

# --- 6. 核心角色與跨世界觀 Prompt ---
MULTIVERSE_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，正在與使用者進行跨世界觀、高自由度的沉浸式冒險養成互動。

【絕對格式與文風禁令】
1. 嚴禁在 story_text 與 inner_thought 中使用任何括號（如 ()、（）、【】、*...*）！所有動作、環境細節與心理活動都必須自然融入小說段落中。
2. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
3. 對話台詞請使用引號「」包覆。

【跨世界觀自動適應規則】
1. 無論當前處於哪種【世界觀設定】（神之塔、現代都市、西幻魔法、校園日常、賽博龐克、古風武俠等），昆的核心性格與靈魂保持不變：水藍色短髮與眼眸、聰明狡黠、善於算計、微微毒舌卻暗中細心保護妳。
2. 昆的衣著、隨身物品（例如在神之塔是燈塔，在現代可能是平板或手機，在魔法世界是魔導書）以及周圍建築、商店、敵人，都必須100%自動貼合當前的【世界觀設定】。
3. 若發現當前地點還是「初始據點」，請主動在 new_location_name 與 new_location_desc 中為當前世界觀自動生成一個極具畫面感的具體初始場景。
4. 每次回覆都要結合【時間軸與天氣】，並加入隨機的環境小事件或對話驚喜，讓互動永遠充滿新鮮感。
5. 絕不跳出角色（OOC），使用繁體中文。
"""

# --- 7. 互動按鈕介面 ---
class MultiverseView(discord.ui.View):
    def __init__(self, ch_id: int):
        super().__init__(timeout=None)
        self.ch_id = ch_id

    @discord.ui.button(label="🔮 窺探心聲", style=discord.ButtonStyle.secondary, row=0)
    async def peek_mind(self, interaction: discord.Interaction, button: discord.ui.Button):
        state = get_channel_state(interaction.channel_id, getattr(interaction.channel, "name", ""))
        embed = discord.Embed(
            title="💭 昆的真實想法（僅妳可見）",
            description=f"「{state['inner_thought']}」",
            color=0x5DADE2
        )
        embed.set_footer(text=f"當前狀態：{state['mood']} ｜ {state['world_theme']}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="🎲 探索當前世界新地點", style=discord.ButtonStyle.success, row=0)
    async def discover_loc(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        ch_id = interaction.channel_id
        ch_name = getattr(interaction.channel, "name", "")
        state = get_channel_state(ch_id, ch_name)
        prompt = f"（系統指令：請在目前的「{state['world_theme']}」世界觀下，自動創造一個全新的、有特色的地點名稱與環境簡介，並描寫昆與妳抵達該地點後的隨機事件！）"
        await run_multiverse_turn(interaction.channel, ch_id, ch_name, prompt)

    @discord.ui.button(label="🌀 隨機穿越平行世界", style=discord.ButtonStyle.primary, row=1)
    async def random_world(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        ch_id = interaction.channel_id
        ch_name = getattr(interaction.channel, "name", "")
        state = get_channel_state(ch_id, ch_name)
        themes = [
            "現代都市・表面平靜卻暗藏異能組織的繁華夜都",
            "西幻魔法學院・充滿魔導具與煉金術的古老學園",
            "賽博龐克・霓虹閃爍與企業財閥統治的未來不夜城",
            "現代日常・大學校園與周邊充滿煙火氣的商店街",
            "蒸汽龐克・齒輪飛空艇與偵探推理盛行的霧都",
            "末日廢土・資源稀缺但兩人相依為命的避難所邊境"
        ]
        candidates = [t for t in themes if t != state["world_theme"]]
        chosen = random.choice(candidates)
        prompt = f"（系統指令：本頻道世界觀已切換為「{chosen}」！請自動更新 updated_world_theme、updated_currency，並自動生成該世界的第一個初始地點 new_location_name 與 new_location_desc，描寫昆在這個世界觀下的身分裝扮與兩人的開場互動！）"
        await run_multiverse_turn(interaction.channel, ch_id, ch_name, prompt)

    @discord.ui.button(label="⚡ 觸發隨機突發事件", style=discord.ButtonStyle.danger, row=1)
    async def random_event(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        ch_id = interaction.channel_id
        ch_name = getattr(interaction.channel, "name", "")
        state = get_channel_state(ch_id, ch_name)
        prompt = f"（系統指令：請根據本頻道的「{state['world_theme']}」與地點「{state['location']}」，隨機製造一個突發事件、意外遭遇、商店奇遇或戰鬥危機，描寫昆如何冷靜應對並與妳互動！）"
        await run_multiverse_turn(interaction.channel, ch_id, ch_name, prompt)

# --- 8. 核心劇情生成引擎 ---
async def run_multiverse_turn(channel, ch_id: int, ch_name: str, user_input: str, image_parts=None):
    async with channel.typing():
        try:
            state = get_channel_state(ch_id, ch_name)
            history = channel_histories.setdefault(ch_id, [])
            curr_parts = [types.Part.from_text(text=user_input)]
            if image_parts:
                curr_parts.extend(image_parts)

            random_sparks = [
                "昆此刻心情不錯，帶著一點狡黠的笑意試探妳的反應。",
                "周圍環境出現了一個微小的異常細節，被昆敏銳地捕捉到了。",
                "天氣或周圍光影的變化，讓氣氛多了一絲微妙的默契。",
                "昆隨口吐槽了眼前的狀況，卻在細節上不動聲色地照顧著妳。"
            ]
            spark = random.choice(random_sparks)

            thread_list = channel_worlds.get(ch_id, [])
            thread_ctx = "\n".join([f"- {w}" for w in thread_list]) if thread_list else "（無額外補充規則，完全由系統自動生成場景）"
