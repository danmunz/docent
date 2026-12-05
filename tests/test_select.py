"""Showing a work on the Frame (POST /api/select).

A Frame can switch to the work and never answer the request: Docent's three
tries then all time out, and the page used to give up at 30 s while the
server kept trying for about a minute. These tests pin the fix: retries
check what the TV is showing first (without that check ever costing a
resend), a TV that never answers gets a plain 504, and the page waits longer
than the server does.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from samsungtvws.exceptions import ResponseError

import server


def _fast(monkeypatch):
    monkeypatch.setattr(server, "_wake_tv", lambda: None)
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    monkeypatch.setattr(server, "TV_CONNECT_ATTEMPTS", 3)


async def test_show_answers_ok_and_remembers_the_work(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})
    assert resp.status_code == 200
    mock_tv.select_image.assert_called_once_with("MY_F0142", show=True)
    mock_tv.get_current.assert_not_called()   # no extra round trip when it works
    assert server._current_id_cache == "MY_F0142"


async def test_retry_finds_the_tv_already_switched(client, mock_tv, monkeypatch):
    """The first request gets no answer; the TV did switch, so the retry
    sees that and stops instead of sending it again."""
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = asyncio.TimeoutError()
    mock_tv.get_current.return_value = {"content_id": "MY_F0142"}

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 200
    assert mock_tv.select_image.call_count == 1
    assert mock_tv.get_current.call_count == 1
    assert server._current_id_cache == "MY_F0142"


async def test_retry_sends_again_when_the_tv_did_not_switch(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = [ConnectionResetError(), None]
    mock_tv.get_current.return_value = {"content_id": "MY_F0063"}

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 200
    assert mock_tv.select_image.call_count == 2
    assert server._current_id_cache == "MY_F0142"


async def test_a_tv_that_never_answers_gets_a_plain_504(client, mock_tv, monkeypatch):
    """Not a raw 500 with a traceback, and not 502: the TV is reachable and
    may have switched, so the page shouldn't mark it offline."""
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = asyncio.TimeoutError()
    mock_tv.get_current.side_effect = asyncio.TimeoutError()

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 504
    assert "look at the TV" in resp.json()["detail"]
    assert server._current_id_cache is None
    # Try 2's check goes unanswered, so try 3 sends again instead of asking.
    assert mock_tv.get_current.call_count == 1
    assert mock_tv.select_image.call_count == 2


async def test_an_unanswered_check_does_not_use_up_the_resend(client, mock_tv, monkeypatch):
    """Try 1's request is lost and try 2's "what's showing?" goes unanswered.
    Try 3 must still send the work, not ask again."""
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = [ConnectionResetError(), None]
    mock_tv.get_current.side_effect = asyncio.TimeoutError()

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 200
    assert mock_tv.get_current.call_count == 1
    assert mock_tv.select_image.call_count == 2
    assert server._current_id_cache == "MY_F0142"


async def test_a_refused_check_is_not_reported_as_a_refused_show(client, mock_tv, monkeypatch):
    """The TV rejecting "what's showing?" says nothing about the work: send it
    again rather than answer 422 and stop."""
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = [asyncio.TimeoutError(), None]
    mock_tv.get_current.side_effect = ResponseError("get_current_artwork -1")

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 200
    assert mock_tv.select_image.call_count == 2
    assert server._current_id_cache == "MY_F0142"


async def test_an_unreachable_tv_gets_502(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = ConnectionRefusedError()
    mock_tv.get_current.side_effect = ConnectionRefusedError()

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 502
    assert resp.json()["detail"].startswith("Cannot reach TV")


async def test_a_refusal_is_not_retried(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.select_image.side_effect = ResponseError("select_image -1")

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 422
    assert mock_tv.select_image.call_count == 1


def test_the_page_waits_longer_than_the_server_tries():
    """The server's worst case is every attempt timing out, with a retry
    pause and the worker's recovery grace between them. The page's Show
    timeout must outlast it, or it reports a timeout while the server is
    still working (the #67 mismatch)."""
    attempts = server.TV_CONNECT_ATTEMPTS
    worst = (
        attempts * (server.TV_TIMEOUT + 8)
        + attempts * server.TV_RECOVER_GRACE
        + (attempts - 1) * server.TV_RETRY_DELAY
    )
    html = (Path(__file__).parent.parent / "index.html").read_text()
    m = re.search(r"const SHOW_TIMEOUT_MS = (\d+);", html)
    assert m, "index.html should set SHOW_TIMEOUT_MS"
    assert int(m.group(1)) / 1000 > worst
    # Every Show button goes through the helper that uses it.
    assert html.count("api('/select'") == 1
    assert "timeout: SHOW_TIMEOUT_MS" in html


async def test_a_tv_that_cannot_be_reached_in_time_gets_502(client, monkeypatch):
    """Connecting times out (TimeoutError) before the request is sent. The
    work can't have switched, so this is "Cannot reach TV", not the 504's
    "it may have switched anyway"."""
    _fast(monkeypatch)

    def no_tv():
        raise TimeoutError("timed out")

    monkeypatch.setattr(server, "get_tv", no_tv)

    resp = await client.post("/api/select", json={"content_id": "MY_F0142"})

    assert resp.status_code == 502
    assert resp.json()["detail"].startswith("Cannot reach TV")
