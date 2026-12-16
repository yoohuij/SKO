"""Server moderation for registered SKO managers."""
from datetime import timedelta, timezone
import discord
from discord import app_commands

UNITS = {"초": 1, "분": 60, "시간": 3600, "일": 86400}
PERMISSIONS = {"탐아": "moderate_members", "밴": "ban_members", "추방": "kick_members"}


KST = timezone(timedelta(hours=9))


def punishment_embed(mention, when, timeout_seconds=None):
    timeout = timeout_seconds is not None
    message = "잠시 휴식하러 떠났습니다." if timeout else "세상을 떠났습니다."
    lines = [f"# {mention}(이)가 {message}", ""]
    if timeout:
        hours, remainder = divmod(timeout_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        lines.append(f"타임아웃 시간 : {hours:02d}:{minutes:02d}:{seconds:02d}")
    lines.extend([f"처벌 시간 : {when.astimezone(KST):%Y-%m-%d. %H:%M:%S}", "",
                  f"-# {discord.utils.format_dt(when, style='R')}"])
    return discord.Embed(description="\n".join(lines), colour=0xFF0000)


async def announce(i, embed):
    # Keep errors private even when the moderation action has already succeeded.
    try:
        if i.channel is None:
            await i.edit_original_response(content="제재는 완료됐지만 알림 채널을 찾지 못했습니다.")
            return
        await i.channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        await i.edit_original_response(content="제재는 완료됐지만 알림 전송에 실패했습니다. 메시지 보내기와 링크 첨부 권한을 확인해 주세요.")
        return
    try:
        await i.delete_original_response()
    except discord.HTTPException:
        pass


def install(bot, authorized):
    async def execute(i, target, action, amount=0, unit=""):
        async def reject(message):
            await i.response.send_message(message, ephemeral=True)

        if not authorized(i):
            return await reject("등록된 SKO 관리자만 사용할 수 있습니다.")
        guild = i.guild
        me = guild.me
        if target.guild.id != guild.id or not me:
            return await reject("이 서버의 멤버를 선택해 주세요.")
        if target.id in (i.user.id, guild.owner_id, me.id, bot.application_owner_id):
            return await reject("본인, 서버 소유자, 봇 소유자 또는 SKO는 제재할 수 없습니다.")
        if not getattr(me.guild_permissions, PERMISSIONS[action]):
            return await reject(f"SKO에 {action} 권한이 없습니다.")
        if target.top_role >= me.top_role:
            return await reject("대상의 최고 역할이 SKO와 같거나 더 높습니다.")
        if i.user.id != guild.owner_id and target.top_role >= i.user.top_role:
            return await reject("본인보다 역할이 낮은 멤버만 제재할 수 있습니다.")
        seconds = None
        duration = ""
        if action == "탐아":
            seconds = amount * UNITS.get(unit, 0)
            if not 1 <= seconds <= 28 * 86400:
                return await reject("타임아웃은 1초부터 28일까지 설정할 수 있습니다.")
            if target.bot or target.guild_permissions.administrator:
                return await reject("봇과 Discord 관리자에게는 타임아웃을 적용할 수 없습니다.")
            duration = f"{amount}{unit} "
        await i.response.defer(ephemeral=True)
        reason = f"SKO /{action} {duration}· 실행자 ID {i.user.id}"
        if not authorized(i):
            await i.edit_original_response(content="관리자 권한이 해제되어 중단했습니다.")
            return
        try:
            if action == "탐아":
                await target.timeout(timedelta(seconds=seconds), reason=reason)
            elif action == "밴":
                await guild.ban(target, delete_message_seconds=0, reason=reason)
            else:
                await guild.kick(target, reason=reason)
        except discord.Forbidden:
            result = "SKO의 권한과 역할 순위를 확인해 주세요."
        except discord.NotFound:
            result = "대상 멤버를 찾을 수 없습니다."
        except discord.HTTPException as exc:
            result = f"Discord 요청 실패 (오류 코드 {exc.code})"
        else:
            await announce(i, punishment_embed(target.mention, discord.utils.utcnow(), seconds))
            return
        await i.followup.send(result, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @bot.tree.command(name="탐아", description="멤버에게 최대 28일까지 타임아웃을 적용합니다.")
    @app_commands.guild_only()
    @app_commands.choices(단위=[app_commands.Choice(name=u, value=u) for u in UNITS])
    async def timeout(interaction: discord.Interaction, 유저: discord.Member,
                      기간: app_commands.Range[int, 1, 2419200], 단위: str):
        await execute(interaction, 유저, "탐아", 기간, 단위)

    @bot.tree.command(name="밴", description="기존 메시지를 남기고 멤버를 서버에서 차단합니다.")
    @app_commands.guild_only()
    async def ban(interaction: discord.Interaction, 유저: discord.Member):
        await execute(interaction, 유저, "밴")

    @bot.tree.command(name="추방", description="멤버를 추방합니다. 초대를 통한 재입장은 가능합니다.")
    @app_commands.guild_only()
    async def kick(interaction: discord.Interaction, 유저: discord.Member):
        await execute(interaction, 유저, "추방")
