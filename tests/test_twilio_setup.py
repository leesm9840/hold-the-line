"""The setup script against a fake Twilio client: nothing changes in a dry run, secrets are never printed."""
import os
import stat
from types import SimpleNamespace as NS

from scripts import twilio_setup as s


class Num:
    def __init__(self, number, name="", url=""):
        self.phone_number, self.friendly_name, self.voice_url, self.updates = number, name, url, 0

    def update(self, **kw):
        self.updates += 1
        self.__dict__.update(kw)


class Fake:
    def __init__(self, nums):
        self.nums, self.keys, self.bought = nums, 0, 0
        self.incoming_phone_numbers = NS(list=lambda: list(self.nums), create=self._buy)
        self.applications = NS(list=lambda **k: [], create=lambda **k: NS(sid="AP1"))
        self.new_keys = NS(create=self._key)

    def available_phone_numbers(self, country):
        return NS(local=NS(list=lambda **k: [NS(phone_number=f"+1555000{self.bought}")]))

    def _buy(self, **kw):
        self.bought += 1
        n = Num(kw["phone_number"], kw["friendly_name"], kw["voice_url"])
        self.nums.append(n)
        return n

    def _key(self, **kw):
        self.keys += 1
        return NS(sid="SK1", secret="topsecret")


def setup_function(_):
    os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"] = "AC1", "authtoken"


def test_dry_run_changes_nothing(tmp_path):
    f = Fake([Num("+1")])
    s.run(f, buy=True, out=str(tmp_path / "e"), say=lambda m: None)
    assert f.nums[0].updates == f.keys == f.bought == 0 and not (tmp_path / "e").exists()


def test_apply_without_buy_does_not_spend(tmp_path):
    f = Fake([Num("+1")])
    s.run(f, apply=True, out=str(tmp_path / "e"), say=lambda m: None)
    assert f.bought == f.keys == 0


def test_apply_buy_sets_three_distinct_lines_and_hides_secrets(tmp_path):
    f, log, out = Fake([Num("+1")]), [], tmp_path / "e"
    got = s.run(f, apply=True, buy=True, out=str(out), say=log.append)
    assert f.bought == 2 and len({n.phone_number for n in got.values()}) == 3
    assert {k: n.voice_url for k, n in got.items()} == s.LINES
    text = out.read_text()
    assert "topsecret" in text and stat.S_IMODE(out.stat().st_mode) == 0o600
    assert not any("topsecret" in m or "authtoken" in m for m in log)
    s.run(f, apply=True, buy=True, out=str(out), say=log.append)
    assert f.bought == 2 and f.keys == 1


def test_number_used_elsewhere_is_left_alone(tmp_path):
    f = Fake([Num("+1", "my shop", "https://shop.example/voice")])
    s.run(f, apply=True, out=str(tmp_path / "e"), say=lambda m: None)
    assert f.nums[0].updates == 0
