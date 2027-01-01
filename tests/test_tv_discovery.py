"""Finding the TV again after its address changes."""

import pytest

import server
import tv_discovery

MINE = {"id": "uuid:mine", "mac": "aa", "name": "Frame"}
OTHER = {"id": "uuid:other", "mac": "bb", "name": "Frame"}


@pytest.fixture
def lan(monkeypatch):
    """A fake network: ``{ip: tv}``."""
    hosts = {}
    monkeypatch.setattr(tv_discovery, "probe", lambda ip: {"ip": ip, **hosts[ip]} if ip in hosts else None)
    monkeypatch.setattr(tv_discovery, "_own_address", lambda: "192.168.1.5")
    return hosts


def test_configured_address_is_used_and_remembered(lan, tmp_path):
    lan["192.168.1.20"] = MINE
    state = tmp_path / "tv_state.json"
    assert tv_discovery.find_tv("192.168.1.20", state)["ip"] == "192.168.1.20"
    assert tv_discovery.load_state(state)["id"] == "uuid:mine"


def test_moved_tv_is_found_by_identity_not_position(lan, tmp_path):
    state = tmp_path / "tv_state.json"
    tv_discovery.save_state(state, {"ip": "192.168.1.20", **MINE})
    lan.update({"192.168.1.30": OTHER, "192.168.1.40": MINE})
    assert tv_discovery.find_tv("192.168.1.20", state)["ip"] == "192.168.1.40"
    assert tv_discovery.load_state(state)["ip"] == "192.168.1.40"


def test_another_frame_is_not_adopted(lan, tmp_path):
    state = tmp_path / "tv_state.json"
    tv_discovery.save_state(state, {"ip": "192.168.1.20", **MINE})
    lan["192.168.1.30"] = OTHER
    assert tv_discovery.find_tv("192.168.1.20", state) is None


def test_first_run_finds_the_only_frame(lan, tmp_path):
    lan["192.168.1.40"] = MINE
    assert tv_discovery.find_tv("", tmp_path / "s.json")["ip"] == "192.168.1.40"


def test_first_run_does_not_guess_between_two(lan, tmp_path):
    lan.update({"192.168.1.30": OTHER, "192.168.1.40": MINE})
    assert tv_discovery.find_tv("", tmp_path / "s.json") is None


def test_public_addresses_are_never_swept(monkeypatch):
    monkeypatch.setattr(tv_discovery, "_own_address", lambda: "8.8.8.8")
    assert tv_discovery._scan_targets(["1.1.1.1", "not-an-ip"]) == []


async def test_failed_tv_call_retries_at_the_new_address(mock_tv, monkeypatch):
    monkeypatch.setattr(server, "TV_DISCOVERY", True)
    monkeypatch.setattr(server, "TV_IP", "192.168.1.20")
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    monkeypatch.setattr(tv_discovery, "find_tv", lambda ip, path: {"ip": "192.168.1.40"})
    seen = []

    def call(art):
        seen.append(server.TV_IP)
        if server.TV_IP == "192.168.1.20":
            raise OSError("Host is down")
        return "ok"

    assert await server._tv_op(call) == "ok"
    assert seen == ["192.168.1.20", "192.168.1.40"]
