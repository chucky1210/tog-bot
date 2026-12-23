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
        self.wfile.write(b"Adventure Bot is alive!")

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

# --- 3. 月曆與世界狀態系統 ---
channel_histories = {}
channel_worlds = {}
learned_memories = []

MONTHS = ["初霜月", "星輝月", "蒼穹月", "微風月", "青葉月", "熾陽月", "流火月", "金秋月", "落楓月", "寒霧月", "深冬月", "永夜月"]
TIME_SLOTS = ["🌅 清晨", "☀️ 正午", "🌇 黃昏", "🌙 深夜"]
WEATHERS = ["晴朗無雲", "微風徐徐", "薄霧瀰漫", "細雨綿綿", "神水微光閃爍", "陰雲密布"]

BASE_LOCATIONS = {
    "旅館": "浮遊船高級旅館（安靜私密的休息據點，適合整理情報或恢復體力）",
    "商店": "中央商店街與黑市（充滿奇珍異寶、武器鋪與情報販子的熱鬧街區）",
    "測驗": "管理人測試樓層（充滿機關與規則博弈的危險考場）",
    "戰鬥": "高濃度神水荒野（隨時可能遭遇敵對選別人員或狂暴神海魚的實戰區）"
}

world_state = {
    "year": 1042,
    "month_idx": 2,      # 預設蒼穹月
    "day": 15,
    "time_idx": 1,       # 預設正午
    "weather": "微風徐徐",
    "location": "浮遊船高級旅館",
    "location_desc": BASE_LOCATIONS["旅館"],
    "trust": 35,
    "hp": 100,
    "points": 5000,
    "mood": "冷靜觀察中",
    "inner_thought": "今天的風向不錯，看看她接下來打算怎麼行動吧。"
}

def advance_calendar(steps: int = 1):
    """推進遊戲時間與月曆"""
    for _ in range(steps):
        world_state["time_idx"] += 1
        if world_state["time_idx"] >= len(TIME_SLOTS):
            world_state["time_idx"] = 0
            world_state["day"] += 1
            # 每天有機率變換天氣
            if random.random() < 0.65:
                world_state["weather"] = random.choice(WEATHERS)
            if world_state["day"] > 30:
                world_state["day"] = 1
                world_state["month_idx"] += 1
                if world_state["month_idx"] >= len(MONTHS):
                    world_state["month_idx"] = 0
                    world_state["year"] += 1

def get_calendar_str() -> str:
    m_name = MONTHS[world_state["month_idx"]]
    t_name = TIME_SLOTS[world_state["time_idx"]]
    return f"神之曆 {world_state['year']}年 {m_name}{world_state['day']}日 ｜ {t_name} ｜ {world_state['weather']}"

# --- 4. AI 結構化輸出模型 ---
class AdventureResponse(BaseModel):
    story_text: str = Field(description="高度隨機且生動的劇情描寫與昆的對話（嚴禁括號，第三人稱全知視角，稱呼對方為「妳」，約 160~280 字）")
    new_location_name: str = Field(description="若本次事件移動到了新地點，填寫新地點名稱；若留在原地則填寫空字串")
    new_location_desc: str = Field(description="若移動到了新地點，用一句話描述該地點的特色與氛圍；否則填寫空字串")
    time_passed: int = Field(description="這次行動消耗的時間段數量（一般對話為 0，移動地點、逛街或戰鬥為 1，在旅館睡覺休息為 2）")
    trust_change: int = Field(description="信任度變化（-3 到 +5 之間）")
    hp_change: int = Field(description="體力變化（受傷為負數，休息或進食為正數，無變化為 0）")
    points_change: int = Field(description="積分變化（消費為負數，獲得戰利品或獎金為正數，無變化為 0）")
    current_mood: str = Field(description="昆當下的表面情緒")
    inner_thought: str = Field(description="昆沒說出口的真實內心獨白（30~60 字，嚴禁括號）")
    new_memory: str = Field(description="若發生了值得永久記住的重要事件、特殊日期回憶或關鍵物品，寫成一句簡短紀錄；否則留空字串")

# --- 5. 資料持久化與 UI 卡片 ---
def save_world_state():
    if ch := bot.get_channel(MEMORY_CHANNEL_ID):
        s = world_state
        data_str = f"🌍 WORLD:{s['year']}|{s['month_idx']}|{s['day']}|{s['time_idx']}|{s['weather']}|{s['trust']}|{s['hp']}|{s['points']}|{s['location']}"
        bot.loop.create_task(ch.send(data_str))

def add_memory(fact: str):
    if fact and fact not in learned_memories:
        learned_memories.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 {fact}"))

def make_bar(val: int) -> str:
    val = max(0, min(100, val))
    filled = val // 10
    return f"{'█' * filled}{'░' * (10 - filled)} {val}%"

def build_hud_embed(t_diff=0, h_diff=0, p_diff=0) -> discord.Embed:
    t_str = f" ({t_diff:+d})" if t_diff != 0 else ""
    h_str = f" ({h_diff:+d})" if h_diff != 0 else ""
    p_str = f" ({p_diff:+d})" if p_diff != 0 else ""

    embed = discord.Embed(
        title=f"📍 {world_state['location']}",
        description=f"📅 **{get_calendar_str()}**\n*{world_state['location_desc']}*",
        color=0x3498DB
    )
    embed.add_field(name="💙 信任度", value=f"{make_bar(world_state['trust'])}{t_str}", inline=True)
    embed.add_field(name="❤️ 狀態體力", value=f"{make_bar(world_state['hp'])}{h_str}", inline=True)
    embed.add_field(name="💰 持有積分", value=f"{world_state['points']:,} P{p_str}", inline=True)
    embed.set_footer(text=f"🎭 昆的狀態：{world_state['mood']} ｜ 輸入「!前往 地點」可自由移動")
    return embed

# --- 6. 核心角色與高隨機性 Prompt ---
ADVENTURE_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，正在與使用者進行充滿隨機性與高自由度的冒險養成互動。

【絕對格式與文風禁令】
1. 嚴禁在 story_text 與 inner_thought 中使用任何括號（如 ()、（）、【】、*...*）！所有動作、環境氛圍與心理活動都必須自然融入小說段落中。
2. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
3. 對話台詞請使用引號「」包覆。

【高隨機性與月曆世界規則】
1. 每次回覆都必須結合當前的【遊戲月曆、時段與天氣】（例如深夜時光線昏暗適合談心或潛行，下雨時兩人共撐一把傘或躲雨，不同月份有不同的季節感）。
2. 每次互動都要具備「高度隨機感」：不要只做被動問答，請主動加入環境中的突發小細節、路人的異常舉動、意外發現的線索，或是昆突然起意的小考驗與吐槽，讓劇情永遠充滿驚喜。
3. 當觸發【探索新地點】指令時，請發揮創意，在《神之塔》的浮遊船或樓層中創造一個全新的獨特場景（填寫在 new_location_name 與 new_location_desc 中），並描寫兩人踏入該地的奇遇。
4. 絕不跳出角色（OOC），使用繁體中文。
"""

# --- 7. 互動按鈕介面 ---
class AdventureView(discord.ui.View):
    def __init__(self, inner_thought: str, mood: str):
        super().__init__(timeout=None)
        self.inner_thought = inner_thought
        self.mood = mood

    @discord.ui.button(label="🔮 窺探心聲", style=discord.ButtonStyle.secondary, row=0)
    async def peek_mind(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(
            title="💭 昆的真實想法（僅妳可見）",
            description=f"「{self.inner_thought}」",
            color=0x5DADE2
        )
        embed.set_footer(text=f"當前狀態：{self.mood} ｜ {get_calendar_str()}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="🎲 探索隨機新地點", style=discord.ButtonStyle.success, row=0)
    async def discover_new(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        prompt = "（系統隨機事件：使用者與昆決定離開目前的地方，隨意探索周圍未知的區域。請創造一個全新的、有特色的地點名稱與簡介，並描寫兩人發現並走進這個新地方的隨機奇遇！）"
        await run_adventure_turn(interaction.channel, interaction.channel_id, prompt)

    @discord.ui.button(label="🏨 回旅館休息", style=discord.ButtonStyle.primary, row=1)
    async def go_inn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await quick_move(interaction, "浮遊船高級旅館", BASE_LOCATIONS["旅館"])

    @discord.ui.button(label="🛒 逛商店街", style=discord.ButtonStyle.primary, row=1)
    async def go_shop(self, interaction: discord.Interaction, button: discord.ui.Button):
        await quick_move(interaction, "中央商店街與黑市", BASE_LOCATIONS["商店"])

    @discord.ui.button(label="⚔️ 遭遇隨機事件/戰鬥", style=discord.ButtonStyle.danger, row=1)
    async def random_encounter(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        events = [
            "突然有神水波動異常，附近出現了不懷好意的選別人員或狂暴神海魚！",
            "昆的燈塔突然接收到一則加密的懸賞委託或緊急警報！",
            "兩人在路上意外撿到一個沒有署名的神秘金屬盒，似乎設有古代機關。",
            "一位行蹤鬼祟的情報販子主動攔住了你們，提出一場高風險的賭局。"
        ]
        chosen = random.choice(events)
        prompt = f"（系統隨機突發事件：{chosen} 請生動描寫事件爆發的瞬間，以及昆如何冷靜應對並與妳配合！）"
        await run_adventure_turn(interaction.channel, interaction.channel_id, prompt)

async def quick_move(interaction: discord.Interaction, loc_name: str, loc_desc: str):
    await interaction.response.defer()
    world_state["location"] = loc_name
    world_state["location_desc"] = loc_desc
    prompt = f"（系統事件：兩人移動到了「{loc_name}」。請結合當前的時間與天氣，描寫抵達後的隨機景象與昆的互動。）"
    await run_adventure_turn(interaction.channel, interaction.channel_id, prompt)

# --- 8. 核心劇情生成引擎 ---
async def run_adventure_turn(channel, ch_id: int, user_input: str, image_parts=None):
    async with channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts = [types.Part.from_text(text=user_input)]
            if image_parts:
                curr_parts.extend(image_parts)

            # 注入隨機靈感種子，確保每次對話與反應都不重複
            random_seeds = [
                "昆此刻心情不錯，可能會帶點狡黠的玩笑或試探。",
                "周圍環境有些微小的異常細節被昆敏銳地察覺到了。",
                "昆想起了過去在塔內攀登時的某個經歷，隨口提起。",
                "天氣或光影的變化讓昆的眼神顯得格外深邃。",
                "昆對妳剛才的舉動產生了強烈的好奇心。"
            ]
            spark = random.choice(random_seeds)

            world_list = channel_worlds.get(ch_id, [])
            world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories[-20:]]) if learned_memories else "（尚無額外個人記憶）"

            full_prompt = f"""{ADVENTURE_PROMPT}

【當前月曆與世界狀態】
- 時間與天氣：{get_calendar_str()}
- 當前地點：{world_state['location']}（{world_state['location_desc']}）
- 信任度：{world_state['trust']}% ｜ 體力：{world_state['hp']}/100 ｜ 積分：{world_state['points']} P
- 本回合隨機演出靈感：{spark}

【世界觀設定】
{world_ctx}

【你記住的關於她的事】
{mem_ctx}
"""
            api_contents = history + [types.Content(role="user", parts=curr_parts)]

            res = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=api_contents,
                config=types.GenerateContentConfig(
                    system_instruction=full_prompt,
                    response_mime_type="application/json",
                    response_schema=AdventureResponse,

