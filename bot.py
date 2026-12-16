import asyncio
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands
from dotenv import load_dotenv

import moderation
import settings_panel
import antiraid
import member_logs

ROOT = Path(__file__).resolve().parent
DATABASE_PATH = ROOT / "sko.sqlite3"
NOTICE_CONTENT_LIMIT = 1800
NOTICE_RESULT_LIMIT = 900
NOTICE_RETRY_COUNT = 5


def database():
    return sqlite3.connect(DATABASE_PATH, timeout=10)


def initialize():
    with closing(database()) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS global_exemptions (user_id INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS global_administrators (user_id INTEGER PRIMARY KEY);
        """)


def get_notice_exemptions(guild_id: int) -> set[int]:
    with closing(database()) as connection:
        rows = connection.execute(
            "SELECT user_id FROM global_exemptions ORDER BY user_id"
        ).fetchall()
    ids = {row[0] for row in rows}
    return ids


def set_notice_exemption(guild_id: int, user_id: int, is_exempt: bool) -> None:
    with closing(database()) as connection, connection:
        if is_exempt:
            connection.execute(
                "INSERT OR IGNORE INTO global_exemptions (user_id) VALUES (?)",
                (user_id,),
            )
        else:
            connection.execute(
                "DELETE FROM global_exemptions WHERE user_id = ?",
                (user_id,),
            )


def is_bot_administrator(guild_id: int, user_id: int) -> bool:
    if is_suspended(user_id):
        return False
    with closing(database()) as connection:
        row = connection.execute(
            "SELECT 1 FROM global_administrators WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return row is not None


def set_bot_administrator(guild_id: int, user_id: int, is_administrator: bool) -> None:
    with closing(database()) as connection, connection:
        if is_administrator:
            connection.execute(
                "INSERT OR IGNORE INTO global_administrators (user_id) VALUES (?)",
                (user_id,),
            )
        else:
            connection.execute(
                "DELETE FROM global_administrators WHERE user_id = ?",
                (user_id,),
            )


def get_bot_administrator_ids(guild_id: int) -> list[int]:
    with closing(database()) as connection:
        rows = connection.execute(
            "SELECT user_id FROM global_administrators ORDER BY user_id",
        ).fetchall()
    return [row[0] for row in rows]


def is_suspended(user_id: int) -> bool:
    feature = globals().get("antiraid_feature")
    return feature is not None and feature.blocked(user_id)


def can_use_notice_admin(interaction: discord.Interaction) -> bool:
    return interaction.guild is not None and is_bot_administrator(interaction.guild.id, interaction.user.id)


def is_owner(interaction: discord.Interaction) -> bool:
    return (
        interaction.guild is not None
        and (
            interaction.user.id == bot.application_owner_id
            or interaction.user.id == interaction.guild.owner_id
        )
    )


def make_mention_pages(members: list[discord.Member]) -> list[str]:
    if not members:
        return ["없음"]

    pages: list[str] = []
    mentions: list[str] = []
    size = 0
    for member in members:
        mention = member.mention
        if mentions and size + len(mention) + 1 > NOTICE_RESULT_LIMIT:
            pages.append(" ".join(mentions))
            mentions, size = [], 0
        mentions.append(mention)
        size += len(mention) + 1
    if mentions:
        pages.append(" ".join(mentions))
    return pages


async def send_direct_notice(member: discord.Member, notice: str, interaction: discord.Interaction) -> bool | None:
    for attempt in range(NOTICE_RETRY_COUNT):
        if not can_use_notice_admin(interaction):
            raise PermissionError("공지 관리자 권한이 해제되었습니다.")
        if member.id in get_notice_exemptions(member.guild.id):
            return None
        try:
            await member.send(
                notice,

                allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
            )
            return True
        except (discord.Forbidden, discord.NotFound):

            return False
        except discord.HTTPException as error:
            status = getattr(error, "status", None)


            should_retry = status == 429 or (isinstance(status, int) and status >= 500)
            if not should_retry or attempt == NOTICE_RETRY_COUNT - 1:
                return False
            await asyncio.sleep(2 ** attempt)
    return False

class SKOBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.invites = True
        intents.moderation = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.application_owner_id: int | None = None

    async def setup_hook(self) -> None:
        app_info = await self.application_info()
        self.application_owner_id = app_info.owner.id
        antiraid_feature.restore_views()

        await self.tree.sync()


bot = SKOBot()
admin_group = app_commands.Group(name="관리자", description="공지용 봇 관리자 권한을 관리합니다.")


class NoticeModal(discord.ui.Modal, title="공지 작성"):
    content = discord.ui.TextInput(
        label="내용", style=discord.TextStyle.paragraph,
        placeholder="DM으로 보낼 공지 내용을 입력해 주세요.",
        required=True, max_length=NOTICE_CONTENT_LIMIT,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not self.content.value.strip():
            await interaction.response.send_message("공지 내용을 입력해 주세요.", ephemeral=True)
            return
        await send_notice(interaction, self.content.value)


@bot.tree.command(name="공지", description="내용 입력창을 열어 공지 DM을 작성합니다.")
@app_commands.guild_only()
async def open_notice(interaction: discord.Interaction) -> None:
    if not can_use_notice_admin(interaction):
        await interaction.response.send_message("SKO 관리자로 등록된 사람만 DM을 보낼 수 있습니다.", ephemeral=True)
        return
    await interaction.response.send_modal(NoticeModal())


async def send_notice(interaction: discord.Interaction, 내용: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if not can_use_notice_admin(interaction):
        await interaction.response.send_message("SKO 관리자로 등록된 사람만 DM을 보낼 수 있습니다.", ephemeral=True)
        return
    if len(내용) > NOTICE_CONTENT_LIMIT:
        await interaction.response.send_message(
            f"공지 내용은 {NOTICE_CONTENT_LIMIT}자 이하로 입력해 주세요.", ephemeral=True
        )
        return

    guild_id = interaction.guild.id
    if guild_id in active_notices:
        await interaction.response.send_message("이미 공지를 발송 중입니다.", ephemeral=True)
        return
    active_notices.add(guild_id)
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await deliver_notice(interaction, 내용)
    finally:
        active_notices.discard(guild_id)


async def notice_result(interaction, embed):
    if not interaction.is_expired():
        try:
            await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return
        except discord.NotFound:
            pass
    if can_use_notice_admin(interaction):
        try:
            await interaction.user.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            print("공지 결과 전달 실패")


async def deliver_notice(interaction, 내용):
    stopped = False
    sent_count = 0
    failed_members: list[discord.Member] = []
    total_members = 0
    exempt_count = 0


    excluded = get_notice_exemptions(interaction.guild.id)
    async for member in interaction.guild.fetch_members(limit=None):
        if member.bot:
            continue
        if member.id in excluded:
            exempt_count += 1
            continue
        if total_members:
            await asyncio.sleep(settings.delay(interaction.guild.id))
        notice = f"# [SKO 공지]\n\n{내용}\n\n-# 공지 DM입니다 {member.mention}"
        try:
            result = await send_direct_notice(member, notice, interaction)
        except PermissionError:
            stopped = True
            break
        total_members += 1
        if result is None:
            total_members -= 1
            exempt_count += 1
        elif result:
            sent_count += 1
        else:
            failed_members.append(member)


    failed_count = len(failed_members)
    mention_pages = make_mention_pages(failed_members)
    for page_number, mention_page in enumerate(mention_pages, start=1):
        embed = discord.Embed(title="관리자 권한 해제로 발송 중단" if stopped else "공지 DM 전송 결과", colour=discord.Colour.green())
        embed.add_field(name="전체 인원", value=f"{total_members}명", inline=True)
        embed.add_field(name="성공 인원", value=f"{sent_count}명", inline=True)
        embed.add_field(name="실패 인원", value=f"{failed_count}명", inline=True)
        embed.add_field(name="공지 예외 인원", value=f"{exempt_count}명", inline=True)
        embed.add_field(name="실패 인원 멘션", value=mention_page, inline=False)
        if len(mention_pages) > 1:
            embed.set_footer(text=f"실패 목록 {page_number}/{len(mention_pages)}")
        await notice_result(interaction, embed)


async def exception_permission(interaction: discord.Interaction) -> bool:
    if interaction.user.id == bot.application_owner_id:
        return True
    await interaction.response.send_message("봇 소유자만 전체 예외 명단을 관리할 수 있습니다.", ephemeral=True)
    return False


@bot.tree.command(name="예외설정", description="봇 전체 예외 인원을 추가하거나 제거합니다.")
@app_commands.describe(동작="추가 또는 제거를 선택하세요", 유저="예외를 설정할 사용자")
@app_commands.choices(동작=[
    app_commands.Choice(name="추가", value="add"),
    app_commands.Choice(name="제거", value="remove"),
])
async def set_global_exception(
    interaction: discord.Interaction, 동작: app_commands.Choice[str], 유저: discord.User
) -> None:
    if not await exception_permission(interaction):
        return
    adding = 동작.value == "add"
    set_notice_exemption(0, 유저.id, adding)
    result = "예외에 추가했습니다" if adding else "예외에서 제거했습니다"
    await interaction.response.send_message(
        f"{유저.mention}님을 봇 전체 {result}.",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="예외목록", description="봇 전체 예외 명단을 나에게만 표시합니다.")
async def list_global_exceptions(interaction: discord.Interaction) -> None:
    if not await exception_permission(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    ids = sorted(get_notice_exemptions(0))
    for offset in range(0, max(1, len(ids)), 20):
        page = "\n".join(f"• <@{uid}>" for uid in ids[offset:offset + 20]) or "등록된 예외 인원이 없습니다."
        embed = discord.Embed(title="봇 전체 예외 명단", description=page, colour=discord.Colour.blurple())
        embed.set_footer(text=f"총 {len(ids)}명 · {offset // 20 + 1}페이지")
        await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@admin_group.command(name="부여", description="유저에게 공지용 봇 관리자 권한을 부여합니다.")
@app_commands.describe(유저="공지 봇 관리자로 지정할 유저")
async def grant_bot_administrator(interaction: discord.Interaction, 유저: discord.User) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if interaction.user.id != bot.application_owner_id:
        await interaction.response.send_message("봇 소유자만 통합 관리자 권한을 부여할 수 있습니다.", ephemeral=True)
        return
    if 유저.bot:
        await interaction.response.send_message("봇 계정에는 권한을 부여할 수 없습니다.", ephemeral=True)
        return
    set_bot_administrator(interaction.guild.id, 유저.id, True)
    await interaction.response.send_message(
        f"{discord.utils.escape_mentions(유저.display_name)}님에게 모든 서버에서 적용되는 공지 봇 관리자 권한을 부여했습니다.",
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@admin_group.command(name="해제", description="유저의 공지용 봇 관리자 권한을 해제합니다.")
@app_commands.describe(유저="공지 봇 관리자 권한을 해제할 유저")
async def revoke_bot_administrator(interaction: discord.Interaction, 유저: discord.User) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if interaction.user.id != bot.application_owner_id:
        await interaction.response.send_message("봇 소유자만 통합 관리자 권한을 해제할 수 있습니다.", ephemeral=True)
        return
    set_bot_administrator(interaction.guild.id, 유저.id, False)
    await interaction.response.send_message(
        f"{discord.utils.escape_mentions(유저.display_name)}님의 모든 서버 공통 공지 봇 관리자 권한을 해제했습니다.",
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )


@admin_group.command(name="목록", description="공지용 봇 관리자 목록을 확인합니다.")
async def list_bot_administrators(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("서버에서만 사용할 수 있습니다.", ephemeral=True)
        return
    if interaction.user.id != bot.application_owner_id:
        await interaction.response.send_message("봇 소유자만 통합 관리자 목록을 확인할 수 있습니다.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    ids = get_bot_administrator_ids(interaction.guild.id)
    for offset in range(0, max(1, len(ids)), 20):
        entries = [f"• <@{uid}>" for uid in ids[offset:offset + 20]]
        embed = discord.Embed(
            title="봇 통합 공지 관리자 목록",
            description="\n".join(entries) if entries else "등록된 관리자가 없습니다.",
            colour=discord.Colour.blurple(),
        )
        embed.set_footer(text=f"총 {len(ids)}명 · {offset // 20 + 1}페이지 · 모든 서버에 공통 적용")
        await interaction.followup.send(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@bot.event
async def on_guild_role_update(before, after):
    await antiraid_feature.role_changed(after)


@bot.event
async def on_member_update(before, after):
    await antiraid_feature.enforce(after)


@bot.event
async def on_member_join(member):
    await antiraid_feature.enforce(member)


@bot.event
async def on_ready():
    print(f"SKO 로그인 완료: {bot.user}")


active_notices = set()
initialize()
bot.tree.add_command(admin_group)
antiraid_feature = antiraid.install(bot, database, is_owner)
member_logs.install(bot, database, is_owner)
settings = settings_panel.install(bot, database)
moderation.install(bot, can_use_notice_admin)


if __name__ == "__main__":
    load_dotenv(ROOT / ".env")
    token = os.getenv("SKO_TOKEN", "").strip()
    if not token:
        raise SystemExit("환경변수 또는 .env에 SKO_TOKEN을 설정하세요.")
    bot.run(token)
