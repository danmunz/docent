"""Putting a library folder on the Frame, end to end against a fake TV."""
from __future__ import annotations

import io
import json

import pytest
from PIL import Image, ImageDraw

import folder_dialog
import library_routes
import server


def _jpeg(seed: int, size=(3840, 2160)) -> bytes:
    img = Image.new("RGB", size, ((seed * 53) % 255, (seed * 97) % 255, (seed * 151) % 255))
    d = ImageDraw.Draw(img)
    w, h = size
    d.ellipse([(seed * 400) % (w - 900), h // 4, (seed * 400) % (w - 900) + 900, h * 3 // 4], fill="white")
    d.rectangle([0, h - h // (seed + 2), w // 2, h], fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    return buf.getvalue()


class FakeFrame:
    """Just enough of SamsungTVArt, holding real image bytes."""

    def __init__(self):
        self.images: dict[str, bytes] = {}
        self.dates: dict[str, str] = {}
        self.calls: list[tuple] = []
        self.next_id = 1
        self.slideshow = {"value": "off"}
        self.fail_upload_after: int | None = None
        self.uploads = 0

    def add(self, data: bytes) -> str:
        cid = f"MY_F{self.next_id:04d}"
        self.images[cid] = data
        self.dates[cid] = f"date-{self.next_id}"
        self.next_id += 1
        return cid

    def open(self):
        pass

    def available(self):
        return [
            {"content_id": c, "category_id": "MY-C0002", "image_date": self.dates[c], "matte_id": "none"}
            for c in self.images
        ]

    def get_current(self):
        return {"content_id": next(iter(self.images), None)}

    def get_thumbnail_list(self, ids):
        out = {}
        for cid in ids:
            img = Image.open(io.BytesIO(self.images[cid])).resize((384, 216))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=70)
            out[f"{cid}.jpg"] = bytearray(buf.getvalue())
        return out

    def upload(self, data, matte=None, file_type="jpg"):
        if self.fail_upload_after is not None and self.uploads >= self.fail_upload_after:
            raise OSError("TV went away")
        self.uploads += 1
        cid = self.add(bytes(data))
        self.calls.append(("upload", cid, matte))
        return cid

    def select_image(self, cid, category=None, show=True):
        self.calls.append(("select", cid))

    def delete_list(self, ids):
        self.calls.append(("delete", sorted(ids)))
        for cid in ids:
            self.images.pop(cid, None)
        return True

    def set_slideshow_status(self, duration=0, type=True, category=2, category_id=None):
        self.calls.append(("slideshow", duration, type, category_id))
        self.slideshow = {"value": str(duration) if duration else "off"}

    def get_slideshow_status(self):
        return self.slideshow


@pytest.fixture
def frame(monkeypatch, mock_tv):
    tv = FakeFrame()
    monkeypatch.setattr(server, "get_tv", lambda: type("TV", (), {"art": lambda s: tv, "close": lambda s: None})())
    monkeypatch.setattr(server, "TV_RETRY_DELAY", 0)
    return tv


@pytest.fixture
def lib(tmp_path, monkeypatch):
    root = tmp_path / "library"
    for folder, seeds in (("Halloween", (1, 2)), ("Winter", (3, 4, 5))):
        (root / folder).mkdir(parents=True)
        for s in seeds:
            (root / folder / f"pic{s}.jpg").write_bytes(_jpeg(s))
    monkeypatch.setattr(server, "LIBRARY_DIR", root)
    monkeypatch.setattr(server, "LIBRARY_STATE_FILE", tmp_path / "library_state.json")
    monkeypatch.setattr(library_routes, "job", {"state": "idle"})
    monkeypatch.setattr(library_routes, "task", None)
    return root


async def _show(client, **body):
    resp = await client.post("/api/library/show", json={"collection": "Winter", **body})
    if resp.status_code == 200:
        await library_routes.task
    return resp


async def _job(client):
    return (await client.get("/api/library/status")).json()


def _uploads(frame):
    return [c for c in frame.calls if c[0] == "upload"]


async def test_lists_folders_as_collections(client, lib):
    data = (await client.get("/api/library")).json()

    assert data["configured"] and data["available"]
    assert data["collections"] == [{"name": "Halloween", "count": 2}, {"name": "Winter", "count": 3}]


async def test_unreachable_library_is_reported(client, lib, monkeypatch):
    monkeypatch.setattr(server, "LIBRARY_DIR", lib / "not-mounted")

    assert (await client.get("/api/library")).json()["available"] is False
    assert (await client.post("/api/library/plan", json={"collection": "Winter"})).status_code == 503


async def test_put_on_frame_starts_slideshow_and_keeps_strangers(client, lib, frame):
    stranger = frame.add(_jpeg(9))

    await _show(client, interval=60)

    assert (await _job(client))["state"] == "done"
    assert len(_uploads(frame)) == 3
    assert stranger in frame.images
    assert frame.slideshow == {"value": "60"}


async def test_swap_takes_the_other_folder_off(client, lib, frame):
    await _show(client, collection="Halloween")
    halloween = set(frame.images)

    await _show(client, collection="Winter")

    assert len(frame.images) == 3
    assert not halloween & set(frame.images)


async def test_running_again_sends_nothing(client, lib, frame):
    await _show(client)
    await _show(client)

    assert len(_uploads(frame)) == 3


async def test_strangers_are_removed_only_when_named(client, lib, frame):
    stranger = frame.add(_jpeg(9))
    plan = (await client.post("/api/library/plan", json={"collection": "Winter"})).json()
    assert plan["unknown"] == [stranger]

    await _show(client, delete_unknown=plan["unknown"])

    assert stranger not in frame.images


async def test_failed_upload_removes_nothing(client, lib, frame):
    await _show(client, collection="Halloween")
    before = set(frame.images)
    frame.fail_upload_after = frame.uploads + 1

    await _show(client, collection="Winter")

    assert (await _job(client))["state"] == "error"
    assert before <= set(frame.images)


async def test_library_files_are_not_changed(client, lib, frame):
    before = {p: p.read_bytes() for p in lib.rglob("*.jpg")}

    await _show(client)

    assert {p: p.read_bytes() for p in lib.rglob("*.jpg")} == before


@pytest.mark.parametrize("body", [{"interval": 7}, {"collection": "../etc"}, {"delete_unknown": ["../x"]}])
async def test_bad_requests_are_refused(client, lib, frame, body):
    resp = await _show(client, **body)

    assert resp.status_code in (400, 404)
    assert frame.calls == []


async def test_folder_outside_the_allowed_places_is_refused(client, lib):
    resp = await client.put("/api/library/settings", json={"root": "/etc"})

    assert resp.status_code == 403
