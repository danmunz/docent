"""Slideshow status, and showing one library picture without the slideshow moving on."""
from __future__ import annotations

import pytest
from samsungtvws.exceptions import ResponseError

import library_routes


@pytest.fixture
def tv(mock_tv, monkeypatch):
    """A TV that remembers its slideshow setting."""
    import server

    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    state = {"value": "off", "type": ""}

    def _set(duration=0, type=True, category_id=None):
        state.update(value=str(duration) if duration else "off",
                     type=("shuffleslideshow" if type else "slideshow") if duration else "")

    mock_tv.get_slideshow_status.side_effect = lambda: dict(state)
    mock_tv.set_slideshow_status.side_effect = _set
    mock_tv.state = state
    return mock_tv


async def test_status_when_off(client, tv):
    data = (await client.get("/api/slideshow")).json()

    assert data["running"] is False and data["interval"] is None
    assert data["intervals"] == [3, 15, 60, 720, 1440]


async def test_status_when_running(client, tv):
    tv.state.update(value="60", type="slideshow")

    data = (await client.get("/api/slideshow")).json()

    assert (data["running"], data["interval"], data["shuffle"]) == (True, 60, False)


async def test_showing_a_picture_stops_the_slideshow_first(tv):
    tv.state.update(value="15", type="shuffleslideshow")

    assert await library_routes._show_image("MY_F0001") is True
    assert tv.state["value"] == "off"
    names = [c[0] for c in tv.method_calls]
    assert names.index("set_slideshow_status") < names.index("select_image")


async def test_showing_a_picture_leaves_an_idle_slideshow_alone(tv):
    assert await library_routes._show_image("MY_F0001") is False
    tv.set_slideshow_status.assert_not_called()


async def test_showing_a_picture_works_without_slideshow_support(tv):
    tv.get_slideshow_status.side_effect = ResponseError("not supported")

    await library_routes._show_image("MY_F0001")

    tv.select_image.assert_called_once()
