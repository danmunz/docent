"""Samsung Art Store works the TV can't give a picture for.

The Frame lists Art Store works ("server" content) that it has no picture or
title for, which used to fill the collection with black tiles. The refresh
marks them ``no_picture`` so the page can hide them behind a footer link.
"""
from __future__ import annotations

import server


def _fast(monkeypatch):
    monkeypatch.setattr(server, "_wake_tv", lambda: None)
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    monkeypatch.setattr(server, "_schedule_thumb_prefetch", lambda *a, **k: None, raising=False)


async def test_store_works_without_a_picture_are_marked(client, mock_tv, monkeypatch):
    _fast(monkeypatch)
    (server.THUMB_DIR / "SAM-S0002.jpg").write_bytes(b"jpg")
    mock_tv.available.return_value = [
        {"content_id": "SAM-S0001", "content_type": "server"},
        {"content_id": "SAM-S0002", "content_type": "server"},
        {"content_id": "SAM-F0202", "content_type": "preinstall"},
        {"content_id": "MY_F0001", "content_type": "mobile"},
    ]
    mock_tv.get_current.return_value = {"content_id": "MY_F0001"}

    resp = await client.post("/api/art/refresh")

    assert resp.status_code == 200
    marked = {i["content_id"] for i in resp.json()["items"] if i.get("no_picture")}
    assert marked == {"SAM-S0001"}


def test_page_hides_marked_works_unless_asked():
    from pathlib import Path
    html = (Path(__file__).parent.parent / "index.html").read_text()
    assert "a.no_picture" in html
    assert 'id="storeToggle"' in html
    assert "setArtItems(data)" in html
    assert "artItems = data.items" not in html
