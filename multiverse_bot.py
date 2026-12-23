import discord
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import os, json, random
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

class KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Multiverse Bot Alive!")

Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), KeepAliveHandler).serve_forever(), daemon=True).start()

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NOTE_CHANNEL_ID = int(os.environ.get("NOTE_CHANNEL_ID", "0"))
MEMORY_CHANNEL_ID = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

channel_histories, channel_worlds, channel_states, channel_memories = {}, {}, {}, {}
MONTHS = ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"]
TIME_SLOTS = ["🌅 清晨", "☀️ 正午", "🌇 黃昏", "🌙 深夜"]
WEATHERS = ["晴朗無雲", "微風徐徐", "薄霧瀰漫", "細雨綿綿", "星空璀璨", "陰雲密布"]

def get_state(ch_id: int, ch_name: str = "") -> dict:
    if ch_id not in channel_states:
        channel_states[ch_id] = {
            "world": f"《{ch_name}》專屬世界觀" if ch_name else "《神之塔》原作世界觀",
            "curr": "積分", "m": 2, "d": 15, "t": 1, "w": "微風徐徐",
            "loc": "初始據點", "desc": "安靜舒適的起點，隨時準備展開探索。",
            "trust": 35, "hp": 100, "pts": 5000, "mood": "冷靜觀察中",
            "thought": "新的環境嗎？先觀察一下周圍的狀況再說吧。"
        }
    return channel_states[ch_id]

def step_time(s: dict, steps: int = 1):
    for _ in range(steps):
        s["t"] += 1
        if s["t"] >= 4:
            s["t"] = 0
            s["d"] += 1
            if random.random() < 0.65:
                s["w"] = random.choice(WEATHERS)
            if s["d"] > 30:
                s["d"] = 1
                s["m"] = (s["m"] + 1) % 12

def cal_str(s: dict) -> str:
    return f"{MONTHS[s['m']]}{s['d']}日 ｜ {TIME_SLOTS[s['t']]} ｜ {s['w']}"

class TurnData(BaseModel):
    story: str = Field(description="符合當前世界觀的隨機劇情與昆的對話（嚴禁括號，第三人稱全知視角，稱呼對方為「妳」，約160~260字）")
    new_world: str = Field(description="若切換了世界觀則填寫新世界簡稱，否則留空字串")
    new_curr: str = Field(description="若切換了世界觀則填寫新貨幣名稱（如金幣、日圓），否則留空字串")
    new_loc: str = Field(description="若移動或切換世界則自動生成貼合世界觀的新地點名稱，否則留空字串")
    new_desc: str = Field(description="若生成了新地點則用一句話描述環境，否則留空字串")
    time_pass: int = Field(description="消耗時段數（一般對話0，移動/戰鬥1，休息2）")
    t_diff: int = Field(description="信任度變化（-3到+5）")
    h_diff: int = Field(description="體力變化（受傷負數，休息進食正數，否則0）")
    p_diff: int = Field(description="金錢變化（消費負數，賺取正數，否則0）")
    mood: str = Field(description="昆當下的表面情緒")
    thought: str = Field(description="昆沒說出口的真實心聲（30~60字，嚴禁括號）")
    memory: str = Field(description="若發生值得永久記住的重要事件則寫一句簡短紀錄，否則留空字串")

def save_state(ch_id: int, s: dict):
    if ch := bot.get_channel(MEMORY_CHANNEL_ID):
        msg = f"🌌 CH[{ch_id}]:{s['world']}|{s['curr']}|{s['m']}|{s['d']}|{s['t']}|{s['w']}|{s['trust']}|{s['hp']}|{s['pts']}|{s['loc']}|{s['desc']}"
        bot.loop.create_task(ch.send(msg))

def add_mem(ch_id: int, fact: str):
    if fact and fact not in channel_memories.setdefault(ch_id, []):
        channel_memories[ch_id].append(fact)
        if ch := bot.get_channel(MEMORY_CHANNEL_ID):
            bot.loop.create_task(ch.send(f"🧠 CH[{ch_id}]:{fact}"))

def bar(v: int) -> str:
    v = max(0, min(100, v))
    return f"{'█' * (v // 10)}{'░' * (10 - v // 10)} {v}%"

def make_embed(s: dict, td=0, hd=0, pd=0) -> discord.Embed:
    e = discord.Embed(title=f"📍 {s['loc']}", description=f"🌌 **世界觀**：{s['world']}\n📅 **時間軸**：{cal_str(s)}\n*{s['desc']}*", color=0x3498DB)
    e.add_field(name="💙 信任度", value=f"{bar(s['trust'])}{f' ({td:+d})' if td else ''}", inline=True)
    e.add_field(name="❤️ 狀態體力", value=f"{bar(s['hp'])}{f' ({hd:+d})' if hd else ''}", inline=True)
    e.add_field(name=f"💰 持有{s['curr']}", value=f"{s['pts']:,}{f' ({pd:+d})' if pd else ''}", inline=True)
    e.set_footer(text=f"🎭 昆的狀態：{s['mood']} ｜ 本頻道獨立自動存檔")
    return e

SYS_PROMPT = """你現在是《神之塔》的「昆·阿圭羅·阿尼亞斯」，正在與使用者進行跨世界觀高自由度冒險互動。
【絕對禁令】
1. 嚴禁在 story 與 thought 中使用任何括號（()、（）、【】、*...*）！動作與心理必須自然融入小說段落。
2. 採用「第三人稱全知視角」，稱呼自己為「昆」或「他」，稱呼對方一律用女字旁的「妳」，嚴禁「你」。對話用「」包覆。
3. 無論處於何種世界觀，昆寶藍色雙眸、淺色短髮、聰明狡黠、微毒舌暗中護短的靈魂不變，衣著道具與周圍環境須100%自動貼合該世界觀。
4. 若地點為「初始據點」，請主動在 new_loc 與 new_desc 生成該世界觀的具體初始場景。結合時間天氣加入隨機小事件，絕不OOC，用繁體中文。"""

class GameView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔮 窺探心聲", style=discord.ButtonStyle.secondary, row=0)
    async def peek(self, itx: discord.Interaction, btn: discord.ui.Button):
        s = get_state(itx.channel_id, getattr(itx.channel, "name", ""))
        e = discord.Embed(title="💭 昆的真實想法（僅妳可見）", description=f"「{s['thought']}」", color=0x5DADE2)
        e.set_footer(text=f"狀態：{s['mood']} ｜ {s['world']}")
        await itx.response.send_message(embed=e, ephemeral=True)

    @discord.ui.button(label="🎲 探索當前世界新地點", style=discord.ButtonStyle.success, row=0)
    async def explore(self, itx: discord.Interaction, btn: discord.ui.Button):
        await itx.response.defer()
        s = get_state(itx.channel_id, getattr(itx.channel, "name", ""))
        await play_turn(itx.channel, itx.channel_id, getattr(itx.channel, "name", ""), f"（系統指令：在「{s['world']}」世界觀下自動創造一個全新地點 new_loc 與 new_desc，描寫兩人抵達後的隨機奇遇！）")

    @discord.ui.button(label="🌀 隨機穿越平行世界", style=discord.ButtonStyle.primary, row=1)
    async def warp(self, itx: discord.Interaction, btn: discord.ui.Button):
        await itx.response.defer()
        s = get_state(itx.channel_id, getattr(itx.channel, "name", ""))
        worlds = ["現代都市・暗藏異能組織的繁華夜都", "西幻魔法學院・充滿魔導具的古老學園", "賽博龐克・霓虹與財閥統治的未來不夜城", "現代日常・大學校園與煙火氣商店街", "蒸汽龐克・齒輪飛空艇與偵探推理霧都", "末日廢土・兩人相依為命的避難所邊境"]
        chosen = random.choice([w for w in worlds if w != s["world"]])
        await play_turn(itx.channel, itx.channel_id, getattr(itx.channel, "name", ""), f"（系統指令：切換世界觀為「{chosen}」！請自動設定 new_world、new_curr 並生成初始地點 new_loc 與 new_desc，描寫昆在該世界的身分裝扮與開場互動！）")

    @discord.ui.button(label="⚡ 觸發隨機突發事件", style=discord.ButtonStyle.danger, row=1)
    async def event(self, itx: discord.Interaction, btn: discord.ui.Button):
        await itx.response.defer()
        s = get_state(itx.channel_id, getattr(itx.channel, "name", ""))
        await play_turn(itx.channel, itx.channel_id, getattr(itx.channel, "name", ""), f"（系統指令：根據「{s['world']}」與地點「{s['loc']}」，隨機製造突發事件、意外遭遇、商店奇遇或戰鬥危機，描寫昆如何冷靜應對並與妳配合！）")

async def play_turn(channel, ch_id: int, ch_name: str, text: str, imgs=None):
    async with channel.typing():
        try:
            s = get_state(ch_id, ch_name)
            hist = channel_histories.setdefault(ch_id, [])
            parts = [types.Part.from_text(text=text)] + (imgs or [])
            t_ctx = "\n".join([f"- {w}" for w in channel_worlds.get(ch_id, [])]) or "（無額外設定）"
            m_ctx = "\n".join([f"- {m}" for m in (channel_memories.get(0, []) + channel_memories.get(ch_id, []))[-20:]]) or "（無）"
            prompt = f"{SYS_PROMPT}\n【本頻道狀態({ch_name})】世界:{s['world']}(貨幣:{s['curr']})｜時間:{cal_str(s)}｜地點:{s['loc']}({s['desc']})｜信任:{s['trust']}%｜體力:{s['hp']}｜錢:{s['pts']}\n【補充設定】\n{t_ctx}\n【記憶】\n{m_ctx}"
            res = client.models.generate_content(model="gemini-2.5-flash", contents=hist + [types.Content(role="user", parts=parts)], config=types.GenerateContentConfig(system_instruction=prompt, response_mime_type="application/json", response_schema=TurnData, temperature=0.95))
            d = json.loads(res.text)
            if d["new_world"].strip(): s["world"] = d["new_world"].strip()
            if d["new_curr"].strip(): s["curr"] = d["new_curr"].strip()
            if d["new_loc"].strip():
                s["loc"] = d["new_loc"].strip()
                s["desc"] = d["new_desc"].strip() or "探索中的新區域"
            if d["time_pass"] > 0: step_time(s, min(3, d["time_pass"]))
            s["trust"] = max(0, min(100, s["trust"] + d["t_diff"]))
            s["hp"] = max(0, min(100, s["hp"] + d["h_diff"]))
            s["pts"] = max(0, s["pts"] + d["p_diff"])
            s["mood"], s["thought"] = d["mood"], d["thought"]
            save_state(ch_id, s)
            if d["memory"].strip(): add_mem(ch_id, f"[{MONTHS[s['m']]}{s['d']}日] {d['memory'].strip()}")
            hist.extend([types.Content(role="user", parts=[types.Part.from_text(text=text)]), types.Content(role="model", parts=[types.Part.from_text(text=d["story"])])])
            while len(hist) > 24: hist.pop(0)
            await channel.send(content=d["story"], embed=make_embed(s, d["t_diff"], d["h_diff"], d["p_diff"]), view=GameView())
        except Exception as e:
            print(f"Error: {e}")
            await channel.send("昆微微蹙眉，指尖輕敲桌面。「稍微等一下，訊號有些干擾，我們馬上繼續。」")

@bot.event
async def on_ready():
    print(f"🌌 全自動分頻道跨世界觀機器人已上線：{bot.user}")
    if mem_ch := bot.get_channel(MEMORY_CHANNEL_ID):
        loaded = set()
        async for m in mem_ch.history(limit=300):
            if m.content.startswith("🧠 CH["):
                try:
                    h, f = m.content.split("]:", 1)
                    channel_memories.setdefault(int(h[6:]), []).append(f)
                except Exception: pass
            elif m.content.startswith("🧠 "):
                channel_memories.setdefault(0, []).append(m.content[2:])
            elif m.content.startswith("🌌 CH["):
                try:
                    h, p = m.content.split("]:", 1)
                    cid = int(h[6:])
                    if cid not in loaded:
                        v = p.split("|")
                        channel_states[cid] = {"world": v[0], "curr": v[1], "m": int(v[2]), "d": int(v[3]), "t": int(v[4]), "w": v[5], "trust": int(v[6]), "hp": int(v[7]), "pts": int(v[8]), "loc": v[9], "desc": v[10] if len(v) > 10 else "探索區域", "mood": "冷靜觀察中", "thought": "繼續觀察接下來的發展吧。"}

