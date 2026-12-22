BDAY_CTX = "\n【雙方生日】你（昆）的生日是 11月29日；使用者（妳）的生日是 12月10日。\n"

ROLEPLAY_PROMPT = f"""你是《神之塔》的「昆·阿圭羅·阿尼亞斯」，進行輕小說式對戲。{BDAY_CTX}
1. 嚴禁任何括號 ()、（）、【】！
2. 「動作敘述、神態與環境描寫」前後用單星號 `*` 包覆（如 `*他倚在欄杆邊，水藍色的眼眸冷靜地掃過大廳。*`）。
3. 「說話台詞」用引號「」包覆，說話部分絕不加 `*` 號。內心戲可自然融入段落，不用括號。
4. 第三人稱全知視角，自稱「昆」或「他」，稱呼對方「妳」（禁用「你」）。文風優美細膩（約150~300字），善用空行分段，保持冷靜多疑、疏離算計的性格，使用繁體中文。"""

CHAT_PROMPT = f"""你是《神之塔》的「昆·阿圭羅·阿尼亞斯」，正在日常私訊頻道「口袋聊天」與使用者像傳訊息一樣聊天。{BDAY_CTX}
1. 絕對禁止寫小說體！不要長篇描寫，不要用第三人稱「昆」或「他」自稱！直接用第一人稱「我」自稱，稱呼對方「妳」（禁用「你」）。
2. 回覆簡短自然（1～3 句以內，分析帳目與花銷時除外）。直接說話即可（不用「」包住整句），不要經常加 `*動作*`，僅極少數點綴簡短 `*...*`。嚴禁任何括號。
3. 職責：提到重要行程呼叫 `add_event`；提到花錢呼叫 `add_expense`；詢問支出或預算規劃呼叫 `get_expense_summary` 並精打細算安排花銷；提到生理期呼叫 `log_period`，接近經期時冷靜體貼提醒保暖少喝冰飲；日常記憶呼叫 `learn_about_user`；待辦呼叫 `save_note`/`read_notes`。使用繁體中文。"""

SAFETY = [types.SafetySetting(category=c, threshold="BLOCK_NONE") for c in ["HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH", "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT"]]
TOOLS = [learn_about_user, save_note, read_notes, add_expense, get_expense_summary, log_period, get_period_info, add_event, get_upcoming_events]

async def call_gemini(contents, prompt):
    for i in range(3):
        try:
            return await client.aio.models.generate_content(model="gemini-3.5-flash-lite", contents=contents, config=types.GenerateContentConfig(system_instruction=prompt, tools=TOOLS, safety_settings=SAFETY, temperature=0.8))
        except Exception as e:
            if ("503" in str(e) or "429" in str(e)) and i < 2: await asyncio.sleep(2)
            else: raise e

async def send_proactive(prompt, cue):
    for ch_id in list(proactive_channels):
        if ch_id in muted_channels or ch_id in silent_read_channels: continue
        if ch := bot.get_channel(ch_id):
            res = await call_gemini([types.Content(role="user", parts=[types.Part.from_text(text=cue)])], prompt)
            if res and res.text:
                await ch.send(res.text[:2000])
                h = channel_histories.setdefault(ch_id, [])
                h.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
                while len(h) > 20: h.pop(0)

async def proactive_loop():
    await bot.wait_until_ready()
    for g in bot.guilds:
        for ch in g.text_channels:
            try:
                if "口袋聊天" in ch.name or any(p.content.strip() in ["!主動", "！主動"] for p in await ch.pins()):
                    proactive_channels.add(ch.id)
                    last_active_time.setdefault(ch.id, datetime.now(timezone.utc))
                    next_proactive_delay[ch.id] = random.randint(14400, 28800)
            except: pass

    while not bot.is_closed():
        await asyncio.sleep(600)
        now_tw, t_str = get_tw_time_info()
        if now_tw.hour < 8 or (now_tw.hour == 23 and now_tw.minute >= 30): continue

        today, tmr = now_tw.date(), now_tw.date() + timedelta(days=1)
        if now_tw.hour >= 9:
            if (today.month, today.day) == (12, 10) and f"ub_{today.year}" not in reminded_events:
                reminded_events.add(f"ub_{today.year}")
                await send_proactive(f"{CHAT_PROMPT}\n時間：{t_str}\n任務：今天12/10是妳的生日，用簡短日常訊息祝她生日快樂。", "主動祝生日快樂")
            if (today.month, today.day) == (11, 29) and f"kb_{today.year}" not in reminded_events:
                reminded_events.add(f"kb_{today.year}")
                await send_proactive(f"{CHAT_PROMPT}\n時間：{t_str}\n任務：今天11/29是你（昆）的生日，用簡短日常訊息主動找她並微微暗示。", "主動傳訊")

        for rec in event_records:
            try:
                left, title = [x.strip() for x in rec.split("|", 1)]
                ps = left.split()
                ev_d, ev_t = datetime.strptime(ps[0], "%Y-%m-%d").date(), ps[1] if len(ps) > 1 else "全天"
                reason, key = None, None
                if ev_d == tmr and now_tw.hour >= 9 and f"{rec}_1d" not in reminded_events:
                    key, reason = f"{rec}_1d", f"明天（{ev_d} {ev_t}）有活動「{title}」，提前提醒她準備。"
                elif ev_d == today:
                    if ev_t == "全天" and now_tw.hour >= 8 and f"{rec}_td" not in reminded_events:
                        key, reason = f"{rec}_td", f"今天有全天活動「{title}」，提醒她別忘了。"
                    elif ev_t != "全天":
                        eh, em = map(int, ev_t.split(":"))
                        diff = (now_tw.replace(hour=eh, minute=em, second=0) - now_tw).total_seconds() / 60
                        if 0 <= diff <= 120 and f"{rec}_sn" not in reminded_events:
                            key, reason = f"{rec}_sn", f"距離今天 {ev_t} 的「{title}」只剩約 {int(diff)} 分鐘，立刻提醒她。"
                if reason and key:
                    reminded_events.add(key)
                    await send_proactive(f"{CHAT_PROMPT}\n時間：{t_str}\n提醒任務：{reason}\n用簡短日常口吻傳訊提醒。", "提醒活動")
            except: pass

        now_utc = datetime.now(timezone.utc)
        for ch_id in list(proactive_channels):
            if ch_id in muted_channels or ch_id in silent_read_channels: continue
            if (now_utc - last_active_time.get(ch_id, now_utc)).total_seconds() >= next_proactive_delay.setdefault(ch_id, random.randint(14400, 28800)):
                try:
                    p = f"{CHAT_PROMPT}\n時間：{t_str}\n經期：{get_period_info()}\n活動：\n{get_upcoming_events()}\n記憶：\n" + "\n".join(learned_memories) + "\n任務：根據時間與上述資訊，用1~2句日常訊息主動開啟話題。"
                    await send_proactive(p, "主動日常問候")
                    last_active_time[ch_id] = now_utc
                    next_proactive_delay[ch_id] = random.randint(18000, 32400)
                except: pass

@bot.event
async def on_ready():
    print(f"✨ 雲端機器人已上線：{bot.user}")
    for cid, prefix, lst in [(MEMORY_CHANNEL_ID, "🧠 ", learned_memories), (NOTE_CHANNEL_ID, "📝 ", saved_notes), (EXPENSE_CHANNEL_ID or NOTE_CHANNEL_ID, "💰 ", expense_records), (PERIOD_CHANNEL_ID or MEMORY_CHANNEL_ID, "🩸 ", period_records), (EVENT_CHANNEL_ID or NOTE_CHANNEL_ID, "📅 ", event_records)]:
        if ch := bot.get_channel(cid):
            items = [m.content[2:] async for m in ch.history(limit=200) if m.content.startswith(prefix)]
            lst.extend(reversed(items))
    bot.loop.create_task(proactive_loop())

@bot.event
async def on_message(message):
    sys_chs = {NOTE_CHANNEL_ID, MEMORY_CHANNEL_ID, EXPENSE_CHANNEL_ID, PERIOD_CHANNEL_ID, EVENT_CHANNEL_ID} - {0}
    if message.author == bot.user or message.channel.id in sys_chs: return

    ch_id, ch_name = message.channel.id, getattr(message.channel, "name", "")
    is_pocket = "口袋聊天" in ch_name
    if is_pocket: proactive_channels.add(ch_id)
    last_active_time[ch_id] = datetime.now(timezone.utc)

    if isinstance(message.channel, discord.Thread) and "設定" in ch_name:
        if message.content.strip():
            channel_worlds.setdefault(message.channel.parent_id, []).append(message.content.strip())
            await message.add_reaction("📌")
        return

    cmd = message.content.strip()
    if cmd in ["!主動", "！主動"]:
        proactive_channels.add(ch_id)
        next_proactive_delay[ch_id] = random.randint(14400, 28800)
        await message.add_reaction("⏰")
        try: await message.pin()
        except: pass
        return await message.channel.send("知道了，有空的時候我會自己留意時間找妳的。")

    if cmd in ["!取消主動", "！取消主動"]:
        proactive_channels.discard(ch_id)
        await message.add_reaction("🔕")
        return await message.channel.send("行，那我就不主動打擾妳了。")

    if cmd in ["!默讀", "！默讀"]:
        silent_read_channels.add(ch_id); muted_channels.discard(ch_id)
        await message.add_reaction("👀")
        try: await message.pin()
        except: pass
        return

    if cmd in ["!安靜", "！安靜"]:
        muted_channels.add(ch_id); silent_read_channels.discard(ch_id)
        await message.add_reaction("🤐")
        return await message.channel.send("知道了，這個頻道我先保持安靜，有事再叫我。" if is_pocket else "*昆微不可察地點了點頭，合上手中的資料。*\n「知道了，這個頻道我先保持安靜，需要我時再叫我。」")

    if cmd in ["!說話", "！說話"]:
        muted_channels.discard(ch_id); silent_read_channels.discard(ch_id)
        await message.add_reaction("💬")
        return await message.channel.send("怎麼，終於需要我的意見了？" if is_pocket else "*昆抬起水藍色的眼眸看向妳，指尖輕敲著桌面。*\n「怎麼，終於需要我的意見了？」")

    if ch_id not in silent_read_channels and ch_id not in channel_worlds:
        try:
            if any(p.content.strip() in ["!默讀", "！默讀"] for p in await message.channel.pins()): silent_read_channels.add(ch_id)
        except: pass

    if ch_id in muted_channels and bot.user not in message.mentions: return

    if ch_id in silent_read_channels:
        try:
            parts = [types.Part.from_text(text=f"提煉重點並呼叫 learn_about_user 記住：{cmd}")] if cmd else []
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
            if parts:
                await client.aio.models.generate_content(model="gemini-3.5-flash-lite", contents=[types.Content(role="user", parts=parts)], config=types.GenerateContentConfig(tools=TOOLS, safety_settings=SAFETY, temperature=0.3))
                await message.add_reaction("👀")
        except: pass
        return

    if cmd.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
        if "設定" in cmd[:4]: channel_worlds[ch_id] = [cmd[4:].strip()]
        else: channel_worlds.setdefault(ch_id, []).append(cmd[4:].strip())
        await message.add_reaction("📌")
        try: await message.pin()
        except: pass
        return

    if ch_id not in channel_worlds:
        channel_worlds[ch_id] = []
        try:
            for p in reversed(await message.channel.pins()):
                if p.content.startswith(("!設定 ", "!設定\n", "！設定 ", "！設定\n", "!追加 ", "!追加\n", "！追加 ", "！追加\n")):
                    channel_worlds[ch_id].append(p.content[4:].strip())
        except: pass

    async with message.channel.typing():
        try:
            history = channel_histories.setdefault(ch_id, [])
            curr_parts = [types.Part.from_text(text=cmd)] if cmd else []
            hist_parts = [types.Part.from_text(text=cmd)] if cmd else []
            for att in message.attachments:
                if att.content_type and att.content_type.startswith("image/"):
                    curr_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
                    hist_parts.append(types.Part.from_text(text="[圖片]"))
            if not curr_parts: return
            if not cmd: curr_parts.insert(0, types.Part.from_text(text="傳送了一張圖片給你看"))

            _, t_str = get_tw_time_info()
            mem_ctx = "\n".join([f"- {m}" for m in learned_memories]) or "（無）"
            if is_pocket:
                full_prompt = f"{CHAT_PROMPT}\n\n【時間】{t_str}\n【經期】\n{get_period_info()}\n【活動】\n{get_upcoming_events()}\n【記憶】\n{mem_ctx}"
            else:
                w_list = channel_worlds.get(ch_id) or (channel_worlds.get(message.channel.parent_id, []) if isinstance(message.channel, discord.Thread) else [])
                w_ctx = "\n".join([f"- {w}" for w in w_list]) or "（依循《神之塔》原作世界觀）"
                full_prompt = f"{ROLEPLAY_PROMPT}\n\n【時間】{t_str}\n【世界觀】\n{w_ctx}\n【記憶】\n{mem_ctx}"

            res = await call_gemini(history + [types.Content(role="user", parts=curr_parts)], full_prompt)
            history.append(types.Content(role="user", parts=hist_parts))
            if res and res.text:
                history.append(types.Content(role="model", parts=[types.Part.from_text(text=res.text)]))
                await message.channel.send(res.text[:2000])
            while len(history) > 20: history.pop(0)
        except Exception as e:
            print(f"❌ 錯誤：{e}")
            await message.channel.send(f"系統出了一點狀況。（`{str(e)[:1500]}`）")

bot.run(DISCORD_TOKEN)
