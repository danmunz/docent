"""Changing a matte (POST /api/matte).

A Frame can save a new matte without redrawing the work on screen, so the
old matte stays visible. When the work is on screen, Docent shows it again.
"""
from __future__ import annotations

import server


def _fast(monkeypatch):
    monkeypatch.setattr(server, "_wake_tv", lambda: None)
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)


async def test_the_work_on_screen_is_shown_again(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.get_current.return_value = {"content_id": "MY_F0142"}

    resp = await client.post("/api/matte", json={"content_id": "MY_F0142", "matte_id": "none"})

    assert resp.status_code == 200
    mock_tv.change_matte.assert_called_once_with("MY_F0142", "none")
    mock_tv.select_image.assert_called_once_with("MY_F0142", show=True)


async def test_a_work_not_on_screen_is_left_alone(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.get_current.return_value = {"content_id": "MY_F0063"}

    resp = await client.post("/api/matte", json={"content_id": "MY_F0142", "matte_id": "none"})

    assert resp.status_code == 200
    mock_tv.select_image.assert_not_called()


async def test_a_failed_redraw_still_reports_the_saved_matte(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    mock_tv.get_current.side_effect = ConnectionResetError()

    resp = await client.post("/api/matte", json={"content_id": "MY_F0142", "matte_id": "none"})

    assert resp.status_code == 200
    mock_tv.change_matte.assert_called_once()
