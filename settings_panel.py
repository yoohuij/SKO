"""SKO configuration. All views are private to the initiating user."""
import asyncio
from contextlib import closing
from decimal import Decimal, InvalidOperation

import discord
from discord import app_commands

TABLES = {"관리자": "global_administrators", "DM 수신 예외": "global_exemptions"}
INTERVAL = "DM 발송 간격"
LOGS = "입퇴장 로그"
RAID = "테러방지"
QUIET = discord.AllowedMentions.none()


class Settings:
    def __init__(self, bot, database):
        self.bot, self.database = bot, database
        with closing(database()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS sko_delivery(
                guild_id INTEGER PRIMARY KEY,
                delay_ms INTEGER NOT NULL CHECK(delay_ms BETWEEN 100 AND 60000))""")

    def delay(self, guild_id):
        with closing(self.database()) as db:
            row = db.execute("SELECT delay_ms FROM sko_delivery WHERE guild_id=?", (guild_id,)).fetchone()
        return row[0] / 1000 if row else 0.1

    def parse_delay(self, raw):
        try:
            seconds = Decimal(raw.strip())
            if not seconds.is_finite() or not Decimal("0.1") <= seconds <= 60 or seconds.as_tuple().exponent < -3:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError("0.1~60초 사이의 숫자를 소수점 셋째 자리까지 입력해 줘. 예) 0.5") from None
        return int(seconds * 1000)

    def set_delay(self, guild_id, raw):
        with closing(self.database()) as db, db:
            db.execute("INSERT OR REPLACE INTO sko_delivery VALUES (?,?)", (guild_id, self.parse_delay(raw)))

    def users(self, section):
        with closing(self.database()) as db:
            return [r[0] for r in db.execute(f"SELECT user_id FROM {TABLES[section]} ORDER BY user_id")]

    def save(self, i, base, draft):
        changed = [k for k in draft if draft[k] != base[k]]
        with closing(self.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for key in changed:
                if not self.allowed(i, key):
                    raise ValueError("변경 권한이 없습니다.")
                if key == INTERVAL:
                    row = db.execute("SELECT delay_ms FROM sko_delivery WHERE guild_id=?", (i.guild.id,)).fetchone()
                    if (row[0] if row else 100) != base[key]:
                        raise ValueError("발송 간격이 바뀌었습니다. 패널을 다시 열어 주세요.")
                    db.execute("INSERT OR REPLACE INTO sko_delivery VALUES (?,?)", (i.guild.id, draft[key]))
                else:
                    table = TABLES[key]
                    current = {r[0] for r in db.execute(f"SELECT user_id FROM {table}")}
                    if current != base[key]:
                        raise ValueError("명단이 바뀌었습니다. 패널을 다시 열어 주세요.")
                    db.executemany(f"DELETE FROM {table} WHERE user_id=?", [(n,) for n in current - draft[key]])
                    db.executemany(f"INSERT INTO {table} VALUES (?)", [(n,) for n in draft[key] - current])
        return len(changed)

    def allowed(self, i, section):
        if not i.guild or self.bot.antiraid_feature.blocked(i.user.id):
            return False
        if i.user.id == self.bot.application_owner_id:
            return True
        if section in TABLES:
            return False
        if i.user.id == i.guild.owner_id:
            return True
        return section == INTERVAL and self.bot.antiraid_feature.registered(i.user.id)

    def sections(self, i):
        return [s for s in (*TABLES, INTERVAL, LOGS, RAID) if self.allowed(i, s)]


class DelayForm(discord.ui.Modal, title="DM 발송 간격"):
    def __init__(self, view):
        super().__init__(timeout=300)
        self.panel = view
        self.seconds = discord.ui.TextInput(label="한 명에게 발송 후 대기할 초 (0.1~60)",
            default=str(view.draft[INTERVAL] / 1000), max_length=8)
        self.add_item(self.seconds)

    async def on_submit(self, i):
        if not await self.panel.check(i, INTERVAL):
            return
        try:
            value = self.panel.settings.parse_delay(self.seconds.value)
        except ValueError as exc:
            await i.response.send_message(str(exc), ephemeral=True)
            return
        async with self.panel.lock:
            if await self.panel.check(i, INTERVAL):
                self.panel.draft[INTERVAL] = value
                self.panel.section = INTERVAL
                await self.panel.redraw(i)


class Panel(discord.ui.LayoutView):
    def __init__(self, settings, i):
        super().__init__(timeout=900)
        self.settings, self.guild = settings, i.guild
        self.user_id, self.guild_id = i.user.id, i.guild.id
        self.options = settings.sections(i)
        self.base = {k: set(settings.users(k)) for k in TABLES if k in self.options}
        self.base[INTERVAL] = round(settings.delay(i.guild.id) * 1000)
        self.draft = {k: v.copy() if isinstance(v, set) else v for k, v in self.base.items()}
        self.section, self.message = None, None
        self.page = self.version = 0
        self.lock = asyncio.Lock()
        self.build()

    async def check(self, i, section):
        if (not self.is_finished() and i.user.id == self.user_id and i.guild_id == self.guild_id
                and self.settings.allowed(i, section or INTERVAL)):
            return True
        await i.response.send_message("패널 권한이 없거나 이미 종료되었습니다.", ephemeral=True)
        return False

    async def interaction_check(self, i):
        return await self.check(i, self.section)

    def bind(self, item, callback):
        version = self.version
        async def run(i):
            async with self.lock:
                if not await self.check(i, self.section):
                    return
                if version != self.version:
                    await i.response.send_message("화면이 변경됐습니다. 다시 선택해 주세요.", ephemeral=True)
                    return
                await callback(i)
        item.callback = run
        return item

    def button(self, label, callback, **kwargs):
        return self.bind(discord.ui.Button(label=label, **kwargs), callback)

    async def redraw(self, i, note=""):
        self.build(note)
        await i.response.edit_message(view=self, allowed_mentions=QUIET)

    def build(self, note="", *, closed=False):
        self.version += 1
        self.clear_items()
        box = discord.ui.Container(accent_colour=discord.Colour.blurple())
        self.add_item(box)
        show = lambda text: box.add_item(discord.ui.TextDisplay(text))
        show("## SKO 설정")
        if closed:
            show(note)
            return
        section = self.section
        menu = discord.ui.Select(placeholder="선택하세요", options=[
            discord.SelectOption(label=k, default=k == section) for k in self.options])
        async def navigate(i):
            if await self.check(i, menu.values[0]):
                self.section, self.page = menu.values[0], 0
                await self.redraw(i)
        box.add_item(discord.ui.ActionRow(self.bind(menu, navigate)))
        dirty = {k for k in self.draft if self.draft[k] != self.base[k]}
        if section is None:
            show("변경할 설정을 선택해 주세요.")
        elif section in TABLES:
            show(f"**{section} · 봇 전체 공통{' · 변경 예정' if section in dirty else ''}**")
            if section == "관리자":
                show("등록한 사람은 공지 DM, 탐아, 밴, 추방 및 테러방지 관리 기능을 사용할 수 있습니다.")
            self.roster(box, section)
        elif section == INTERVAL:
            async def edit(i):
                await i.response.send_modal(DelayForm(self))
            show("**DM 발송 간격 · 이 서버**")
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(
                f"{self.draft[INTERVAL]/1000:g}초 · 0.1~60초"), accessory=self.button("수정", edit)))
        elif section == LOGS:
            service = self.settings.bot.member_log_service
            show("**입퇴장 로그**")
            for name, uid in zip(("입장", "퇴장"), service.settings(self.guild_id)):
                show(f"{name} · " + (f"<#{uid}>" if uid else "미설정"))
            async def connect(i):
                await i.response.defer()
                try:
                    await service.create_channels(i.guild)
                except (ValueError, discord.HTTPException) as exc:
                    await i.followup.send(str(exc)[:500], ephemeral=True, allowed_mentions=QUIET)
                    return
                self.build("로그 채널 연결 완료")
                await i.edit_original_response(view=self, allowed_mentions=QUIET)
            box.add_item(discord.ui.ActionRow(self.button("로그 채널 생성·연결 (즉시 실행)", connect)))
        elif section == RAID:
            with closing(self.settings.database()) as db:
                row = db.execute("SELECT saved FROM raid_backups WHERE guild_id=?", (self.guild_id,)).fetchone()
                log = db.execute("SELECT log_channel FROM raid_config WHERE guild_id=?", (self.guild_id,)).fetchone()
            show("**테러방지 마지막 저장 시점**\n" + (f"<t:{int(row[0])}:F>" if row else "없음"))
            show("기록방 · " + (f"<#{log[0]}>" if log and log[0] else "미설정"))
            show("10초 내 채널·역할 삭제 3개 또는 역할 제거 대상 5명\n백업 실행 /저장 · 복구 /세팅 · 정지 해제 /해결")
        if note:
            show(note)
        show(f"변경 예정 {len(dirty)}개 · 적용 시 모든 페이지의 변경을 저장합니다.\n취소하거나 15분 동안 조작하지 않으면 임시 변경을 버립니다.")
        box.add_item(discord.ui.ActionRow(self.button("취소", self.cancel),
            self.button("적용", self.apply, style=discord.ButtonStyle.primary, disabled=not dirty)))

    def roster(self, box, key):
        ids = sorted(self.draft[key])
        pages = max(1, (len(ids)+5)//6)
        self.page = max(0, min(self.page, pages-1))
        start = 6*self.page
        for n, uid in enumerate(ids[start:start+6], start+1):
            user = self.guild.get_member(uid) or self.settings.bot.get_user(uid)
            name = discord.utils.escape_markdown(user.display_name) if user else str(uid)
            async def remove(i, target=uid):
                self.draft[key].discard(target)
                await self.redraw(i)
            box.add_item(discord.ui.Section(discord.ui.TextDisplay(f"{n}. <@{uid}> · {name}"),
                                           accessory=self.button("✕", remove)))
        if not ids:
            box.add_item(discord.ui.TextDisplay("없음"))
        async def previous(i):
            self.page -= 1
            await self.redraw(i)
        async def following(i):
            self.page += 1
            await self.redraw(i)
        box.add_item(discord.ui.ActionRow(self.button("◀ 이전", previous, disabled=self.page == 0),
            self.button(f"{self.page+1}/{pages}", previous, disabled=True),
            self.button("다음 ▶", following, disabled=self.page+1 == pages)))
        picker = discord.ui.UserSelect(placeholder=f"추가할 {key} 선택", max_values=25)
        async def add(i):
            if any(u.bot for u in picker.values):
                await i.response.send_message("봇 계정은 등록할 수 없습니다.", ephemeral=True)
                return
            self.draft[key].update(u.id for u in picker.values)
            await self.redraw(i)
        box.add_item(discord.ui.ActionRow(self.bind(picker, add)))

    async def finish(self, i, text):
        self.build(text, closed=True)
        self.stop()
        await i.response.edit_message(view=self, allowed_mentions=QUIET)

    async def cancel(self, i):
        await self.finish(i, "취소했습니다. 기존 설정을 유지합니다.")

    async def apply(self, i):
        try:
            count = self.settings.save(i, self.base, self.draft)
        except ValueError as exc:
            return await self.redraw(i, str(exc))
        await self.finish(i, f"설정 {count}개를 적용했습니다.")

    async def on_timeout(self):
        async with self.lock:
            self.build("시간이 만료되어 임시 변경을 취소했습니다. /설정패널로 다시 열어 주세요.", closed=True)
            if self.message:
                try:
                    await self.message.edit(view=self, allowed_mentions=QUIET)
                except discord.HTTPException:
                    pass


def install(bot, database):
    settings = Settings(bot, database)

    @bot.tree.command(name="설정패널", description="SKO 관리자와 공지 DM, 서버 로그 설정을 확인합니다.")
    @app_commands.guild_only()
    async def open_settings(interaction: discord.Interaction):
        if not settings.sections(interaction):
            await interaction.response.send_message("패널을 열 권한이 없어.", ephemeral=True)
            return
        view = Panel(settings, interaction)
        await interaction.response.defer(ephemeral=True)
        view.message = await interaction.followup.send(view=view, ephemeral=True, wait=True, allowed_mentions=QUIET)

    return settings
