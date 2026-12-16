"""SKO configuration. All views are private to the initiating user."""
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

    def set_delay(self, guild_id, raw):
        try:
            seconds = Decimal(raw.strip())
            if not seconds.is_finite() or not Decimal("0.1") <= seconds <= 60 or seconds.as_tuple().exponent < -3:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError("0.1~60초 사이의 숫자를 소수점 셋째 자리까지 입력해 줘. 예) 0.5") from None
        with closing(self.database()) as db, db:
            db.execute("INSERT OR REPLACE INTO sko_delivery VALUES (?,?)", (guild_id, int(seconds * 1000)))

    def users(self, section):
        with closing(self.database()) as db:
            return [r[0] for r in db.execute(f"SELECT user_id FROM {TABLES[section]} ORDER BY user_id")]

    def change(self, section, ids, add):
        table = TABLES[section]
        sql = f"INSERT OR IGNORE INTO {table}(user_id) VALUES (?)" if add else f"DELETE FROM {table} WHERE user_id=?"
        with closing(self.database()) as db, db:
            db.executemany(sql, [(uid,) for uid in ids])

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
            default=str(view.settings.delay(view.guild_id)), max_length=8)
        self.add_item(self.seconds)

    async def on_submit(self, i):
        if not await self.panel.check(i, INTERVAL):
            return
        try:
            self.panel.settings.set_delay(i.guild.id, self.seconds.value)
        except ValueError as exc:
            await i.response.send_message(str(exc), ephemeral=True)
            return
        await self.panel.render(i, INTERVAL, "발송 간격을 저장했어.")


class Panel(discord.ui.View):
    def __init__(self, settings, i):
        super().__init__(timeout=900)
        self.settings = settings
        self.user_id, self.guild_id = i.user.id, i.guild.id
        self.page = 0
        self.section = settings.sections(i)[0]

    async def check(self, i, section):
        if (not self.is_finished() and i.user.id == self.user_id and i.guild_id == self.guild_id
                and self.settings.allowed(i, section)):
            return True
        await i.response.send_message("설정 권한이 없거나 패널이 만료됐어.", ephemeral=True)
        return False

    async def interaction_check(self, i):
        return await self.check(i, self.section)

    def control(self, item, callback):
        item.callback = callback
        self.add_item(item)

    async def render(self, i, section, note=""):
        embed = self.build(i, section, note)
        await i.response.edit_message(embed=embed, view=self, allowed_mentions=QUIET)

    def build(self, i, section, note=""):
        self.clear_items()
        self.section = section
        tabs = discord.ui.Select(row=0, options=[
            discord.SelectOption(label=s, default=s == section) for s in self.settings.sections(i)])
        async def navigate(event):
            target = tabs.values[0]
            if await self.check(event, target):
                self.page = 0
                await self.render(event, target)
        self.control(tabs, navigate)
        embed = discord.Embed(title=f"SKO 설정 · {section}", colour=0x4564D9)
        if section in TABLES:
            self.roster(i, embed, section)
        elif section == INTERVAL:
            delay = self.settings.delay(i.guild.id)
            embed.description = f"현재 **{delay:g}초** · 이 서버에만 적용\n한 명에게 DM을 시도한 뒤 다음 발송까지 기다리는 시간이야. Discord 요청 제한에 따라 더 길어질 수 있어."
            async def edit(event):
                await event.response.send_modal(DelayForm(self))
            self.control(discord.ui.Button(label="간격 변경", style=discord.ButtonStyle.primary), edit)
        elif section == LOGS:
            service = self.settings.bot.member_log_service
            channels = service.settings(i.guild.id)
            embed.description = "\n".join(f"{name} · " + (f"<#{uid}>" if uid else "미설정")
                for name, uid in zip(("입장", "퇴장"), channels))
            async def connect(event):
                await event.response.defer()
                try:
                    await service.create_channels(event.guild)
                except (ValueError, discord.HTTPException) as exc:
                    await event.followup.send(str(exc)[:500], ephemeral=True, allowed_mentions=QUIET)
                    return
                await event.edit_original_response(embed=self.build(event, LOGS, "로그 채널 연결 완료"), view=self)
            self.control(discord.ui.Button(label="로그 채널 생성·연결"), connect)
        else:
            with closing(self.settings.database()) as db:
                row = db.execute("SELECT saved FROM raid_backups WHERE guild_id=?", (i.guild.id,)).fetchone()
                log = db.execute("SELECT log_channel FROM raid_config WHERE guild_id=?", (i.guild.id,)).fetchone()
            state = f"활성 · 마지막 저장 <t:{int(row[0])}:F>" if row else "미설정 · /저장으로 활성화"
            channel = f"<#{log[0]}>" if log and log[0] else "미설정"
            embed.description = f"{state}\n기록방 · {channel}\n10초 이내 채널·역할 삭제 3개 또는 역할 제거 대상 5명\n백업 /저장 · 복구 /세팅 · 정지 해제 /해결"
        embed.set_footer(text=note or "선택 즉시 저장 · 15분간 사용하지 않으면 종료")
        return embed

    def roster(self, i, embed, section):
        ids = self.settings.users(section)
        self.page = max(0, min(self.page, (len(ids)-1)//15))
        current = ids[self.page*15:self.page*15+15]
        purpose = ("등록한 사람만 /공지 DM을 보낼 수 있어. 봇 소유자도 본인을 등록해야 해. 기존 테러방지 관리자 권한도 함께 적용돼."
                   if section == "관리자" else "등록한 사람은 공지 DM을 받지 않아.")
        embed.description = f"**모든 서버 공통 · {len(ids)}명**\n{purpose}\n\n" + ("\n".join(f"<@{uid}> · {uid}" for uid in current) or "등록된 사람이 없어.")
        picker = discord.ui.UserSelect(placeholder="추가할 사람 선택", max_values=25, row=1)
        async def add(event):
            if not await self.check(event, section):
                return
            if any(user.bot for user in picker.values):
                await event.response.send_message("봇은 등록할 수 없어.", ephemeral=True)
                return
            self.settings.change(section, [u.id for u in picker.values], True)
            await self.render(event, section, "선택한 사람을 명단에 반영했어.")
        self.control(picker, add)
        if current:
            options = []
            for uid in current:
                user = i.guild.get_member(uid) or self.settings.bot.get_user(uid)
                options.append(discord.SelectOption(label=user.display_name if user else str(uid),
                    description=str(uid), value=str(uid)))
            remove_menu = discord.ui.Select(placeholder="명단에서 해제할 사람 선택", options=options,
                                             max_values=len(current), row=2)
            async def remove(event):
                if await self.check(event, section):
                    self.settings.change(section, [int(x) for x in remove_menu.values], False)
                    await self.render(event, section, "선택한 사람을 해제했어.")
            self.control(remove_menu, remove)
        if len(ids) > 15:
            for step, label in [(-1, "이전"), (1, "다음")]:
                async def turn(event, delta=step):
                    self.page += delta
                    await self.render(event, section)
                self.control(discord.ui.Button(label=label, row=3,
                    disabled=not 0 <= (self.page+step)*15 < len(ids)), turn)


def install(bot, database):
    settings = Settings(bot, database)

    @bot.tree.command(name="설정패널", description="SKO 관리자와 공지 DM, 서버 로그 설정을 확인합니다.")
    @app_commands.guild_only()
    async def open_settings(interaction: discord.Interaction):
        if not settings.sections(interaction):
            await interaction.response.send_message("패널을 열 권한이 없어.", ephemeral=True)
            return
        view = Panel(settings, interaction)
        await interaction.response.send_message(embed=view.build(interaction, view.section),
            view=view, ephemeral=True, allowed_mentions=QUIET)

    return settings
