"""Upgrading from v1.5.x: the data a v1 install left behind works in v2 as is.

v2 changes no file format. It adds two optional keys to an artwork entry
("favorite" and "user_meta") and reads everything else as v1 wrote it. These
tests load a v1.5.2-shaped data directory and check that nothing is lost,
nothing needs rewriting, and v2's own writes only add.
"""
from __future__ import annotations

import json

import pytest

import server

V1_ARTWORK_META = {
    "artwork": {
        "MY_F0001": {
            "title": "The Starry Night - Vincent van Gogh",
            "original_filename": "starry.jpg",
            "width": 3840, "height": 2160,
            "uploaded_at": "2026-05-20T18:20:00+00:00",
            "ai_meta": {
                "title": "The Starry Night", "artist": "Vincent van Gogh", "year": "1889",
                "medium": "Oil on canvas", "school": "Post-Impressionism", "vibes": ["dreamy", "swirling"],
                "description": "A night sky.", "confidence": "high",
                "analyzed_at": "2026-05-20T18:21:00+00:00", "provider": "claude",
                "model": "claude-sonnet-4-20250514", "vision_identified": True, "vision_error": None,
            },
        },
        "MY_F0002": {"title": "IMG_4392", "crop_box": [0, 120, 4000, 2370], "width": 4000, "height": 3000},
        "MY_F0003": {"title": "Untitled", "ai_failed": True, "ai_error": "Claude API key not configured"},
        "MY_F0004": {"title": "Water Lilies", "source": "google_drive", "drive_file_id": "abc"},
    }
}
V1_COLLECTIONS = {"collections": [
    {"id": "c1", "name": "Favorites", "content_ids": ["MY_F0001"], "created": "2026-05-20T18:28:02+00:00"},
    {"id": "c2", "name": "Classical Art", "content_ids": ["MY_F0001", "MY_F0004"], "created": "2026-05-21T10:00:00+00:00"},
]}
V1_AI_CONFIG = {
    "provider": "claude", "auto_analyze": True, "opus_fallback": False, "use_google_vision": True,
    "claude": {"api_key": "v1-claude-key-1234", "model": "claude-sonnet-4-6"},
    "openai": {"api_key": "", "model": "gpt-4.1"},
    "google_vision": {"api_key": "v1-vision-key-5678"},
}
V1_API_USAGE = {"monthly": {"2026-05": {"input_tokens": 76331, "output_tokens": 33290, "calls": 113,
                                       "by_model": {"claude-sonnet-4-20250514": {"input_tokens": 75752, "output_tokens": 33161, "calls": 112}}}}}
V1_ATMOSPHERE = {"recommendations": [{"content_id": "MY_F0001", "timestamp": "2026-06-04T11:59:01+00:00"}]}


@pytest.fixture
def v1_data(tmp_data_dir):
    files = {
        "artwork_meta.json": V1_ARTWORK_META,
        "collections.json": V1_COLLECTIONS,
        "ai_config.json": V1_AI_CONFIG,
        "api_usage.json": V1_API_USAGE,
        "atmosphere_history.json": V1_ATMOSPHERE,
    }
    for name, data in files.items():
        (tmp_data_dir / name).write_text(json.dumps(data, indent=2))
    (tmp_data_dir / ".cache" / "thumbnails" / "MY_F0001.jpg").write_bytes(b"\xff\xd8\xff\xe0thumb")
    (tmp_data_dir / ".cache" / "originals" / "MY_F0001.jpg").write_bytes(b"\xff\xd8\xff\xe0orig")
    return tmp_data_dir


def _snapshot(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


async def test_v1_data_reads_unchanged(client, v1_data):
    before = _snapshot(v1_data)

    assert (await client.get("/health")).json()["status"] in ("ok", "degraded")
    assert (await client.get("/api/artwork-meta")).json() == V1_ARTWORK_META
    assert (await client.get("/api/collections")).json() == V1_COLLECTIONS
    usage = (await client.get("/api/ai/usage")).json()
    assert usage
    config = (await client.get("/api/ai/config")).json()
    assert config["claude"]["api_key"] == "...1234"
    assert config["google_vision"]["api_key"] == "...5678"
    assert (await client.get("/api/preview/MY_F0001")).content == b"\xff\xd8\xff\xe0orig"

    # Reading migrates nothing in place: every file is byte-for-byte as v1 left it.
    assert _snapshot(v1_data) == before


async def test_v2_writes_only_add(client, v1_data):
    await client.put("/api/artwork-meta/MY_F0001", json={"favorite": True})
    await client.put("/api/artwork-meta/MY_F0002", json={"user_meta": {"title": "Grandma's garden", "artist": "June"}})

    meta = json.loads((v1_data / "artwork_meta.json").read_text())["artwork"]
    v1 = V1_ARTWORK_META["artwork"]
    # Every key v1 wrote is still there with its value.
    for cid, entry in v1.items():
        for key, value in entry.items():
            if not (cid == "MY_F0002" and key == "title"):
                assert meta[cid][key] == value, (cid, key)
    assert meta["MY_F0001"]["favorite"] is True
    assert meta["MY_F0002"]["user_meta"] == {"title": "Grandma's garden", "artist": "June"}
    # The plain title follows a hand-written one, so v1 (on a rollback) shows it too.
    assert meta["MY_F0002"]["title"] == "Grandma's garden"
    # Collections are untouched, including a v1 collection that happens to be named Favorites.
    assert json.loads((v1_data / "collections.json").read_text()) == V1_COLLECTIONS


async def test_saving_twice_is_idempotent(client, v1_data):
    body = {"user_meta": {"title": "Grandma's garden"}, "favorite": True}
    await client.put("/api/artwork-meta/MY_F0002", json=body)
    once = (v1_data / "artwork_meta.json").read_text()
    await client.put("/api/artwork-meta/MY_F0002", json=body)
    assert (v1_data / "artwork_meta.json").read_text() == once


async def test_retired_model_in_v1_config_is_migrated_on_read(client, tmp_data_dir):
    """v1.5.1 moved configs off retired Claude models; v2 keeps doing so."""
    cfg = dict(V1_AI_CONFIG, claude={"api_key": "v1-claude-key-1234", "model": "claude-3-5-sonnet-20241022"})
    (tmp_data_dir / "ai_config.json").write_text(json.dumps(cfg))
    model = (await client.get("/api/ai/config")).json()["claude"]["model"]
    assert model != "claude-3-5-sonnet-20241022"
    assert model in server.MODEL_PRICING
