import discord
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import os
import json
import asyncio
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

# --- 1. 雲端保活伺服器 ---
class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RPG Bot is alive!")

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

# --- 3. RPG 遊戲狀態與地點設定 ---
channel_histories = {}
channel_worlds = {}
learned_memories = []

LOCATIONS = {
    "旅館": {
        "emoji": "🏨",
        "name": "浮遊船高級旅館",
        "desc": "安靜私密的休息據點，適合整理情報、療傷恢復體力，或是在夜晚進行深入交談。"
    },
    "商店": {
        "emoji": "🛒",
        "name": "中央商店街與地下黑市",
        "desc": "琳瑯滿目的道具店、武器鋪與情報屋，可以花費積分購買補給品、稀有道具或禮物。"
    },
    "測驗": {
        "emoji": "📜",
        "name": "管理人測試樓層",
        "desc": "充滿機關、規則博弈與心理戰的考場，需要與昆合作解開謎題或通過考官的試煉。"
    },
    "戰鬥": {
        "emoji": "⚔️",
        "name": "高濃度神水荒野戰區",
        "desc": "危險的實戰區域，隨時可能遭遇敵對選別人員或狂暴的神海魚，考驗兩人的戰鬥默契。"
    },
    "咖啡廳": {
        "emoji": "☕",
        "name": "空中花園露天咖啡廳",
        "desc": "能俯瞰整座浮遊船景色的悠閒去處，適合喝杯下午茶、放鬆心情與日常鬥嘴。"
    }
}

rpg_state = {
    "location": "旅館",
    "custom_location_desc": LOCATIONS["旅館"]["desc"],
    "trust": 35,
    "hp": 100,
    "points": 5000,
    "mood": "冷靜盤算中",
    "inner_thought": "先確認周圍的安全狀況，再決定下一步的行動吧。"
}

# --- 4. AI 結構化輸出模型 ---
class RPGResponse(BaseModel):
    story_text: str = Field(description="劇情描寫與昆的對話（嚴禁括號，第三人稱全知視角，稱呼對方為「妳」，約 150~280 字）")
    trust_change: int = Field(description="信任度變化（-3 到 +5 之間）")
    hp_change: int = Field(description="體力/生命值變化（戰鬥受傷為負數如 -15，旅館休息或喝飲料為正數如 +20，無變化為 0）")
    points_change: int = Field(description="積分變化（商店消費為負數如 -500，完成測驗或擊敗敵人獲得獎勵為正數如 +1000，無變化為 0）")
    current_mood: str = Field(description="昆當下的表面情緒（如：從容微笑、眼神銳利、無奈嘆氣）")
    inner_thought: str = Field(description="昆沒說出口的真實心聲（30~60 字，嚴禁括號）")
    new_memory: str = Field(description="若發生了值得永久記住的重要事件、獲得的關鍵物品或關係進展，寫成一句簡短紀錄；否則留空字串")

# --- 5. 資料同步與輔助函數 ---
def save_rpg_state():
    if ch := bot.get_channel(MEMORY_CHANNEL_ID):
        state_str = f"🎮 RPG:{rpg_state['trust']}|{rpg_state['hp']}|{rpg_state['points']}|{rpg_state['location']}"
        bot.loop.create_task(ch.send(state_str))

def add_memory(fact: str):
    if fact and fact not in learned_memories:
        learned_memories.append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 {fact}"))

def make_bar(val: int, max_val: int = 100) -> str:
    val = max(0, min(max_val, val))
    filled = int((val / max_val) * 10)
    return f"{'█' * filled}{'░' * (10 - filled)} {val}%"

def build_status_embed(trust_diff=0, hp_diff=0, pts_diff=0) -> discord.Embed:
    loc_key = rpg_state["location"]
    emoji = LOCATIONS[loc_key]["emoji"] if loc_key in LOCATIONS else "📍"
    loc_title = LOCATIONS[loc_key]["name"] if loc_key in LOCATIONS else loc_key

    t_str = f" ({trust_diff:+d})" if trust_diff != 0 else ""
    h_str = f" ({hp_diff:+d})" if hp_diff != 0 else ""
    p_str = f" ({pts_diff:+d})" if pts_diff != 0 else ""

    embed = discord.Embed(title=f"{emoji} 當前地點：{loc_title}", color=0x2E86C1)
    embed.add_field(name="💙 信任度", value=f"{make_bar(rpg_state['trust'])}{t_str}", inline=True)
    embed.add_field(name="❤️ 狀態體力", value=f"{make_bar(rpg_state['hp'])}{h_str}", inline=True)
    embed.add_field(name="💰 持有積分", value=f"{rpg_state['points']:,} P{p_str}", inline=True)
    embed.set_footer(text=f"🎭 昆的狀態：{rpg_state['mood']} ｜ 輸入「!前往 地點名」可去任何地方")
    return embed

# --- 6. 核心角色與世界觀 Prompt ---
RPG_PROMPT = """
你現在是《神之塔》中的「昆·阿圭羅·阿尼亞斯」，正在與使用者進行高自由度的文字冒險（TRPG / 戀愛養成）互動。

【絕對格式與文風禁令】
1. 嚴禁在 story_text 與 inner_thought 中使用任何括號（如 ()、（）、【】、*...*）！所有動作、神態與戰鬥細節都必須融入流暢的小說段落中。
2. 敘事視角一律採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律使用女字旁的「妳」，嚴禁使用「你」。
3. 對話台詞請使用引號「」包覆。

【RPG 互動與地點規則】
1. 根據「當前所在地點」與「使用者的行動」，生動描寫環境互動與劇情發展：
   - 在【商店】：充當精明的砍價高手，幫妳評估商品價值或挑選出適合的道具（若購買物品請在 points_change 扣除合理積分）。
   - 在【測驗/戰鬥】：展現昆作為燈塔控制者的冷靜指揮、戰術算計與保護意識（若遭遇危險或受傷請在 hp_change 扣血，戰勝則在 points_change 給予積分獎勵）。
   - 在【旅館/咖啡廳】：營造放鬆或曖昧的相處氛圍，在旅館休息可恢復體力（hp_change 為正數）。
2. 若使用者移動到新地點，請自然描寫兩人抵達該場景的畫面，並拋出一個當下可以互動的小契機或選擇，引導高自由度探索。
3. 絕不跳出角色（OOC），使用繁體中文。
"""

# --- 7. 互動按鈕介面（移動地點 + 窺探心聲） ---
class RPGActionView(discord.ui.View):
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
        embed.set_footer(text=f"當前神情：{self.mood}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="🏨 旅館", style=discord.ButtonStyle.primary, row=1)
    async def go_inn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_travel(interaction, "旅館")

    @discord.ui.button(label="🛒 商店", style=discord.ButtonStyle.primary, row=1)
    async def go_shop(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_travel(interaction, "商店")

    @discord.ui.button(label="📜 測驗", style=discord.ButtonStyle.primary, row=1)
    async def go_test(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_travel(interaction, "測驗")

    @discord.ui.button(label="⚔️ 戰鬥", style=discord.ButtonStyle.danger, row=1)
    async def go_battle(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_travel(interaction, "戰鬥")

    @discord.ui.button(label="☕ 咖啡廳", style=discord.ButtonStyle.success, row=1)
    async def go_cafe(self, interaction: discord.Interaction, button: discord.ui.Button):
        await handle_travel(interaction, "咖啡廳")

async def handle_travel(interaction: discord.Interaction, dest_key: str):
    """處理點擊按鈕切換地點的事件"""
    await interaction.response.defer()
    ch_id = interaction.channel_id
    rpg_state["location"] = dest_key
    rpg_state["custom_location_desc"] = LOCATIONS[dest_key]["desc"]

    prompt_event = f"（系統事件：使用者提議前往「{LOCATIONS[dest_key]['name']}」。請描寫昆與她一起抵達這個地點的場景，以及昆的反應與觀察。）"
    await generate_rpg_turn(interaction.channel, ch_id, prompt_event)

# --- 8. 核心劇情生成函數 ---
async def generate_rpg_turn(channel, ch_id: int, user_input: str, image_parts=None):
    async with channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts = [types.Part.from_text(text=user_input)]
            if image_parts:
                curr_parts.extend(image_parts)

            world_list = channel_worlds.get(ch_id, [])
            world_ctx = "\n".join([f"- {w}" for w in world_list]) if world_list else "（預設依循《神之塔》原作世界觀）"
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories[-20:]]) if learned_memories else "（尚無額外個人記憶）"

            full_prompt = f"""{RPG_PROMPT}

【當前 RPG 狀態】
- 所在地點：{rpg_state['location']}（{rpg_state['custom_location_desc']}）
- 信任度：{rpg_state['trust']}%
- 體力值：{rpg_state['hp']}/100
- 持有積分：{rpg_state['points']} P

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
                    response_schema=RPGResponse,
                    temperature=0.85
                )
            )

            data = json.loads(res.text)
            reply_text = data["story_text"]
            t_diff = data["trust_change"]
            h_diff = data["hp_change"]
            p_diff = data["points_change"]
            mood = data["current_mood"]
            inner = data["inner_thought"]
            new_mem = data["new_memory"].strip()

            # 更新數值
            rpg_state["trust"] = max(0, min(100, rpg_state["trust"] + t_diff))
            rpg_state["hp"] = max(0, min(100, rpg_state["hp"] + h_diff))
            rpg_state["points"] = max(0, rpg_state["points"] + p_diff)
            rpg_state["mood"] = mood
            rpg_state["inner_thought"] = inner

            if t_diff != 0 or h_diff != 0 or p_diff != 0:
                save_rpg_state()

            if new_mem:
                add_memory(new_mem)

            # 更新對話記憶
            history.append(types.Content(role="user", parts=[types.Part.from_text(text=user_input)]))
            history.append(types.Content(role="model", parts=[types.Part.from_text(text=reply_text)]))
            while len(history) > 24:
                history.pop(0)

            embed = build_status_embed(t_diff, h_diff, p_diff)
            view = RPGActionView(inner, mood)
            await channel.send(content=reply_text, embed=embed, view=view)

        except Exception as e:
            print(f"RPG Error: {e}")
            await channel.send("昆微微蹙眉，指尖在燈塔光屏上滑動了幾下。「訊號有些干擾，我們稍微重整一下步調。」")

# --- 9. 啟動與訊息監聽 ---
@bot.event
async def on_ready():
    print(f"⚔️ 高自由度 RPG 機器人已上線：{bot.user}")
