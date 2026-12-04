"""Single-thumbnail fetches must work on Frames that ignore ``get_thumbnail``.

A 2025 Frame (art API 5.0.1.0) never answers the single-item ``get_thumbnail``
request, but answers ``get_thumbnail_list``.  See issue #95.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from samsungtvws.exceptions import ConnectionFailure, ResponseError

import server

JPEG = b"\xff\xd8\xff\xe0thumb"


def _tv_without_single_thumbnail(mock_tv):
    mock_tv.get_thumbnail.side_effect = ConnectionFailure("Websocket Time out")


async def test_endpoint_uses_list_request(client, mock_tv, monkeypatch):
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    _tv_without_single_thumbnail(mock_tv)
    mock_tv.get_thumbnail_list.return_value = {"ART001.jpg": bytearray(JPEG)}

    resp = await client.get("/api/thumbnail/ART001")

    assert resp.status_code == 200
    assert resp.content == JPEG
    mock_tv.get_thumbnail_list.assert_called_once_with(["ART001"])


async def test_prefetch_uses_list_request(mock_tv, monkeypatch):
    monkeypatch.setattr(server, "_PREFETCH_INTER_DELAY", 0)
    monkeypatch.setattr(server, "_PREFETCH_BACKOFF", 0)
    _tv_without_single_thumbnail(mock_tv)
    mock_tv.get_thumbnail_list.side_effect = lambda ids: {f"{ids[0]}.jpg": bytearray(JPEG)}

    await server._prefetch_thumbnails(["ART001", "ART002"])

    assert server._get_cached_thumbnail("ART001") == JPEG
    assert server._get_cached_thumbnail("ART002") == JPEG


async def test_items_without_thumbnail_do_not_abort_prefetch(mock_tv, monkeypatch):
    """The TV closes the data socket for items it has no thumbnail for."""
    monkeypatch.setattr(server, "_PREFETCH_INTER_DELAY", 0)
    monkeypatch.setattr(server, "_PREFETCH_BACKOFF", 0)
    _tv_without_single_thumbnail(mock_tv)

    def _list(ids):
        if ids[0].startswith("SAM"):
            raise ConnectionFailure({"reason": "socket closed"})
        return {f"{ids[0]}.jpg": bytearray(JPEG)}

    mock_tv.get_thumbnail_list.side_effect = _list
    # An aborted run sleeps, then reschedules itself; don't wait 5 minutes.
    monkeypatch.setattr(server, "_PREFETCH_RETRY_COOLDOWN", 0)
    no_thumb = [f"SAM{i}" for i in range(server._PREFETCH_MAX_FAILURES)]

    await server._prefetch_thumbnails([*no_thumb, "ART001"])

    assert server._get_cached_thumbnail("ART001") == JPEG


async def test_endpoint_404_when_tv_has_no_thumbnail(client, mock_tv):
    _tv_without_single_thumbnail(mock_tv)
    mock_tv.get_thumbnail_list.side_effect = ConnectionFailure({"reason": "socket closed"})

    resp = await client.get("/api/thumbnail/SAM001")

    assert resp.status_code == 404


def _older_frame(mock_tv):
    """Art API 2.03 Frames reject the list request but answer get_thumbnail."""
    mock_tv.get_thumbnail_list.side_effect = ResponseError(
        "`get_thumbnail_list` request failed with error number -1"
    )
    mock_tv.get_thumbnail.return_value = bytearray(JPEG)


async def test_older_frame_falls_back_to_single_request(client, mock_tv):
    _older_frame(mock_tv)

    resp = await client.get("/api/thumbnail/MY_F0134")

    assert resp.status_code == 200
    assert resp.content == JPEG
    mock_tv.get_thumbnail.assert_called_once_with("MY_F0134")


async def test_older_frame_skips_list_request_after_first_rejection(client, mock_tv):
    _older_frame(mock_tv)

    await client.get("/api/thumbnail/MY_F0134")
    await client.get("/api/thumbnail/MY_F0127")

    assert mock_tv.get_thumbnail_list.call_count == 1
    assert mock_tv.get_thumbnail.call_count == 2


def test_list_error_without_working_single_does_not_switch():
    """A 2025 Frame never answers get_thumbnail; one list error mustn't strand it there."""
    art = MagicMock()
    art.get_thumbnail_list.side_effect = ResponseError("transient")
    art.get_thumbnail.side_effect = ConnectionFailure("Websocket Time out")

    with pytest.raises(ConnectionFailure):
        server._fetch_thumbnail(art, "ART001")

    assert server._thumb_list_unsupported is False
