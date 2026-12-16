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
        self.assertEqual(names, {"공지", "예외설정", "예외목록", "관리자", "입퇴장로그생성", "저장", "세팅", "해결"})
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
        interaction = Obj(guild=guild, user=Obj(id=7), response=AsyncMock(), followup=AsyncMock())
        await bot.send_notice(interaction, "안내")
        self.assertIn("[SKO 공지]", members[0].send.await_args.args[0])
        members[2].send.assert_not_awaited()
        members[3].send.assert_not_awaited()
        fields = interaction.followup.send.await_args.kwargs["embed"].fields
        self.assertEqual([x.value for x in fields[:4]], ["2명", "1명", "1명", "1명"])
        self.assertFalse(bot.can_use_notice_admin(Obj(guild=guild, user=Obj(id=8))))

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
