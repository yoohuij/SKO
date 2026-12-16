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
        self.assertEqual(names, {"설정패널", "공지", "예외설정", "예외목록", "관리자", "입퇴장로그생성", "저장", "세팅", "해결"})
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
            panel.build(owner, section)
            self.assertTrue(panel.to_components())
        panel.build(owner, "관리자")
        picker = next(x for x in panel.children if isinstance(x, discord.ui.UserSelect))
        picker._values = [Obj(id=92, bot=False)]
        await picker.callback(owner)
        self.assertTrue(bot.can_use_notice_admin(person))
        self.assertEqual(bot.settings.sections(person), [INTERVAL])
        self.assertFalse(await panel.interaction_check(person))
        self.assertTrue(DelayForm(Panel(bot.settings, person)))
        await bot.open_notice.callback(person)
        person.response.send_modal.assert_awaited_once()
        bot.antiraid_feature.suspended.add((9, 92))
        self.assertFalse(bot.can_use_notice_admin(person))
        bot.antiraid_feature.suspended.clear()
        remove = next(x for x in panel.children if x.row == 2)
        remove._values = ["92"]
        await remove.callback(owner)
        await bot.send_notice(person, "권한 회수 후 제출")
        person.response.defer.assert_not_awaited()
        self.assertFalse(bot.can_use_notice_admin(person))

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
