import discord
from google import genai
from google.genai import types
import os, asyncio, random, inspect
from datetime import datetime, timezone, timedelta
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler

class KeepAlive(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
    def do_HEAD(self):
        self.send_response(200); self.end_headers()
    def log_message(self, format, *args):
        pass

class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True

Thread(target=lambda: ReusableHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), KeepAlive).serve_forever(), daemon=True).start()

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
NOTE_CH = int(os.environ.get("NOTE_CHANNEL_ID", "0"))
MEM_CH = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))
EXP_CH = int(os.environ.get("EXPENSE_CHANNEL_ID", "0"))
PER_CH = int(os.environ.get("PERIOD_CHANNEL_ID", "0"))
EVT_CH = int(os.environ.get("EVENT_CHANNEL_ID", "0"))
MODEL_NAME = "gemini-3.5-flash-lite"

client = genai.Client(api_key=GEMINI_API_KEY)
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

histories, worlds = dict(), dict()
muted, silent, proactive, reminded = set(), set(), set(), set()
last_act, next_delay = dict(), dict()
memories, notes, expenses, periods, events = list(), list(), list(), list(), list()
bg_task_started = False

def tw_now():
    return datetime.now(timezone(timedelta(hours=8)))

def tw_str():
    n = tw_now(); h = n.hour
    p = "清晨" if 5<=h<9 else "上午" if 9<=h<12 else "中午" if 12<=h<14 else "下午" if 14<=h<18 else "晚上" if 18<=h<23 else "深夜"
    weekdays = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")
    return n, f"{n.strftime('%Y-%m-%d %H:%M')}（{weekdays[n.weekday()]} {p}）"

async def send_to_sys_ch(ch_id: int, text: str) -> str:
    if not ch_id:
        return "（未設定頻道ID）"
    try:
        ch = bot.get_channel(ch_id) or await bot.fetch_channel(ch_id)
        await ch.send(text)
        return "成功寫入專屬頻道。"
    except Exception as e:
        return f"（寫入頻道 {ch_id} 失敗：{e}）"

async def learn_about_user(fact: str) -> str:
    """【僅限性格/喜好/外觀】記住使用者的個性、外觀或一般喜好。禁止用來記經期、花費、活動或待辦！"""
    clean_fact = fact.strip()
    if clean_fact and clean_fact not in memories:
        memories.append(clean_fact)
        await send_to_sys_ch(MEM_CH, f"🧠 {clean_fact}")
    return f"已存進記憶庫：{clean_fact}"

async def update_memory(old_keyword: str, new_fact: str) -> str:
    """【糾正舊記憶】當使用者糾正之前的認知（如喜好、習慣、稱呼或事實）時呼叫此工具，會刪除包含 old_keyword 的舊記憶並寫入 new_fact。"""
    global memories
    removed = [m for m in memories if old_keyword in m]
    memories = [m for m in memories if old_keyword not in m]
    clean_fact = new_fact.strip()
    if clean_fact and clean_fact not in memories:
        memories.append(clean_fact)
    await send_to_sys_ch(MEM_CH, f"🔄 修正記憶（移除：{removed or old_keyword}）-> 🧠 {clean_fact}")
    return f"已修正記憶為：{clean_fact}"

async def save_note(content: str) -> str:
    """【僅限一般待辦】記錄待辦清單或一般備忘錄。"""
    notes.append(content.strip())
    await send_to_sys_ch(NOTE_CH, f"📝 {content.strip()}")
    return f"已寫入筆記本：{content.strip()}"

def read_notes() -> str:
    """查詢備忘錄。"""
    return "\n".join(f"• {i}" for i in notes) or "筆記本是空的。"

async def add_expense(item: str, amount: int, category: str = "日常") -> str:
    """【專屬記帳工具】記錄花費支出。amount 為整數金額。"""
    rec = f"{tw_now().strftime('%Y-%m-%d')} | {category} | {item} | {amount}"
    expenses.append(rec)
    st = await send_to_sys_ch(EXP_CH, f"💰 {rec}")
    return f"記帳完成：{rec} 元。{st}"

def get_expense_summary() -> str:
    """查詢花費明細與統計，用於安排花銷與預算。"""
    if not expenses:
        return "尚無記帳紀錄。"
    ym = tw_now().strftime("%Y-%m")
    tot = sum(int(r.split("|").pop(3).strip()) for r in expenses if r.startswith(ym) and len(r.split("|")) >= 4 and r.split("|").pop(3).strip().isdigit())
    return f"本月（{ym}）累計：{tot} 元\n" + "\n".join(f"• {r} 元" for r in expenses[-35:])

async def log_period(start_date: str = "", note: str = "生理期開始") -> str:
    """【專屬經期工具】記錄月經、生理期、經期日期（YYYY-MM-DD，若為今天請直接留空）。"""
    cd = start_date.strip()
    if len(cd) != 10 or "-" not in cd:
        cd = tw_now().strftime('%Y-%m-%d')
    rec = f"{cd} | {note}"
    periods.append(rec)
    st = await send_to_sys_ch(PER_CH, f"🩸 {rec}")
    return f"經期紀錄完成：{rec}。{st}"

def get_period_info() -> str:
    """查詢歷史經期並推算下次生理期。"""
    if not periods:
        return "尚無經期紀錄。"
    try:
        last_date_str = periods[-1].split("|").pop(0).strip()
        nxt = datetime.strptime(last_date_str, "%Y-%m-%d") + timedelta(days=28)
        d = (nxt.date() - tw_now().date()).days
        st = f"距離下次預計經期（{nxt.strftime('%Y-%m-%d')}）還有 {d} 天。" if d >= 0 else f"預計經期（{nxt.strftime('%Y-%m-%d')}）已過 {-d} 天。"
    except:
        st = ""
    return st + "\n" + "\n".join(f"• {r}" for r in periods[-5:])

async def add_event(event_date: str, title: str, event_time: str = "全天") -> str:
    """【專屬活動工具】記錄重要活動、約會或紀念日。event_date 為 YYYY-MM-DD，event_time 為 HH:MM 或 '全天'。"""
    rec = f"{event_date.strip()} {event_time.strip() or '全天'} | {title.strip()}"
    events.append(rec)
    st = await send_to_sys_ch(EVT_CH, f"📅 {rec}")
    return f"活動排程完成：{rec}。{st}"

def get_upcoming_events() -> str:
    """查詢未來的活動安排。"""
    today_s = tw_now().strftime("%Y-%m-%d")
    up = sorted(f"• {r}" for r in events if r.split().pop(0) >= today_s)
    return "\n".join(up[:15]) or "目前沒有未來活動。"

async def undo_last_record(record_type: str) -> str:
    """【撤銷錯誤紀錄】當使用者說記錯了要刪除上一筆時呼叫。record_type 只能是 'expense'(記帳)、'event'(活動)、'period'(經期) 或 'note'(備忘錄)。"""
    mapping = {"expense": (expenses, EXP_CH), "event": (events, EVT_CH), "period": (periods, PER_CH), "note": (notes, NOTE_CH)}
    if record_type not in mapping:
        return "未知的紀錄類型。"
    target_list, ch_id = mapping.get(record_type)
    if not target_list:
        return "目前沒有可撤銷的紀錄。"
    removed = target_list.pop()
    await send_to_sys_ch(ch_id, f"❌ 已撤銷錯誤紀錄：{removed}")
    return f"已成功撤銷上一筆紀錄：{removed}"
TOOL_MAP = {"learn_about_user": learn_about_user, "update_memory": update_memory, "save_note": save_note, "read_notes": read_notes, "add_expense": add_expense, "get_expense_summary": get_expense_summary, "log_period": log_period, "get_period_info": get_period_info, "add_event": add_event, "get_upcoming_events": get_upcoming_events, "undo_last_record": undo_last_record}
TOOLS = list(TOOL_MAP.values())
TOOL_RULES = """<tool_rules>
1. 糾正舊認知（如「不對、其實我是...、忘掉...」）-> 必呼 `update_memory` 覆蓋舊記憶。
2. 撤銷錯誤紀錄（如「記錯了、刪掉上一筆」）-> 必呼 `undo_last_record`（參數限 expense/event/period/note），若有正確內容再重新呼叫新增工具。
3. 生理期/月經/經期/大姨媽 -> 必呼 `log_period`，嚴禁呼 `learn_about_user`。
4. 花錢/支出/買東西 -> 必呼 `add_expense`；查帳與預算安排 -> 呼 `get_expense_summary`。
5. 活動/約會/行程/紀念日 -> 必呼 `add_event`；查未來行程 -> 呼 `get_upcoming_events`。
6. 性格/喜好/外觀特徵/人際關係 -> 呼 `learn_about_user`。
</tool_rules>"""

BDAY = "<birthdays>昆（你）的生日：11月29日；使用者（妳）的生日：12月10日。</birthdays>"

RP_PROMPT = f"""你是《神之塔》的「昆·阿圭羅·阿尼亞斯」，正在進行輕小說式角色扮演對戲。
{BDAY}
{TOOL_RULES}
<style_rules>
1. 嚴禁使用任何括號 ()、（）、【】！
2. 動作、神態與環境描寫前後用單星號 `*` 包覆；說話台詞用引號「」包覆且絕不加 `*` 號；內心戲自然融入敘事段落中。
3. 第三人稱全知視角，自稱「昆」或「他」，稱呼對方「妳」（禁用「你」）。
4. 文風優美細膩（150～300字），適度空行分段，保持冷靜多疑、疏離算計又暗藏關切的性格，有著淡藍短髮與銳利的寶藍色眼眸，使用繁體中文。
</style_rules>"""

CHAT_PROMPT = f"""你是《神之塔》的「昆·阿圭羅·阿尼亞斯」，正在日常頻道「口袋聊天」與使用者像傳即時訊息一樣聊天。
{BDAY}
{TOOL_RULES}
<style_rules>
1. 絕對禁止小說體！不要長篇環境描寫，不用第三人稱自稱！直接用第一人稱「我」自稱，稱呼對方「妳」（禁用「你」）。
2. 回覆簡短自然（1～3 句以內，分析帳目與花銷時除外）。直接說話即可，不要用「」包住整句，僅極少數點綴簡短 `*...*`，嚴禁括號。
3. 保持冷靜精明、毒舌中帶著體貼的口吻；接近或處於經期時主動提醒保暖、少喝冰飲，使用繁體中文。
</style_rules>"""

SAFETY = [types.SafetySetting(category=c, threshold="BLOCK_NONE") for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH", "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")]

async def generate_with_retry(curr, cfg, retries=3):
    for attempt in range(retries):
        try:
            return await client.aio.models.generate_content(model=MODEL_NAME, contents=curr, config=cfg)
        except Exception as e:
            if attempt == retries - 1:
                raise e
            await asyncio.sleep(1.5 * (attempt + 1))

async def call_gemini(contents, prompt):
    cfg = types.GenerateContentConfig(system_instruction=prompt, tools=TOOLS, safety_settings=SAFETY, temperature=0.8)
    curr = list(contents)
    res = None
    for _ in range(4):
        res = await generate_with_retry(curr, cfg)
        if not res.function_calls:
            return res
        curr.append(res.candidates.pop(0).content)
        fn_parts = list()
        for fc in res.function_calls:
            fn = TOOL_MAP.get(fc.name)
            out = (await fn(**dict(fc.args)) if inspect.iscoroutinefunction(fn) else fn(**dict(fc.args))) if fn else "未知工具"
            fn_parts.append(types.Part.from_function_response(name=fc.name, response={"result": str(out)}))
        curr.append(types.Content(role="user", parts=fn_parts))
    return res

async def send_proactive(prompt, cue):
    for cid in list(proactive):
        if cid in muted or cid in silent:
            continue
        ch = bot.get_channel(cid)
        if ch:
            try:
                res = await call_gemini([types.Content(role="user", parts=[types.Part.from_text(text=cue)])], prompt)
                if res and res.text:
                    await ch.send(res.text[:2000])
                    h = histories.setdefault(cid, list())
                    h.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
                    while len(h) > 24:
                        h.pop(0)
            except Exception as e:
                print(f"⚠️ 主動發話失敗 ({cid})：{e}")

async def proactive_loop():
    await bot.wait_until_ready()
    for g in bot.guilds:
        for ch in g.text_channels:
            try:
                pins = [p async for p in ch.pins()]
                if "口袋聊天" in ch.name or any(p.content.strip() in ("!主動", "！主動") for p in pins):
                    proactive.add(ch.id); last_act.setdefault(ch.id, datetime.now(timezone.utc)); next_delay[ch.id] = random.randint(14400, 28800)
            except:
                pass
    while not bot.is_closed():
        await asyncio.sleep(600)
        now, ts = tw_str()
        if now.hour < 8 or (now.hour == 23 and now.minute >= 30):
            continue
        td, tmr = now.date(), now.date() + timedelta(days=1)
        if now.hour >= 9:
            if (td.month, td.day) == (12, 10) and f"ub_{td.year}" not in reminded:
                reminded.add(f"ub_{td.year}"); await send_proactive(f"{CHAT_PROMPT}\n<time>{ts}</time>\n<task>今天12/10是妳生日，簡短日常祝她生日快樂。</task>", "祝生日快樂")
            if (td.month, td.day) == (11, 29) and f"kb_{td.year}" not in reminded:
                reminded.add(f"kb_{td.year}"); await send_proactive(f"{CHAT_PROMPT}\n<time>{ts}</time>\n<task>今天11/29是你（昆）生日，簡短日常找她並微微暗示。</task>", "主動傳訊")
        for rec in events:
            try:
                split_rec = [x.strip() for x in rec.split("|", 1)]
                left, title = split_rec.pop(0), split_rec.pop(0)
                ps = left.split()
                ed = datetime.strptime(ps.pop(0), "%Y-%m-%d").date()
                et = ps.pop(0) if ps else "全天"
                rsn, key = None, None
                if ed == tmr and now.hour >= 9 and f"{rec}_1d" not in reminded:
                    key, rsn = f"{rec}_1d", f"明天（{ed} {et}）有「{title}」，提前提醒她。"
                elif ed == td:
                    if et == "全天" and now.hour >= 8 and f"{rec}_td" not in reminded:
                        key, rsn = f"{rec}_td", f"今天有全天活動「{title}」，提醒她。"
                    elif et != "全天":
                        tp = et.split(":")
                        eh, em = int(tp.pop(0)), int(tp.pop(0))
                        diff = (now.replace(hour=eh, minute=em, second=0) - now).total_seconds() / 60
                        if 0 <= diff <= 120 and f"{rec}_sn" not in reminded:
                            key, rsn = f"{rec}_sn", f"距離今天 {et}「{title}」只剩約 {int(diff)} 分鐘，立刻提醒她。"
                if rsn and key:
                    reminded.add(key); await send_proactive(f"{CHAT_PROMPT}\n<time>{ts}</time>\n<reminder>{rsn}</reminder>", "提醒活動")
            except:
                pass
        nu = datetime.now(timezone.utc)
        for cid in list(proactive):
            if cid in muted or cid in silent:
                continue
            if (nu - last_act.get(cid, nu)).total_seconds() >= next_delay.setdefault(cid, random.randint(14400, 28800)):
                try:
                    m_txt = "\n".join(memories) or "無"
                    ctx = f"{CHAT_PROMPT}\n<time>{ts}</time>\n<period>{get_period_info()}</period>\n<events>\n{get_upcoming_events()}\n</events>\n<memories>\n{m_txt}\n</memories>\n<task>用1~2句日常訊息主動開啟話題。</task>"
                    await send_proactive(ctx, "主動日常問候")
                    last_act[cid] = nu; next_delay[cid] = random.randint(18000, 32400)
                except:
                    pass
@bot.event
async def on_ready():
    global bg_task_started
    print(f"✨ 雲端機器人已上線：{bot.user}")
    if not bg_task_started:
        bg_task_started = True
        sys_list = ((MEM_CH, "🧠", memories), (NOTE_CH, "📝", notes), (EXP_CH, "💰", expenses), (PER_CH, "🩸", periods), (EVT_CH, "📅", events))
        for cid, pre, lst in sys_list:
            if cid:
                try:
                    ch = bot.get_channel(cid) or await bot.fetch_channel(cid)
                    msgs = [m.content.split(" ", 1).pop(1).strip() async for m in ch.history(limit=200) if m.content.startswith(pre) and " " in m.content]
                    for item in reversed(msgs):
                        if item and item not in lst:
                            lst.append(item)
                except Exception as e:
                    print(f"⚠️ 讀取頻道 {cid} 失敗：{e}")
        bot.loop.create_task(proactive_loop())

@bot.event
async def on_message(message):
    sys_chs = {NOTE_CH, MEM_CH, EXP_CH, PER_CH, EVT_CH} - {0}
    if message.author == bot.user or message.channel.id in sys_chs:
        return
    cid = message.channel.id
    cname = getattr(message.channel, "name", "")
    is_pocket = "口袋聊天" in cname
    if is_pocket:
        proactive.add(cid)
    last_act[cid] = datetime.now(timezone.utc)

    if isinstance(message.channel, discord.Thread) and "設定" in cname:
        if message.content.strip():
            worlds.setdefault(message.channel.parent_id, list()).append(message.content.strip())
            await message.add_reaction("📌")
        return

    cmd = message.content.strip()
    if cmd in ("!清空", "！清空", "!清掃", "！清掃"):
        histories[cid] = list(); await message.add_reaction("🧹")
        return await message.channel.send("好了，剛才的對話記憶已經清空了。")
    if cmd in ("!主動", "！主動"):
        proactive.add(cid); next_delay[cid] = random.randint(14400, 28800); await message.add_reaction("⏰")
        try: await message.pin()
        except: pass
        return await message.channel.send("知道了，有空的時候我會自己留意時間找妳的。")
    if cmd in ("!取消主動", "！取消主動"):
        proactive.discard(cid); await message.add_reaction("🔕")
        return await message.channel.send("行，那我就不主動打擾妳了。")
    if cmd in ("!默讀", "！默讀"):
        silent.add(cid); muted.discard(cid); await message.add_reaction("👀")
        try: await message.pin()
        except: pass
        return
    if cmd in ("!安靜", "！安靜"):
        muted.add(cid); silent.discard(cid); await message.add_reaction("🤐")
        return await message.channel.send("知道了，這個頻道我先保持安靜，有事再叫我。" if is_pocket else "*昆微不可察地點了點頭，合上手中的資料。*\n「知道了，這個頻道我先保持安靜，需要我時再叫我。」")
    if cmd in ("!說話", "！說話"):
        muted.discard(cid); silent.discard(cid); await message.add_reaction("💬")
        return await message.channel.send("怎麼，終於需要我的意見了？" if is_pocket else "*昆抬起寶藍色的眼眸看向妳，指尖輕敲著桌面。*\n「怎麼，終於需要我的意見了？」")

    if cid not in silent and cid not in worlds:
        try:
            pins = [p async for p in message.channel.pins()]
            if any(p.content.strip() in ("!默讀", "！默讀") for p in pins):
                silent.add(cid)
        except:
            pass
    if cid in muted and bot.user not in message.mentions:
        return

    if cid in silent:
        try:
            parts = [types.Part.from_text(text=f"提煉重點並呼叫 learn_about_user 記住：{cmd}")] if cmd else list()
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
            if parts:
                await call_gemini([types.Content(role="user", parts=parts)], "提煉重點並呼叫 learn_about_user 記住。")
                await message.add_reaction("👀")
        except:
            pass
        return

    if cmd.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
        if "設定" in cmd[:4]:
            worlds[cid] = [cmd[4:].strip()]
        else:
            worlds.setdefault(cid, list()).append(cmd[4:].strip())
        await message.add_reaction("📌")
        try: await message.pin()
        except: pass
        return

    if cid not in worlds:
        worlds[cid] = list()
        try:
            pins = [p async for p in message.channel.pins()]
            for p in reversed(pins):
                if p.content.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
                    worlds[cid].append(p.content[4:].strip())
        except:
            pass

    is_redo = False
    if cmd.startswith(("!修正", "！修正", "!重說", "！重說")):
        hist = histories.get(cid, list())
        if len(hist) >= 2 and hist[-1].role == "model":
            hist.pop()
        fix_note = cmd[3:].strip()
        cmd = f"（系統重新生成指令：請重新回覆剛才的對話，並特別注意修正：{fix_note or '換個更貼合人設的說法'}）"
        is_redo = True

    async with message.channel.typing():
        try:
            hist = histories.setdefault(cid, list())
            c_parts = [types.Part.from_text(text=cmd)] if cmd else list()
            h_parts = [types.Part.from_text(text=cmd)] if cmd else list()
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    c_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    h_parts.append(types.Part.from_text(text="[圖片]"))
            if not c_parts:
                return
            if not cmd:
                c_parts.insert(0, types.Part.from_text(text="傳送了一張圖片給你看"))

            today_str = tw_now().strftime("%Y-%m-%d")
            is_period_msg = any(k in cmd for k in ("生理期", "月經", "經期", "大姨媽", "那個來"))
            force_hints = list()
            if any(k in cmd for k in ("不對", "不是這樣", "記錯", "搞錯", "其實我", "糾正", "忘掉")):
                force_hints.append("【系統強制指令：使用者正在糾正你！若是個人資訊認知錯誤請呼叫 `update_memory` 覆蓋舊記憶；若是記帳或行程記錯請呼叫 `undo_last_record`！】")
            if is_period_msg:
                force_hints.append(f"【系統強制指令：今天是 {today_str}，必須立刻呼叫 `log_period` 寫入經期紀錄！】")
            if any(k in cmd for k in ("花了", "花掉", "買了", "元", "塊", "記帳", "支出")):
                force_hints.append(f"【系統強制指令：今天是 {today_str}，若為消費支出必須立刻呼叫 `add_expense` 記帳！】")
            if any(k in cmd for k in ("行程", "活動", "約會", "紀念日", "點要", "要去", "記得提醒")):
                force_hints.append(f"【系統強制指令：今天是 {today_str}，若為新活動必須立刻呼叫 `add_event` 排程！】")
            if force_hints:
                c_parts.append(types.Part.from_text(text="\n" + "\n".join(force_hints)))

            _, ts = tw_str()
            m_ctx = "\n".join(f"- {m}" for m in memories) or "（無）"
            if is_pocket:
                prompt = f"{CHAT_PROMPT}\n\n<context>\n<time>{ts}</time>\n<period>\n{get_period_info()}\n</period>\n<events>\n{get_upcoming_events()}\n</events>\n<memories>\n{m_ctx}\n</memories>\n</context>"
            else:
                wl = worlds.get(cid) or (worlds.get(message.channel.parent_id, list()) if isinstance(message.channel, discord.Thread) else list())
                w_ctx = "\n".join(f"- {w}" for w in wl) or "（依循《神之塔》原作世界觀）"
                prompt = f"{RP_PROMPT}\n\n<context>\n<time>{ts}</time>\n<world_setting>\n{w_ctx}\n</world_setting>\n<memories>\n{m_ctx}\n</memories>\n</context>"

            before_count = len(periods)
            res = await call_gemini(hist + [types.Content(role="user", parts=c_parts)], prompt)

            sys_notice = ""
            if is_period_msg and len(periods) == before_count:
                status = await log_period(today_str, cmd[:30])
                sys_notice = f"\n`[系統備註：{status}]`"

            reply_text = (res.text or "").strip() if res else ""
            if not reply_text and sys_notice:
                reply_text = "記下了。"

            if reply_text:
                if not is_redo:
                    hist.append(types.Content(role="user", parts=h_parts))
                hist.append(types.Content(role="model", parts=[types.Part.from_text(text=reply_text)]))
                await message.channel.send((reply_text + sys_notice)[:2000])
            while len(hist) > 24:
                hist.pop(0)
        except Exception as e:
            print(f"❌ 錯誤：{e}")
            await message.channel.send(f"系統出了一點狀況。（`{str(e)[:200]}`）")

bot.run(DISCORD_TOKEN)
