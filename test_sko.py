"""Offline checks. Run from the repository root with python -m unittest."""
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import discord
import member_logs

# Import a sandboxed copy so production settings are never opened.
sandbox = tempfile.TemporaryDirectory()
shutil.copy(Path(__file__).with_name("bot.py"), sandbox.name)
sys.path.insert(0, sandbox.name)
import bot
sys.path.pop(0)


def tearDownModule():
    sandbox.cleanup()


class Checks(unittest.IsolatedAsyncioTestCase):
    def test_commands(self):
        names = {c.name for c in bot.bot.tree.get_commands()}
        self.assertEqual(names, {"탐아", "밴", "추방", "설정패널", "공지", "예외설정", "예외목록", "관리자", "입퇴장로그생성", "저장", "세팅", "해결"})
        for command in bot.bot.tree.get_commands():
            command.to_dict(bot.bot.tree)

    async def test_notice(self):
        guild = Obj(id=1, owner_id=7)
        members = [Obj(id=i, bot=i == 4, mention=f"<@{i}>", guild=guild,
                       send=AsyncMock()) for i in range(1, 5)]
        async def fetch(limit):
            for m in members:
                yield m
        guild.fetch_members = fetch
        members[1].send.side_effect = discord.Forbidden(Obj(status=403, reason="Closed"), "DM")
        bot.set_notice_exemption(1, 3, True)
        bot.set_bot_administrator(1, 7, True)
        interaction = Obj(guild=guild, user=Obj(id=7), is_expired=lambda: False, response=AsyncMock(), followup=AsyncMock())
        await bot.send_notice(interaction, "안내")
        self.assertIn("[SKO 공지]", members[0].send.await_args.args[0])
        members[2].send.assert_not_awaited()
        members[3].send.assert_not_awaited()
        fields = interaction.followup.send.await_args.kwargs["embed"].fields
        self.assertEqual([x.value for x in fields[:4]], ["2명", "1명", "1명", "1명"])
        bot.set_bot_administrator(1, 7, False)
        self.assertFalse(bot.can_use_notice_admin(Obj(guild=guild, user=Obj(id=8))))

    async def test_panel(self):
        from settings_panel import Panel, INTERVAL, DelayForm
        bot.bot.application_owner_id = 90
        guild = Obj(id=9, owner_id=91, get_member=lambda uid: None)
        def who(uid):
            return Obj(user=Obj(id=uid), guild=guild, guild_id=9, response=AsyncMock())
        owner, server, person = who(90), who(91), who(92)
        for i in (owner, server, person):
            self.assertFalse(bot.can_use_notice_admin(i))
            await bot.open_notice.callback(i)
            i.response.send_modal.assert_not_awaited()
        self.assertFalse(bot.settings.sections(person))
        self.assertFalse(bot.settings.allowed(server, "관리자"))
        panel = Panel(bot.settings, owner)
        for section in bot.settings.sections(owner):
            panel.section = section
            panel.build()
            self.assertTrue(panel.to_components())
        panel.section = "관리자"
        panel.build()
        picker = next(x for x in panel.walk_children() if isinstance(x, discord.ui.UserSelect))
        picker._values = [Obj(id=92, bot=False)]
        await picker.callback(owner)
        self.assertFalse(bot.can_use_notice_admin(person))
        await panel.apply(owner)
        self.assertTrue(bot.can_use_notice_admin(person))
        self.assertEqual(bot.settings.sections(person), [INTERVAL])
        self.assertFalse(await panel.interaction_check(person))
        self.assertTrue(DelayForm(Panel(bot.settings, person)))
        await bot.open_notice.callback(person)
        person.response.send_modal.assert_awaited_once()
        bot.antiraid_feature.suspended.add((9, 92))
        self.assertFalse(bot.can_use_notice_admin(person))
        bot.antiraid_feature.suspended.clear()
        def reopen():
            view = Panel(bot.settings, owner)
            view.section = "관리자"
            view.build()
            return view
        for cancel in (True, False):
            panel = reopen()
            remove = next(x for x in panel.walk_children() if getattr(x, "label", None) == "✕")
            await remove.callback(owner)
            if cancel:
                await panel.cancel(owner)
                self.assertTrue(bot.can_use_notice_admin(person))
            else:
                await panel.apply(owner)
        await bot.send_notice(person, "권한 회수 후 제출")
        person.response.defer.assert_not_awaited()
        self.assertFalse(bot.can_use_notice_admin(person))

    async def test_moderation(self):
        permissions = Obj(kick_members=True, ban_members=True, moderate_members=True)
        guild = Obj(id=26, owner_id=30, me=Obj(id=31, top_role=8, guild_permissions=permissions),
                    ban=AsyncMock(), kick=AsyncMock())
        actor = Obj(id=32, top_role=5)
        i = Obj(guild=guild, user=actor, response=AsyncMock(), followup=AsyncMock(),
                channel=AsyncMock(), delete_original_response=AsyncMock(), edit_original_response=AsyncMock())
        m = Obj(guild=guild, id=33, mention="<@33>", top_role=1, bot=False,
                guild_permissions=Obj(administrator=False), timeout=AsyncMock())
        cmd = lambda name: bot.bot.tree.get_command(name).callback
        self.assertIsNone(bot.bot.tree.get_command("타임아웃"))
        for name in ("밴", "추방"):
            await cmd(name)(i, m)
        await cmd("탐아")(i, m, 1, "일")
        guild.ban.assert_not_awaited()
        guild.kick.assert_not_awaited()
        m.timeout.assert_not_awaited()
        bot.set_bot_administrator(26, 32, True)
        try:
            for uid in (30, 31, 32):
                m.id = uid
                await cmd("밴")(i, m)
            m.id = 33
            m.top_role = 5
            await cmd("밴")(i, m)
            guild.ban.assert_not_awaited()
            m.top_role = 1
            permissions.kick_members = False
            await cmd("추방")(i, m)
            guild.kick.assert_not_awaited()
            permissions.kick_members = True
            await cmd("탐아")(i, m, 29, "일")
            m.timeout.assert_not_awaited()
            i.channel.send.assert_not_awaited()
            for unit, n, seconds in [("초",1,1),("분",2,120),("시간",2,7200),("일",28,2419200)]:
                await cmd("탐아")(i, m, n, unit)
                self.assertEqual(m.timeout.await_args.args[0].total_seconds(), seconds)
            await cmd("밴")(i, m)
            await cmd("추방")(i, m)
            self.assertEqual(guild.ban.await_args.kwargs["delete_message_seconds"], 0)
            guild.kick.assert_awaited_once()
            self.assertEqual(i.channel.send.await_count, 6)
            for index, call in enumerate(i.channel.send.await_args_list):
                embed = call.kwargs["embed"]
                self.assertEqual(embed.colour.value, 0xFF0000)
                self.assertEqual("타임아웃 시간" in embed.description, index < 4)
                self.assertIn("잠시 휴식하러" if index < 4 else "세상을 떠났습니다.", embed.description)
            i.channel.send.side_effect = discord.Forbidden(Obj(status=403, reason="Forbidden"), "Denied")
            await cmd("추방")(i, m)
            i.edit_original_response.assert_awaited_once()
            self.assertEqual(guild.kick.await_count, 2)
        finally:
            bot.set_bot_administrator(26, 32, False)

    def test_punishment_format(self):
        from moderation import punishment_embed
        stamp = datetime(2026, 12, 16, 12, 47, tzinfo=timezone.utc)
        text = punishment_embed("<@33>", stamp, 93784).description
        self.assertEqual(text, "# <@33>(이)가 잠시 휴식하러 떠났습니다.\n\n"
                         "타임아웃 시간 : 26:03:04\n처벌 시간 : 2026-12-16. 21:47:00\n\n"
                         f"-# <t:{int(stamp.timestamp())}:R>")
        self.assertIn("672:00:00", punishment_embed("<@33>", stamp, 28*86400).description)

    def test_interval(self):
        self.assertEqual(bot.settings.delay(123), 0.1)
        for invalid in ["0", "-1", "0.001", "nan", "61", "0.2222", "bad"]:
            with self.assertRaises(ValueError):
                bot.settings.set_delay(123, invalid)
        bot.settings.set_delay(123, "0.375")
        self.assertEqual(bot.settings.delay(123), 0.375)
        self.assertEqual(bot.settings.delay(124), 0.1)

    async def test_revocation(self):
        from unittest.mock import patch
        guild = Obj(id=13, owner_id=20)
        sender = Obj(guild=guild, user=Obj(id=22), response=AsyncMock(), followup=AsyncMock(), is_expired=lambda: False)
        members = [Obj(id=n, bot=False, mention=str(n), guild=guild, send=AsyncMock()) for n in [51,52]]
        async def fetch(limit):
            for m in members:
                yield m
        guild.fetch_members = fetch
        bot.set_bot_administrator(13, 22, True)
        bot.settings.set_delay(13, "2.5")
        with patch("bot.asyncio.sleep", new_callable=AsyncMock) as wait:
            wait.side_effect = lambda delay: bot.set_bot_administrator(13, 22, False)
            await bot.send_notice(sender, "test")
            wait.assert_awaited_once_with(2.5)
        members[0].send.assert_awaited_once()
        members[1].send.assert_not_awaited()
        self.assertNotIn(13, bot.active_notices)

    def test_logs(self):
        now = datetime.now(timezone.utc)
        m = Obj(id=99, display_name="SKO", mention="<@99>", created_at=now,
                joined_at=now, display_avatar=Obj(url="https://example.org/a.png"))
        for joined, label in [(True, "입장시각"), (False, "퇴장시각")]:
            self.assertIn(label, member_logs.make_embed(m, joined, now).description)
        data = dict(channels=[dict(id=1, name="입장로그"), dict(id=2, name="일반")])
        member_logs.exclude_logs(data)
        self.assertEqual([c["id"] for c in data["channels"]], [2])

    def test_events(self):
        now = datetime.now(timezone.utc)
        def count(i, actor, kind="delete", age=0):
            e = Obj(id=i, guild=Obj(id=1), user_id=actor, target=Obj(id=i),
                    created_at=now - timedelta(seconds=age))
            return bot.antiraid_feature.count_event(e, kind)
        self.assertIsNone(count(1, 10, age=12))
        self.assertIsNone(count(2, 10))
        self.assertIsNone(count(2, 10))
        self.assertIsNone(count(3, 10))
        self.assertIsNone(count(4, 11))
        self.assertTrue(count(5, 10))
        for i in range(6, 10):
            self.assertIsNone(count(i, 12, "remove_roles"))
        self.assertTrue(count(10, 12, "remove_roles"))

    async def test_backup(self):
        async def members(limit):
            yield Obj(id=6, bot=False, roles=[])
        guild = Obj(id=77, name="SKO", fetch_roles=AsyncMock(return_value=[]),
                    fetch_channels=AsyncMock(return_value=[]), fetch_members=members)
        await bot.antiraid_feature.save_backup(guild)
        self.assertIsNotNone(bot.antiraid_feature.backup(77))
