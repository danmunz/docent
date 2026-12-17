"""Integration tests for API endpoints — async TestClient + respx for HTTP mocking."""
from __future__ import annotations

import json

import httpx
import pytest
import respx

import server


# ---------------------------------------------------------------------------
# Config endpoints
# ---------------------------------------------------------------------------

class TestConfigGet:
    async def test_no_file_returns_defaults(self, client):
        resp = await client.get("/api/ai/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider"] == "claude"
        assert data["use_google_vision"] is True
        assert data["claude"]["api_key"] == ""
        assert data["openai"]["model"] == "gpt-4.1"

    async def test_masks_all_api_keys(self, client, seed_ai_config):
        seed_ai_config(
            claude={"api_key": "sk-ant-test-key-1234ABCD"},
            openai={"api_key": "sk-openai-test-key-9999"},
            google_vision={"api_key": "AIzaSyABCDEFGHIJKLMNOP"},
        )
        resp = await client.get("/api/ai/config")
        data = resp.json()
        assert data["claude"]["api_key"] == "...ABCD"
        assert data["openai"]["api_key"] == "...9999"
        assert data["google_vision"]["api_key"] == "...MNOP"

    async def test_short_key_fully_masked(self, client, seed_ai_config):
        seed_ai_config(claude={"api_key": "abc"})
        resp = await client.get("/api/ai/config")
        assert resp.json()["claude"]["api_key"] == "****"


class TestConfigPut:
    async def test_updates_fields(self, client, seed_ai_config):
        seed_ai_config()
        resp = await client.put("/api/ai/config", json={
            "provider": "openai",
            "auto_analyze": True,
        })
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

        resp = await client.get("/api/ai/config")
        assert resp.json()["provider"] == "openai"
        assert resp.json()["auto_analyze"] is True

    async def test_masked_key_not_overwritten(self, client, seed_ai_config):
        seed_ai_config(claude={"api_key": "sk-ant-real-key-XYZW"})
        await client.put("/api/ai/config", json={
            "claude": {"api_key": "...XYZW"},
        })
        config = server._load_ai_config()
        assert config["claude"]["api_key"] == "sk-ant-real-key-XYZW"

    async def test_real_key_updates(self, client, seed_ai_config):
        seed_ai_config()
        await client.put("/api/ai/config", json={
            "openai": {"api_key": "sk-new-openai-key"},
        })
        config = server._load_ai_config()
        assert config["openai"]["api_key"] == "sk-new-openai-key"

    async def test_empty_model_keeps_saved_model(self, client, seed_ai_config):
        """Settings sends "" when its dropdown lacks the saved model."""
        seed_ai_config(claude={"model": "claude-sonnet-4-6"})
        await client.put("/api/ai/config", json={"claude": {"model": ""}})
        assert server._load_ai_config()["claude"]["model"] == "claude-sonnet-4-6"


class TestVisionTest:
    async def test_no_key_returns_no_key(self, client, seed_ai_config):
        seed_ai_config(google_vision={"api_key": ""})
        resp = await client.post("/api/ai/test-vision")
        assert resp.status_code == 200
        assert resp.json()["status"] == "no_key"

    @respx.mock
    async def test_ok_on_200(self, client, seed_ai_config):
        seed_ai_config(google_vision={"api_key": "test-gv-key-ok"})
        respx.post("https://vision.googleapis.com/v1/images:annotate").respond(
            200, json={"responses": [{}]}
        )
        resp = await client.post("/api/ai/test-vision")
        assert resp.json()["status"] == "ok"

    @respx.mock
    async def test_api_disabled_on_403(self, client, seed_ai_config):
        seed_ai_config(google_vision={"api_key": "test-gv-key-403"})
        respx.post("https://vision.googleapis.com/v1/images:annotate").respond(
            403, json={
                "error": {
                    "code": 403,
                    "message": "Cloud Vision API has not been used in project 12345",
                    "details": [{"links": [{"url": "https://console.developers.google.com/apis/api/vision.googleapis.com/overview?project=12345"}]}],
                }
            }
        )
        resp = await client.post("/api/ai/test-vision")
        data = resp.json()
        assert data["status"] == "api_disabled"
        assert "enable_url" not in data  # no "enableapi" in that URL
        assert "12345" in data["message"]

    @respx.mock
    async def test_api_disabled_with_enable_url(self, client, seed_ai_config):
        seed_ai_config(google_vision={"api_key": "test-gv-key-enable"})
        respx.post("https://vision.googleapis.com/v1/images:annotate").respond(
            403, json={
                "error": {
                    "code": 403,
                    "message": "Vision API disabled",
                    "details": [{"links": [{"url": "https://console.cloud.google.com/flows/enableapi?apiid=vision.googleapis.com&project=12345"}]}],
                }
            }
        )
        resp = await client.post("/api/ai/test-vision")
        data = resp.json()
        assert data["status"] == "api_disabled"
        assert "enableapi" in data["enable_url"]

    @respx.mock
    async def test_invalid_key_on_400(self, client, seed_ai_config):
        seed_ai_config(google_vision={"api_key": "bad-key"})
        respx.post("https://vision.googleapis.com/v1/images:annotate").respond(
            400, json={"error": {"code": 400, "message": "API key not valid"}}
        )
        resp = await client.post("/api/ai/test-vision")
        assert resp.json()["status"] == "invalid_key"

    @respx.mock
    async def test_body_key_used_over_saved(self, client, seed_ai_config):
        """Key in request body is used for testing (test-before-save flow)."""
        seed_ai_config(google_vision={"api_key": ""})  # nothing saved
        respx.post("https://vision.googleapis.com/v1/images:annotate").respond(
            200, json={"responses": [{}]}
        )
        resp = await client.post("/api/ai/test-vision", json={"api_key": "test-gv-unsaved-key"})
        assert resp.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# Collections CRUD
# ---------------------------------------------------------------------------

class TestCollections:
    async def test_create_collection(self, client):
        resp = await client.post("/api/collections", json={"name": "Favorites"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Favorites"
        assert data["content_ids"] == []
        assert "id" in data
        assert "created" in data

    async def test_list_collections(self, client):
        await client.post("/api/collections", json={"name": "A"})
        await client.post("/api/collections", json={"name": "B"})
        resp = await client.get("/api/collections")
        names = [c["name"] for c in resp.json()["collections"]]
        assert "A" in names
        assert "B" in names

    async def test_add_items_deduplicates(self, client):
        col = (await client.post("/api/collections", json={"name": "Test"})).json()
        cid = col["id"]
        await client.post(f"/api/collections/{cid}/items", json={"content_ids": ["X", "Y"]})
        resp = await client.post(f"/api/collections/{cid}/items", json={"content_ids": ["Y", "Z"]})
        assert resp.json()["content_ids"] == ["X", "Y", "Z"]

    async def test_remove_items(self, client):
        col = (await client.post("/api/collections", json={"name": "Test"})).json()
        cid = col["id"]
        await client.post(f"/api/collections/{cid}/items", json={"content_ids": ["A", "B", "C"]})
        resp = await client.request("DELETE", f"/api/collections/{cid}/items", json={"content_ids": ["B"]})
        assert resp.json()["content_ids"] == ["A", "C"]

    async def test_rename_collection(self, client):
        col = (await client.post("/api/collections", json={"name": "Old"})).json()
        resp = await client.put(f"/api/collections/{col['id']}", json={"name": "New"})
        assert resp.json()["name"] == "New"

    async def test_delete_collection_and_404(self, client):
        col = (await client.post("/api/collections", json={"name": "Gone"})).json()
        resp = await client.delete(f"/api/collections/{col['id']}")
        assert resp.json()["ok"] is True
        resp = await client.delete(f"/api/collections/{col['id']}")
        assert resp.status_code == 404

    async def test_deleting_a_collection_moves_its_drive_syncs_to_all(self, client, tmp_data_dir):
        col = (await client.post("/api/collections", json={"name": "Winter"})).json()
        other = (await client.post("/api/collections", json={"name": "Summer"})).json()
        syncs = {"api_key": "", "syncs": [
            {"id": "s1", "folder_id": "f1", "target": col["id"], "file_map": {}},
            {"id": "s2", "folder_id": "f2", "target": other["id"], "file_map": {}},
            {"id": "s3", "folder_id": "f3", "target": "all", "file_map": {}},
        ]}
        (tmp_data_dir / "drive_sync.json").write_text(json.dumps(syncs))
        resp = await client.delete(f"/api/collections/{col['id']}")
        assert resp.json() == {"ok": True, "syncs_moved": 1}
        saved = json.loads((tmp_data_dir / "drive_sync.json").read_text())
        assert [s["target"] for s in saved["syncs"]] == ["all", other["id"], "all"]


# ---------------------------------------------------------------------------
# Artwork metadata
# ---------------------------------------------------------------------------

class TestArtworkMeta:
    async def test_get_returns_stored(self, client, tmp_data_dir):
        meta = {"artwork": {"ID1": {"title": "Starry Night"}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        resp = await client.get("/api/artwork-meta")
        assert resp.json()["artwork"]["ID1"]["title"] == "Starry Night"

    async def test_put_creates_entry(self, client):
        resp = await client.put("/api/artwork-meta/NEW1", json={"title": "Test Art"})
        assert resp.status_code == 200
        assert resp.json()["meta"]["title"] == "Test Art"

    async def test_put_empty_title_skipped(self, client, tmp_data_dir):
        meta = {"artwork": {"ID1": {"title": "Keep This"}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        await client.put("/api/artwork-meta/ID1", json={"title": "  "})
        loaded = server._load_artwork_meta()
        assert loaded["artwork"]["ID1"]["title"] == "Keep This"

    async def test_put_unknown_key_ignored(self, client):
        resp = await client.put(
            "/api/artwork-meta/NEW2", json={"title": "Foo", "garbage": "x" * 1000}
        )
        assert resp.status_code == 200
        meta = resp.json()["meta"]
        assert meta["title"] == "Foo"
        assert "garbage" not in meta
        assert "garbage" not in server._load_artwork_meta()["artwork"]["NEW2"]

    async def test_put_favorite_round_trip(self, client):
        resp = await client.put("/api/artwork-meta/FAV1", json={"favorite": True})
        assert resp.status_code == 200
        assert resp.json()["meta"]["favorite"] is True
        assert server._load_artwork_meta()["artwork"]["FAV1"]["favorite"] is True

        resp = await client.put("/api/artwork-meta/FAV1", json={"favorite": False})
        assert resp.status_code == 200
        assert "favorite" not in resp.json()["meta"]
        assert "favorite" not in server._load_artwork_meta()["artwork"]["FAV1"]

    async def test_put_favorite_keeps_other_fields(self, client, tmp_data_dir):
        meta = {"artwork": {"ID1": {"title": "Keep This", "ai_meta": {"artist": "A"}}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        await client.put("/api/artwork-meta/ID1", json={"favorite": True})
        loaded = server._load_artwork_meta()["artwork"]["ID1"]
        assert loaded == {"title": "Keep This", "ai_meta": {"artist": "A"}, "favorite": True}

    async def test_put_favorite_must_be_boolean(self, client):
        resp = await client.put("/api/artwork-meta/FAV2", json={"favorite": "yes"})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# AI analysis (with respx)
# ---------------------------------------------------------------------------

CLAUDE_RESPONSE = {
    "content": [{"type": "text", "text": json.dumps({
        "title": "The Starry Night",
        "artist": "Vincent van Gogh",
        "year": "1889",
        "medium": "Oil on canvas",
        "school": "Post-Impressionism",
        "vibes": ["dreamy", "swirling", "nocturnal", "luminous", "contemplative"],
        "description": "A post-impressionist masterpiece.",
        "confidence": "high",
    })}],
    "usage": {"input_tokens": 500, "output_tokens": 100},
}


class TestAnalyze:
    async def test_batch_records_why_a_work_failed(self, client, tmp_data_dir, monkeypatch):
        """A failed look-up in a batch is noted on the work, as auto-analysis does (#88)."""
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps({"artwork": {"A1": {"title": "One"}}}))

        async def fail(content_id):
            raise server.HTTPException(400, "Claude API key not configured")

        monkeypatch.setattr(server, "_analyze_artwork", fail)
        resp = await client.post("/api/ai/analyze-batch", json={"content_ids": ["A1"], "force": True})
        assert resp.json()["failed"] == 1
        entry = json.loads((tmp_data_dir / "artwork_meta.json").read_text())["artwork"]["A1"]
        assert entry["ai_failed"] is True
        assert entry["ai_error"] == "Claude API key not configured"

    async def test_reanalysis_replaces_the_previous_answer(self, client, tmp_data_dir, monkeypatch, seed_ai_config):
        """Looking a work up again overwrites the old analysis and title (#71)."""
        seed_ai_config(claude={"api_key": "test-key-for-claude-1234"})
        (tmp_data_dir / ".cache" / "thumbnails" / "A1.jpg").write_bytes(b"\xff\xd8\xff\xe0fake")
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps({"artwork": {"A1": {
            "title": "Aeneas and the Sibyl - J. M. W. Turner",
            "ai_meta": {"title": "Aeneas and the Sibyl", "artist": "J. M. W. Turner"},
        }}}))

        async def answer(api_key, model, image_data, prompt):
            return {"title": "The Rape of Proserpine", "artist": "J. M. W. Turner", "confidence": "high"}

        monkeypatch.setattr(server, "_call_claude_vision", answer)
        resp = await client.post("/api/ai/analyze/A1")
        assert resp.json()["title"] == "The Rape of Proserpine - J. M. W. Turner"
        entry = json.loads((tmp_data_dir / "artwork_meta.json").read_text())["artwork"]["A1"]
        assert entry["ai_meta"]["title"] == "The Rape of Proserpine"

    async def test_photographer_credit_is_saved(self, client, tmp_data_dir, monkeypatch, seed_ai_config):
        """#110: the photographer a stock-photo filename names is kept as a credit."""
        seed_ai_config(claude={"api_key": "test-key-for-claude-1234"})
        (tmp_data_dir / ".cache" / "thumbnails" / "A2.jpg").write_bytes(b"\xff\xd8\xff\xe0fake")
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps({"artwork": {"A2": {
            "original_filename": "steve-a-johnson-LOnPLLM4rpQ-unsplash_cropped.jpg"}}}))

        async def answer(api_key, model, image_data, prompt):
            return {"title": "Untitled", "artist": "Unknown", "confidence": "low"}

        async def no_page(url):  # the photo's own Unsplash page isn't fetched in tests
            return {"status": "failed", "reason": "offline"}

        monkeypatch.setattr(server, "_call_claude_vision", answer)
        monkeypatch.setattr(server, "_fetch_link", no_page)
        await client.post("/api/ai/analyze/A2")
        entry = json.loads((tmp_data_dir / "artwork_meta.json").read_text())["artwork"]["A2"]
        assert entry["credit"] == {"name": "Steve A Johnson", "role": "photographer", "site": "Unsplash"}
        assert "credit" not in entry["ai_meta"]

    async def test_no_image_404(self, client, seed_ai_config):
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        resp = await client.post("/api/ai/analyze/MISSING")
        assert resp.status_code == 404

    @respx.mock
    async def test_claude_analysis(self, client, seed_ai_config, tmp_data_dir):
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        thumb = tmp_data_dir / ".cache" / "thumbnails" / "ART001.jpg"
        thumb.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")

        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json=CLAUDE_RESPONSE)
        )

        resp = await client.post("/api/ai/analyze/ART001")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["ai_meta"]["title"] == "The Starry Night"
        assert data["ai_meta"]["artist"] == "Vincent van Gogh"
        assert data["ai_meta"]["provider"] == "claude"
        assert data["ai_meta"]["vision_identified"] is False

    @respx.mock
    async def test_vision_plus_claude(self, client, seed_ai_config, tmp_data_dir):
        seed_ai_config(
            use_google_vision=True,
            claude={"api_key": "sk-ant-test-key-1234ZgAA"},
            google_vision={"api_key": "AIza-test-gv-key"},
        )
        thumb = tmp_data_dir / ".cache" / "thumbnails" / "ART002.jpg"
        thumb.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")

        respx.post("https://vision.googleapis.com/v1/images:annotate").mock(
            return_value=httpx.Response(200, json={
                "responses": [{"webDetection": {
                    "bestGuessLabels": [{"label": "The Starry Night"}],
                    "webEntities": [{"description": "Vincent van Gogh", "score": 1.5}],
                    "pagesWithMatchingImages": [{
                        "pageTitle": "The Starry Night (Vincent van Gogh) - Wikipedia",
                        "url": "https://en.wikipedia.org/wiki/The_Starry_Night"}],
                }}],
            })
        )
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json=CLAUDE_RESPONSE)
        )

        resp = await client.post("/api/ai/analyze/ART002")
        assert resp.status_code == 200
        ai = resp.json()["ai_meta"]
        assert ai["vision_identified"] is True
        assert ai["vision_hint"] == "strong"
        assert ai["vision_raw"]["pages"][0][0].startswith("https://en.wikipedia.org/")

    @respx.mock
    async def test_entity_only_hint_is_weak(self, client, seed_ai_config, tmp_data_dir):
        """#108: an entity hint is passed on as a mention, not "identified by Vision"."""
        seed_ai_config(
            use_google_vision=True,
            claude={"api_key": "test-key-for-claude-1234"},
            google_vision={"api_key": "AIza-test-gv-key"},
        )
        (tmp_data_dir / ".cache" / "thumbnails" / "ART003.jpg").write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        respx.post("https://vision.googleapis.com/v1/images:annotate").mock(
            return_value=httpx.Response(200, json={"responses": [{"webDetection": {
                "webEntities": [{"description": "Edward Hopper", "score": 0.9}],
                "pagesWithMatchingImages": [{"pageTitle": "Edward Hopper prints", "url": "https://shop.example/"}],
            }}]})
        )
        claude = respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json=CLAUDE_RESPONSE)
        )

        resp = await client.post("/api/ai/analyze/ART003")
        ai = resp.json()["ai_meta"]
        assert ai["vision_identified"] is False
        assert ai["vision_hint"] == "weak"
        sent = json.loads(claude.calls.last.request.content)["messages"][0]["content"][1]["text"]
        assert "results mention: Edward Hopper" in sent


# ---------------------------------------------------------------------------
# Atmosphere (with respx)
# ---------------------------------------------------------------------------

class TestAtmosphere:
    @respx.mock
    async def test_full_pipeline(self, client, seed_ai_config, tmp_data_dir):
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        meta = {"artwork": {
            "ART001": {
                "title": "Starry Night",
                "ai_meta": {
                    "description": "A swirling night sky.",
                    "vibes": ["dreamy", "nocturnal", "serene"],
                },
            },
            "ART002": {
                "title": "Water Lilies",
                "ai_meta": {
                    "description": "Peaceful pond reflections.",
                    "vibes": ["calm", "natural", "serene"],
                },
            },
            "ART003": {
                "title": "The Scream",
                "ai_meta": {
                    "description": "Existential anguish on a bridge.",
                    "vibes": ["anxious", "vivid", "dramatic"],
                },
            },
        }}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))

        respx.get("https://api.open-meteo.com/v1/forecast").mock(
            return_value=httpx.Response(200, json={
                "current": {
                    "temperature_2m": 18.5,
                    "relative_humidity_2m": 65,
                    "weather_code": 0,
                    "is_day": 0,
                    "wind_speed_10m": 5.2,
                },
                "current_units": {
                    "temperature_2m": "°C",
                    "wind_speed_10m": "km/h",
                },
            })
        )
        respx.get(url__startswith="https://api.weather.gov/").mock(
            return_value=httpx.Response(500)
        )

        ai_resp = json.dumps({
            "recommendations": [
                {"content_id": "ART001", "curator_note": "A perfect match for this evening.", "vibes_matched": ["dreamy", "nocturnal"]},
                {"content_id": "ART002", "curator_note": "Calm waters for a calm night.", "vibes_matched": ["calm", "serene"]},
                {"content_id": "ART003", "curator_note": "Contrast the stillness outside.", "vibes_matched": ["vivid", "dramatic"]},
            ]
        })
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json={
                "content": [{"text": ai_resp}],
                "usage": {"input_tokens": 200, "output_tokens": 150},
            })
        )

        resp = await client.post("/api/atmosphere", json={"lat": 40.7, "lng": -74.0})
        assert resp.status_code == 200
        data = resp.json()
        assert "recommendations" in data
        assert len(data["recommendations"]) == 3
        assert data["recommendations"][0]["content_id"] == "ART001"
        assert "curator_note" in data["recommendations"][0]
        assert "weather" in data

        # Verify history was recorded
        history = json.loads((tmp_data_dir / "atmosphere_history.json").read_text())
        assert len(history["recommendations"]) == 3

    @respx.mock
    async def test_fallback_padding(self, client, seed_ai_config, tmp_data_dir):
        """If LLM returns fewer than 3 valid picks, pad to 3."""
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        meta = {"artwork": {
            "ART001": {"title": "Starry Night", "ai_meta": {"description": "Sky.", "vibes": ["dreamy"]}},
            "ART002": {"title": "Water Lilies", "ai_meta": {"description": "Pond.", "vibes": ["calm"]}},
            "ART003": {"title": "The Scream", "ai_meta": {"description": "Bridge.", "vibes": ["anxious"]}},
        }}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))

        respx.get("https://api.open-meteo.com/v1/forecast").mock(
            return_value=httpx.Response(200, json={
                "current": {"temperature_2m": 20, "relative_humidity_2m": 50, "weather_code": 0, "is_day": 1, "wind_speed_10m": 3},
                "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h"},
            })
        )
        respx.get(url__startswith="https://api.weather.gov/").mock(return_value=httpx.Response(500))

        # LLM returns only 1 valid pick
        ai_resp = json.dumps({"recommendations": [
            {"content_id": "ART001", "curator_note": "Only one.", "vibes_matched": ["dreamy"]},
        ]})
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json={
                "content": [{"text": ai_resp}],
                "usage": {"input_tokens": 100, "output_tokens": 50},
            })
        )

        resp = await client.post("/api/atmosphere", json={"lat": 40.7, "lng": -74.0})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["recommendations"]) == 3
        assert data["recommendations"][0]["content_id"] == "ART001"
        # Padded entries should have curator notes
        for rec in data["recommendations"]:
            assert "curator_note" in rec
            assert "content_id" in rec

    @respx.mock
    async def test_dedup_repeated_ids(self, client, seed_ai_config, tmp_data_dir):
        """LLM returns the same content_id twice; response should deduplicate and pad."""
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        meta = {"artwork": {
            "A1": {"title": "Art 1", "ai_meta": {"description": "D1.", "vibes": ["v1"]}},
            "A2": {"title": "Art 2", "ai_meta": {"description": "D2.", "vibes": ["v2"]}},
            "A3": {"title": "Art 3", "ai_meta": {"description": "D3.", "vibes": ["v3"]}},
        }}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))

        respx.get("https://api.open-meteo.com/v1/forecast").mock(
            return_value=httpx.Response(200, json={
                "current": {"temperature_2m": 18, "relative_humidity_2m": 50, "weather_code": 0, "is_day": 1, "wind_speed_10m": 5},
                "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h"},
            })
        )
        respx.get(url__startswith="https://api.weather.gov/").mock(return_value=httpx.Response(500))

        # LLM returns A1 twice — second occurrence should be skipped
        ai_resp = json.dumps({"recommendations": [
            {"content_id": "A1", "curator_note": "First.", "vibes_matched": ["v1"]},
            {"content_id": "A1", "curator_note": "Duplicate.", "vibes_matched": ["v1"]},
            {"content_id": "A2", "curator_note": "Second.", "vibes_matched": ["v2"]},
        ]})
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json={
                "content": [{"text": ai_resp}],
                "usage": {"input_tokens": 100, "output_tokens": 100},
            })
        )

        resp = await client.post("/api/atmosphere", json={"lat": 40.7, "lng": -74.0})
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["recommendations"]) == 3
        ids = [r["content_id"] for r in data["recommendations"]]
        assert len(set(ids)) == 3, f"Expected 3 unique IDs, got {ids}"

    @respx.mock
    async def test_history_persistence(self, client, seed_ai_config, tmp_data_dir):
        """Verify atmosphere history JSON is written and accumulates."""
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        meta = {"artwork": {
            "A1": {"title": "Art 1", "ai_meta": {"description": "D1.", "vibes": ["v1"]}},
            "A2": {"title": "Art 2", "ai_meta": {"description": "D2.", "vibes": ["v2"]}},
            "A3": {"title": "Art 3", "ai_meta": {"description": "D3.", "vibes": ["v3"]}},
        }}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))

        respx.get("https://api.open-meteo.com/v1/forecast").mock(
            return_value=httpx.Response(200, json={
                "current": {"temperature_2m": 22, "relative_humidity_2m": 40, "weather_code": 1, "is_day": 1, "wind_speed_10m": 8},
                "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h"},
            })
        )
        respx.get(url__startswith="https://api.weather.gov/").mock(return_value=httpx.Response(500))

        ai_resp = json.dumps({"recommendations": [
            {"content_id": "A1", "curator_note": "Note 1.", "vibes_matched": ["v1"]},
            {"content_id": "A2", "curator_note": "Note 2.", "vibes_matched": ["v2"]},
            {"content_id": "A3", "curator_note": "Note 3.", "vibes_matched": ["v3"]},
        ]})
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json={
                "content": [{"text": ai_resp}],
                "usage": {"input_tokens": 100, "output_tokens": 100},
            })
        )

        assert not (tmp_data_dir / "atmosphere_history.json").exists()
        await client.post("/api/atmosphere", json={"lat": 51.5, "lng": -0.1})

        history = json.loads((tmp_data_dir / "atmosphere_history.json").read_text())
        assert len(history["recommendations"]) == 3
        assert all("timestamp" in r for r in history["recommendations"])

    @respx.mock
    async def test_no_analyzed_artwork_400(self, client, seed_ai_config):
        # Weather is looked up before the artwork check. Without a mock this
        # called the real weather services, and a slow reply in CI made it
        # answer 502 instead.
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        respx.get("https://api.open-meteo.com/v1/forecast").mock(
            return_value=httpx.Response(200, json={
                "current": {
                    "temperature_2m": 18.5,
                    "relative_humidity_2m": 65,
                    "weather_code": 0,
                    "is_day": 0,
                    "wind_speed_10m": 5.2,
                },
                "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h"},
            })
        )
        resp = await client.post("/api/atmosphere", json={"lat": 40.7, "lng": -74.0})
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Usage endpoint
# ---------------------------------------------------------------------------

class TestUsage:
    async def test_returns_cost(self, client, tmp_data_dir):
        from datetime import datetime, timezone
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        usage = {"monthly": {month: {
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "calls": 10,
            "by_model": {"claude-sonnet-5": {
                "input_tokens": 1_000_000,
                "output_tokens": 1_000_000,
                "calls": 10,
            }},
        }}}
        (tmp_data_dir / "api_usage.json").write_text(json.dumps(usage))
        resp = await client.get("/api/ai/usage")
        assert resp.status_code == 200
        data = resp.json()
        assert data["estimated_cost_usd"] == 12.0  # Sonnet 5: 1M * $2 + 1M * $10
        assert data["calls"] == 10


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

class TestErrors:
    async def test_missing_collection_name_400(self, client):
        resp = await client.post("/api/collections", json={"name": ""})
        assert resp.status_code == 400

    async def test_nonexistent_collection_404(self, client):
        resp = await client.delete("/api/collections/nonexistent-id")
        assert resp.status_code == 404

    async def test_missing_lat_lng_400(self, client, seed_ai_config):
        seed_ai_config(claude={"api_key": "sk-ant-test-key-1234ZgAA"})
        resp = await client.post("/api/atmosphere", json={})
        assert resp.status_code == 400

    async def test_no_api_key_400(self, client, tmp_data_dir):
        thumb = tmp_data_dir / ".cache" / "thumbnails" / "ART099.jpg"
        thumb.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        resp = await client.post("/api/ai/analyze/ART099")
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Health endpoint (#19)
# ---------------------------------------------------------------------------

class TestHealth:
    async def test_health_returns_ok(self, client):
        resp = await client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] in ("ok", "degraded")
        assert "version" in data
        assert "uptime_seconds" in data
        assert "data_files" in data

    async def test_health_reports_corrupt_file(self, client, tmp_data_dir):
        (tmp_data_dir / "collections.json").write_text("{broken!!!")
        resp = await client.get("/health")
        assert resp.status_code == 503
        data = resp.json()
        assert data["data_files"]["collections"] == "corrupt"
        assert data["status"] == "error"

    async def test_health_reports_missing_files(self, client):
        resp = await client.get("/health")
        data = resp.json()
        assert data["data_files"]["collections"] == "missing"

    async def test_health_reports_the_package_version(self, client):
        import re
        from pathlib import Path

        # A regex rather than tomllib, which needs Python 3.11 (pyproject allows 3.10).
        pyproject = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text()
        match = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
        assert match, "no version line in pyproject.toml"
        assert server.__version__ == match.group(1)
        resp = await client.get("/health")
        assert resp.json()["version"] == server.__version__


# ---------------------------------------------------------------------------
# Thumbnail batch fallback (#67)
# ---------------------------------------------------------------------------

class TestThumbnailBatchFallback:
    async def test_batch_success_no_fallback(self, client, mock_tv, tmp_data_dir):
        """When get_thumbnail_list succeeds, fallback should be False."""
        mock_tv.get_thumbnail_list.return_value = {
            "ART001": b"\xff\xd8\xff\xe0thumb1",
        }
        resp = await client.post("/api/thumbnails", json={"content_ids": ["ART001"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["fallback"] is False
        assert "ART001" in data["thumbnails"]
        assert data["missing"] == []

    async def test_batch_failure_falls_back_to_background_prefetch(self, client, thumbnail_mock, tmp_data_dir, monkeypatch):
        """When get_thumbnail_list fails, response returns immediately with
        fallback=True and missing IDs; a background task prefetches them."""
        thumbnail_mock.return_value = b"\xff\xd8\xff\xe0thumb-individual"
        # Speed up inter-fetch delays in tests
        monkeypatch.setattr(server, "_BATCH_THUMB_COOLDOWN", 0.1)

        resp = await client.post("/api/thumbnails", json={"content_ids": ["ART001", "ART002"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["fallback"] is True
        # Thumbnails are NOT in the immediate response — they'll be
        # prefetched in the background and served from cache on retry.
        assert data["missing"] == ["ART001", "ART002"]

        # Poll for background prefetch to complete (avoids fixed-sleep flakiness)
        import asyncio
        for _ in range(40):
            await asyncio.sleep(0.1)
            resp2 = await client.post("/api/thumbnails", json={"content_ids": ["ART001", "ART002"]})
            data2 = resp2.json()
            if "ART001" in data2["thumbnails"] and "ART002" in data2["thumbnails"]:
                break
        assert "ART001" in data2["thumbnails"]
        assert "ART002" in data2["thumbnails"]
        assert data2["missing"] == []

    async def test_partial_fallback_results(self, client, thumbnail_mock, tmp_data_dir, monkeypatch):
        """When batch fails, missing IDs are prefetched in background.
        IDs that the TV can't fetch remain missing even after retry."""
        # Speed up inter-fetch delays in tests
        monkeypatch.setattr(server, "_BATCH_THUMB_COOLDOWN", 0.1)

        def _get_thumb(cid):
            if cid == "ART001":
                return b"\xff\xd8\xff\xe0thumb1"
            raise Exception("TV busy")

        thumbnail_mock.side_effect = _get_thumb

        resp = await client.post("/api/thumbnails", json={"content_ids": ["ART001", "ART002"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["fallback"] is True
        assert data["missing"] == ["ART001", "ART002"]

        # Poll for background prefetch to complete (avoids fixed-sleep flakiness)
        import asyncio
        for _ in range(40):
            await asyncio.sleep(0.1)
            resp2 = await client.post("/api/thumbnails", json={"content_ids": ["ART001", "ART002"]})
            data2 = resp2.json()
            if "ART001" in data2["thumbnails"]:
                break
        # ART001 was cached by background task, ART002 still fails
        assert "ART001" in data2["thumbnails"]
        assert "ART002" not in data2["thumbnails"]
        assert data2["missing"] == ["ART002"]

    async def test_cached_ids_skip_tv(self, client, mock_tv, tmp_data_dir):
        """Cached thumbnails should be returned without hitting the TV."""
        thumb_dir = tmp_data_dir / ".cache" / "thumbnails"
        (thumb_dir / "ART001.jpg").write_bytes(b"\xff\xd8\xff\xe0cached")

        resp = await client.post("/api/thumbnails", json={"content_ids": ["ART001"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["fallback"] is False
        assert "ART001" in data["thumbnails"]
        mock_tv.get_thumbnail_list.assert_not_called()
        mock_tv.get_thumbnail.assert_not_called()

    async def test_retry_endpoint_resets_circuit_breaker(self, client, thumbnail_mock, tmp_data_dir, monkeypatch):
        """POST /api/thumbnails/retry resets the circuit breaker and schedules prefetch."""
        import time
        # Simulate a recent failure so circuit breaker is tripped
        server._batch_thumb_last_failure = time.monotonic()
        monkeypatch.setattr(server, "_BATCH_THUMB_COOLDOWN", 60)

        # Confirm circuit breaker is active (would skip batch)
        assert time.monotonic() - server._batch_thumb_last_failure < 60

        thumbnail_mock.return_value = b"\xff\xd8\xff\xe0thumb"
        resp = await client.post("/api/thumbnails/retry", json={"content_ids": ["ART001"]})
        assert resp.status_code == 200
        data = resp.json()
        assert data["scheduled"] == 1
        # Circuit breaker should be reset
        assert server._batch_thumb_last_failure is None


class TestPrefetchTimeout:
    async def test_prefetch_uses_default_timeout(self, monkeypatch):
        """_prefetch_thumbnails must NOT pass a short timeout to _tv_op.

        The D2D socket protocol needs the full default timeout (TV_TIMEOUT + 8)
        to complete.  A previous 5-second timeout caused 100% prefetch failure.
        """
        captured_kwargs = {}

        async def fake_tv_op(fn, *, attempts=None, timeout=None):
            captured_kwargs["attempts"] = attempts
            captured_kwargs["timeout"] = timeout
            return b"\xff\xd8\xff\xe0thumb"

        monkeypatch.setattr(server, "_tv_op", fake_tv_op)
        monkeypatch.setattr(server, "_save_thumbnail", lambda *a: None)

        server._thumb_prefetch_running = True
        await server._prefetch_thumbnails(["ART001"])

        assert captured_kwargs["attempts"] == 1
        # timeout must be None (uses _tv_op default), NOT a short value
        assert captured_kwargs["timeout"] is None, (
            f"Prefetch passed timeout={captured_kwargs['timeout']}; "
            "should use default (None) so _tv_op applies TV_TIMEOUT + 8"
        )

    async def test_prefetch_no_short_timeout_constant(self):
        """The _PREFETCH_TIMEOUT constant must not exist — it caused
        100% failure on the D2D socket protocol."""
        assert not hasattr(server, "_PREFETCH_TIMEOUT"), (
            "_PREFETCH_TIMEOUT still exists in server.py; it was removed "
            "because 5s is too short for D2D thumbnail transfers"
        )


class TestPrefetchPriority:
    """A large library's prefetch takes hundreds of thumbnails in TV order;
    the ones on screen must not wait behind all of them (#67, #90)."""

    @staticmethod
    def _fake_tv(monkeypatch, order, fail=(), on_call=None):
        async def fake_tv_op(fn, *, attempts=None, timeout=None):
            cid = fn.__defaults__[0]
            order.append(cid)
            if on_call:
                on_call(cid)
            if cid in fail:
                raise ConnectionError("socket closed")
            return b"\xff\xd8thumb"
        monkeypatch.setattr(server, "_tv_op", fake_tv_op)
        monkeypatch.setattr(server, "_PREFETCH_INTER_DELAY", 0)
        monkeypatch.setattr(server, "_PREFETCH_BACKOFF", 0)

    async def test_wanted_thumbnails_go_next(self, monkeypatch, tmp_data_dir):
        order = []
        self._fake_tv(monkeypatch, order, on_call=lambda cid: cid == "A1" and server._want_thumbnails(["A4", "A3"]))
        server._thumb_prefetch_running = True
        await server._prefetch_thumbnails(["A1", "A2", "A3", "A4", "A5"])
        assert order == ["A1", "A4", "A3", "A2", "A5"]
        assert server._thumb_prefetch_in_progress == set()

    async def test_wanted_after_start_is_fetched_too(self, monkeypatch, tmp_data_dir):
        # A work uploaded meanwhile wasn't in the startup list.
        order = []
        self._fake_tv(monkeypatch, order, on_call=lambda cid: cid == "A1" and server._want_thumbnails(["NEW1"]))
        server._thumb_prefetch_running = True
        await server._prefetch_thumbnails(["A1", "A2"])
        assert order == ["A1", "NEW1", "A2"]
        assert server._get_cached_thumbnail("NEW1")

    async def test_batch_reports_queued_thumbnails_as_pending(self, client, monkeypatch, tmp_data_dir):
        import time
        server._batch_thumb_last_failure = time.monotonic()  # the TV rejects the list call
        server._thumb_prefetch_running = True
        server._thumb_prefetch_in_progress.update({"A1", "A2", "A3"})
        resp = await client.post("/api/thumbnails", json={"content_ids": ["A3", "B9"]})
        data = resp.json()
        assert data["fallback"] is True
        assert sorted(data["pending"]) == ["A3", "B9"]
        assert server._thumb_prefetch_wanted[-1] == "A3"  # popped first

    async def test_a_failed_thumbnail_is_not_pending_again(self, client, monkeypatch, tmp_data_dir):
        # Otherwise the page would wait for it forever instead of offering a retry.
        import time
        server._batch_thumb_last_failure = time.monotonic()
        server._thumb_prefetch_running = True
        server._thumb_prefetch_tried.add("A2")
        resp = await client.post("/api/thumbnails", json={"content_ids": ["A2"]})
        assert resp.json()["pending"] == []

    async def test_retry_all_puts_failed_ones_back_in_a_running_prefetch(self, client, tmp_data_dir):
        server._thumb_prefetch_running = True
        server._thumb_prefetch_tried.add("A2")
        resp = await client.post("/api/thumbnails/retry", json={"content_ids": ["A2"]})
        assert resp.json() == {"scheduled": 1}
        assert server._thumb_prefetch_wanted == ["A2"]
        assert "A2" in server._thumb_prefetch_in_progress

    async def test_nothing_stays_pending_after_the_run(self, monkeypatch, tmp_data_dir):
        order = []
        # A2 fails; the page then asks for it again during the same run.
        self._fake_tv(monkeypatch, order, fail={"A2"},
                      on_call=lambda cid: cid == "A3" and server._want_thumbnails(["A2"]))
        server._thumb_prefetch_running = True
        await server._prefetch_thumbnails(["A1", "A2", "A3"])
        assert order == ["A1", "A2", "A3"]
        assert server._thumb_prefetch_in_progress == set()
        assert server._thumb_prefetch_wanted == []
        assert server._thumb_prefetch_running is False


class TestThumbnailDiag:
    async def test_diag_returns_expected_fields(self, client, tmp_data_dir):
        resp = await client.get("/api/thumbnails/diag")
        assert resp.status_code == 200
        data = resp.json()
        assert "cached_thumbnails" in data
        assert "total_artworks" in data
        assert "prefetch_running" in data
        assert "prefetch_in_progress_count" in data
        assert "circuit_breaker_active" in data
        assert "circuit_breaker_seconds_remaining" in data

    async def test_diag_reflects_cached_files(self, client, tmp_data_dir):
        thumb_dir = tmp_data_dir / ".cache" / "thumbnails"
        thumb_dir.mkdir(parents=True, exist_ok=True)
        (thumb_dir / "ART001.jpg").write_bytes(b"\xff\xd8")
        (thumb_dir / "ART002.jpg").write_bytes(b"\xff\xd8")
        resp = await client.get("/api/thumbnails/diag")
        data = resp.json()
        assert data["cached_thumbnails"] == 2

    async def test_diag_circuit_breaker_status(self, client, tmp_data_dir):
        import time
        server._batch_thumb_last_failure = time.monotonic()
        resp = await client.get("/api/thumbnails/diag")
        data = resp.json()
        assert data["circuit_breaker_active"] is True
        assert data["circuit_breaker_seconds_remaining"] > 0


# ---------------------------------------------------------------------------
# Previews (larger images for the hero, details and full screen)
# ---------------------------------------------------------------------------

class TestPreview:
    async def test_serves_cached_original(self, client, tmp_data_dir):
        orig = tmp_data_dir / ".cache" / "originals" / "ART001.jpg"
        orig.write_bytes(b"\xff\xd8\xff\xe0big-original")
        thumb = tmp_data_dir / ".cache" / "thumbnails" / "ART001.jpg"
        thumb.write_bytes(b"\xff\xd8\xff\xe0small-thumb")

        resp = await client.get("/api/preview/ART001")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"
        assert resp.content == b"\xff\xd8\xff\xe0big-original"

    async def test_falls_back_to_thumbnail(self, client, tmp_data_dir):
        thumb = tmp_data_dir / ".cache" / "thumbnails" / "ART002.jpg"
        thumb.write_bytes(b"\xff\xd8\xff\xe0small-thumb")

        resp = await client.get("/api/preview/ART002")
        assert resp.status_code == 200
        assert resp.content == b"\xff\xd8\xff\xe0small-thumb"

    async def test_rejects_bad_content_id(self, client):
        resp = await client.get("/api/preview/..%2Fsecrets")
        assert resp.status_code in (400, 404)


# ---------------------------------------------------------------------------
# Hand-edited details
# ---------------------------------------------------------------------------

class TestUserMeta:
    async def test_saved_beside_the_analysis(self, client, tmp_data_dir):
        meta = {"artwork": {"ID1": {"title": "Old - Someone", "ai_meta": {"artist": "Someone"}}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        resp = await client.put("/api/artwork-meta/ID1", json={"user_meta": {
            "title": "  Kitchen, Morning ", "artist": "Grandma", "year": "", "description": "Line one\r\nLine two",
        }})
        assert resp.status_code == 200
        saved = server._load_artwork_meta()["artwork"]["ID1"]
        assert saved["user_meta"] == {
            "title": "Kitchen, Morning", "artist": "Grandma", "description": "Line one\nLine two",
        }
        assert saved["ai_meta"] == {"artist": "Someone"}
        assert saved["title"] == "Kitchen, Morning"

    async def test_empty_edit_clears_overrides(self, client, tmp_data_dir):
        meta = {"artwork": {"ID1": {"title": "T", "user_meta": {"artist": "Grandma"}}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        resp = await client.put("/api/artwork-meta/ID1", json={"user_meta": {"artist": " "}})
        assert resp.status_code == 200
        assert "user_meta" not in server._load_artwork_meta()["artwork"]["ID1"]

    async def test_emptying_a_hand_title_brings_back_docents(self, client, tmp_data_dir):
        # "Empty a field to go back to Docent's version" covers the plain title
        # too, since sorting, grouping and Atmosphere read that one.
        meta = {"artwork": {
            "ID1": {"title": "Nighthawks - Edward Hopper",
                    "ai_meta": {"title": "Nighthawks", "artist": "Edward Hopper"}},
            "ID2": {"title": "IMG_0042", "original_filename": "IMG_0042.jpg"},
        }}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        for cid in ("ID1", "ID2"):
            await client.put(f"/api/artwork-meta/{cid}", json={"user_meta": {"title": "Mine", "artist": "Me"}})
            assert server._load_artwork_meta()["artwork"][cid]["title"] == "Mine"
            resp = await client.put(f"/api/artwork-meta/{cid}", json={"user_meta": {"title": "", "artist": "Me"}})
            assert resp.status_code == 200
        saved = server._load_artwork_meta()["artwork"]
        assert saved["ID1"]["title"] == "Nighthawks - Edward Hopper"
        assert saved["ID1"]["user_meta"] == {"artist": "Me"}
        assert saved["ID2"]["title"] == "IMG_0042"

    async def test_emptying_a_hand_title_with_nothing_to_restore_drops_it(self, client, tmp_data_dir):
        # No analysis title and no file name: the emptied title must not linger.
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps({"artwork": {"ID3": {}}}))
        await client.put("/api/artwork-meta/ID3", json={"user_meta": {"title": "Mine", "year": "1999"}})
        await client.put("/api/artwork-meta/ID3", json={"user_meta": {"title": "", "year": "1999"}})
        saved = server._load_artwork_meta()["artwork"]["ID3"]
        assert "title" not in saved
        assert saved["user_meta"] == {"year": "1999"}

    async def test_an_edit_without_a_hand_title_leaves_the_title_alone(self, client, tmp_data_dir):
        # A title renamed in v1 (no user_meta) is kept when only the artist changes.
        meta = {"artwork": {"ID1": {"title": "Renamed in v1", "ai_meta": {"title": "Nighthawks"}}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        await client.put("/api/artwork-meta/ID1", json={"user_meta": {"artist": "Me"}})
        await client.put("/api/artwork-meta/ID1", json={"user_meta": {}})
        assert server._load_artwork_meta()["artwork"]["ID1"]["title"] == "Renamed in v1"

    @pytest.mark.parametrize("bad", [
        "not an object",
        {"wikipedia_url": "https://example.org"},
        {"artist": 7},
        {"artist": "x" * 201},
        {"description": "x" * 2001},
        {"description": "bell\x07"},
    ])
    async def test_rejects_bad_input(self, client, bad):
        resp = await client.put("/api/artwork-meta/ID1", json={"user_meta": bad})
        assert resp.status_code == 400
        assert "ID1" not in server._load_artwork_meta()["artwork"]

    @respx.mock
    async def test_reanalysis_keeps_a_hand_written_title(self, client, seed_ai_config, tmp_data_dir):
        seed_ai_config(claude={"api_key": "sk-" + "ant-test-key-1234ZgAA"})
        (tmp_data_dir / ".cache" / "thumbnails" / "ART9.jpg").write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        await client.put("/api/artwork-meta/ART9", json={"user_meta": {"title": "Mine"}})
        respx.post("https://api.anthropic.com/v1/messages").mock(
            return_value=httpx.Response(200, json=CLAUDE_RESPONSE)
        )
        resp = await client.post("/api/ai/analyze/ART9")
        assert resp.status_code == 200
        saved = server._load_artwork_meta()["artwork"]["ART9"]
        assert saved["title"] == "Mine"
        assert saved["user_meta"] == {"title": "Mine"}
        assert saved["ai_meta"]["title"] == "The Starry Night"


async def test_page_is_revalidated_on_every_load(client):
    """After an upgrade the browser must fetch the new page, not a cached one."""
    resp = await client.get("/")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-cache"
    assert "<html" in resp.text.lower()


async def test_atmosphere_cards_use_the_clean_title(client):
    """The stored plain title is "Title - Artist"; the card shows the artist
    on its own line, so its heading uses the details' title."""
    html = (await client.get("/")).text
    assert "const title = info.title || rec.artwork_title;" in html


@respx.mock
async def test_drive_key_stays_out_of_the_log(caplog):
    """The Drive API takes its key as a URL parameter, and httpx logs every
    request URL at INFO. People paste this log into bug reports."""
    import logging

    respx.get("https://www.googleapis.com/drive/v3/files/folder123").respond(json={"name": "Prints"})
    caplog.set_level(logging.INFO)
    assert await server._drive_get_folder_name("folder123", "AIzaSECRETKEY") == "Prints"
    assert "AIzaSECRETKEY" not in caplog.text


async def test_thumbnail_batch_is_tried_right_after_boot(client, mock_tv, monkeypatch):
    """time.monotonic() counts from boot on Linux. Docent started by a home
    server at boot must still try the TV's batch call, not act as though
    it failed a moment ago."""
    import time

    monkeypatch.setattr(time, "monotonic", lambda: 5.0)
    mock_tv.get_thumbnail_list.return_value = {"ART001.jpg": b"\xff\xd8\xff\xe0thumb1"}
    data = (await client.post("/api/thumbnails", json={"content_ids": ["ART001"]})).json()
    assert data["fallback"] is False
    assert "ART001" in data["thumbnails"]
    diag = (await client.get("/api/thumbnails/diag")).json()
    assert diag["circuit_breaker_active"] is False
    assert diag["circuit_breaker_seconds_remaining"] == 0


async def test_cancelling_a_tv_call_is_not_lost(monkeypatch):
    """On Python 3.10 and 3.11, asyncio.wait_for drops a cancellation that
    lands as the awaited call finishes (cpython gh-86296). A cancelled
    background prefetch then carried on into its five-minute retry sleep, so
    stopping Docent could hang for minutes."""
    import asyncio
    import threading
    import time
    from unittest.mock import MagicMock

    monkeypatch.setattr(server, "_ensure_tv_connection", lambda: MagicMock())
    ran = threading.Event()

    def job(art):
        ran.set()
        return "done"

    task = asyncio.create_task(server._tv_op(job, attempts=1, timeout=5))
    while not ran.is_set():
        await asyncio.sleep(0)
    time.sleep(0.05)  # hold the loop: the call has finished before the cancel is seen
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
