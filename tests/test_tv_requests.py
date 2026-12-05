"""What Docent sends the Frame, and the TV lists it keeps.

- Thumbnail list requests carry ``request_id`` on art API 4.x and older,
  which 2022 Frames need before they answer at all (#95).
- The matte and photo-filter lists are read from the TV once (#34).
- Slideshow, matte and filter parameters are checked before they reach the
  TV (#22).
"""
from __future__ import annotations

import pytest

import server


class FakeArt:
    """Just enough of samsungtvws' art connection to see the request it builds."""

    def __init__(self, api_version="4.3.4.0"):
        self.api_version = api_version
        self.sent = []

    def get_api_version(self):
        return self.api_version

    def _send_art_request(self, request_data, *args, **kwargs):
        self.sent.append(request_data)
        return {}

    def get_thumbnail_list(self, content_ids):
        # The library's own shape for this request (samsungtvws 3.0.x).
        self._send_art_request({
            "request": "get_thumbnail_list",
            "content_id_list": [{"content_id": c} for c in content_ids],
            "conn_info": {"d2d_mode": "socket", "connection_id": 1234, "id": "abc"},
        })
        return {f"{c}.jpg": bytearray(b"x") for c in content_ids}


@pytest.mark.parametrize("version", ["4.3.4.0", "2.03", "0.97"])
def test_thumbnail_list_carries_request_id_before_api_5(version):
    art = FakeArt(version)
    result = server._thumbnail_list(art, ["MY_F0002"])

    conn = art.sent[0]["conn_info"]
    assert conn["connection_id"] == 1234
    assert isinstance(conn["request_id"], int)
    assert result == {"MY_F0002.jpg": bytearray(b"x")}
    # The connection's own method is back in place afterwards.
    assert "_send_art_request" not in vars(art)


@pytest.mark.parametrize("version", ["5.0.1.0", "", None])
def test_thumbnail_list_unchanged_on_api_5_or_unknown(version):
    art = FakeArt(version)
    server._thumbnail_list(art, ["MY_F0002"])
    assert "request_id" not in art.sent[0]["conn_info"]


def test_api_version_is_asked_once():
    art = FakeArt("4.3.4.0")
    calls = []
    art.get_api_version = lambda: calls.append(1) or "4.3.4.0"
    server._thumbnail_list(art, ["A"])
    server._thumbnail_list(art, ["B"])
    assert len(calls) == 1


def test_other_requests_are_left_alone():
    art = FakeArt("4.3.4.0")
    seen = []
    original = art._send_art_request

    def get_thumbnail_list(content_ids):
        art._send_art_request({"request": "get_matte_list"})
        seen.append(art.sent[-1])
        return original({"request": "get_thumbnail_list", "conn_info": {"connection_id": 1}})

    art.get_thumbnail_list = get_thumbnail_list
    server._thumbnail_list(art, ["A"])
    assert "conn_info" not in seen[0]


async def test_info_reports_api_version(client, mock_tv):
    mock_tv.supported.return_value = True
    mock_tv.get_api_version.return_value = "2.03"
    mock_tv.get_artmode.return_value = "on"
    resp = await client.get("/api/info")
    assert resp.json()["api_version"] == "2.03"
    assert server._tv_api_version == "2.03"


class TestListCaches:
    async def test_mattes_read_once(self, client, mock_tv):
        mock_tv.get_matte_list.return_value = {"matte_types": [{"matte_type": "shadowbox"}]}
        for _ in range(3):
            resp = await client.get("/api/mattes")
            assert resp.json() == {"matte_types": [{"matte_type": "shadowbox"}]}
        assert mock_tv.get_matte_list.call_count == 1

        await client.get("/api/mattes?refresh=true")
        assert mock_tv.get_matte_list.call_count == 2

    async def test_filters_read_once(self, client, mock_tv):
        mock_tv.get_photo_filter_list.return_value = [{"filter_id": "ink"}]
        for _ in range(3):
            resp = await client.get("/api/filters")
            assert resp.json() == {"filters": [{"filter_id": "ink"}]}
        assert mock_tv.get_photo_filter_list.call_count == 1

    async def test_failed_read_is_not_cached(self, client, mock_tv, monkeypatch):
        monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
        mock_tv.get_matte_list.side_effect = [OSError("down")] * 3 + [{"matte_types": []}]
        assert (await client.get("/api/mattes")).status_code == 502
        assert (await client.get("/api/mattes")).status_code == 200


class TestValidation:
    @pytest.mark.parametrize("body", [
        {"duration": -1}, {"duration": 2.5}, {"duration": "15"}, {"duration": True},
        {"duration": 10081}, {"duration": 15, "shuffle": "yes"},
        {"duration": 15, "category_id": "../x"},
    ])
    async def test_bad_slideshow_rejected(self, client, mock_tv, body):
        resp = await client.post("/api/slideshow", json=body)
        assert resp.status_code == 400
        mock_tv.set_slideshow_status.assert_not_called()

    async def test_good_slideshow_accepted(self, client, mock_tv):
        resp = await client.post("/api/slideshow", json={"duration": 15, "shuffle": False, "category_id": "MY-C0002"})
        assert resp.status_code == 200
        mock_tv.set_slideshow_status.assert_called_once_with(duration=15, type=False, category_id="MY-C0002")

    @pytest.mark.parametrize("matte", ["", "shadow box", "polar_", "x" * 3 + ";rm", 5])
    async def test_bad_matte_shape_rejected(self, client, mock_tv, matte):
        resp = await client.post("/api/matte", json={"content_id": "MY_F0001", "matte_id": matte})
        assert resp.status_code == 400
        mock_tv.change_matte.assert_not_called()

    async def test_matte_checked_against_known_types(self, client, mock_tv):
        server._matte_list_cache = {"matte_types": [{"matte_type": "shadowbox"}, {"matte_type": "modern"}]}
        assert (await client.post("/api/matte", json={"content_id": "MY_F0001", "matte_id": "flexible_polar"})).status_code == 400
        assert (await client.post("/api/matte", json={"content_id": "MY_F0001", "matte_id": "modern_polar"})).status_code == 200
        assert (await client.post("/api/matte", json={"content_id": "MY_F0001", "matte_id": "none"})).status_code == 200

    async def test_filter_checked(self, client, mock_tv):
        assert (await client.post("/api/filter", json={"content_id": "MY_F0001", "filter_id": "a b"})).status_code == 400
        server._filter_list_cache = [{"filter_id": "ink"}]
        assert (await client.post("/api/filter", json={"content_id": "MY_F0001", "filter_id": "watercolor"})).status_code == 400
        assert (await client.post("/api/filter", json={"content_id": "MY_F0001", "filter_id": "ink"})).status_code == 200
