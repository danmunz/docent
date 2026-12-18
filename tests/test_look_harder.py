"""Look harder (#112): a web search for one work, optionally from a link the
person gives. Claude's streamed response is mocked with respx as server-sent
events; DNS is patched so links resolve to a public address."""

import asyncio
import io
import json

import httpx
import pytest
import respx
from PIL import Image

import server

PUBLIC_IP = "93.184.216.34"
CLAUDE = "https://api.anthropic.com/v1/messages"
VISION = "https://vision.googleapis.com/v1/images:annotate"


@pytest.fixture(autouse=True)
def fresh_jobs(monkeypatch):
    monkeypatch.setattr(server, "_look_jobs", {})


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    hosts = {"internal.example": ["10.0.0.5"]}

    async def resolve(host, port):
        return hosts.get(host, [PUBLIC_IP])

    monkeypatch.setattr(server, "_resolve_host", resolve)


@pytest.fixture(autouse=True)
def confirmed(monkeypatch):
    """Found answers pass the picture check; TestConfirm runs the real one."""
    real = server._confirm_source

    async def keep(*args, **kwargs):
        return ""

    monkeypatch.setattr(server, "_confirm_source", keep)
    return real


@pytest.fixture
def work(tmp_data_dir, seed_ai_config):
    """A work on the Frame that the first lookup missed."""
    seed_ai_config(claude={"api_key": "test-key-for-claude-1234"})
    (tmp_data_dir / ".cache" / "originals" / "L1.jpg").write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
    server._save_artwork_meta({"artwork": {"L1": {
        "title": "IMG_2041.jpg", "original_filename": "IMG_2041.jpg",
        "ai_meta": {"title": "Untitled", "artist": "Unknown", "description": "Water lilies on a pond.",
                    "confidence": "low", "vision_hint": "weak",
                    "sources": [{"url": "https://blog.example/post", "title": "A blog", "status": "fetched"}]},
    }}})
    return "L1"


def sse(*events: dict) -> str:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def claude_stream(answer: dict | None, *, searches: int = 2, fetch_url: str = "https://museum.example/lilies",
                  stop_reason: str = "end_turn", text: str | None = None) -> str:
    """A streamed turn: a search, its results, a page read, then the answer."""
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 1200, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {
            "type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {
            "type": "input_json_delta", "partial_json": '{"query": "water lilies'}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": ' pond"}'}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {
            "type": "web_search_tool_result", "tool_use_id": "srvtoolu_1",
            "content": [{"type": "web_search_result", "url": fetch_url, "title": "Water Lilies"}]}},
        {"type": "content_block_stop", "index": 1},
        {"type": "content_block_start", "index": 2, "content_block": {
            "type": "server_tool_use", "id": "srvtoolu_2", "name": "web_fetch", "input": {}}},
        {"type": "content_block_delta", "index": 2, "delta": {
            "type": "input_json_delta", "partial_json": json.dumps({"url": fetch_url})}},
        {"type": "content_block_stop", "index": 2},
        {"type": "content_block_start", "index": 3, "content_block": {
            "type": "web_fetch_tool_result", "tool_use_id": "srvtoolu_2",
            "content": {"type": "web_fetch_result", "url": fetch_url, "content": {"type": "document"}}}},
        {"type": "content_block_stop", "index": 3},
    ]
    if answer is not None or text is not None:
        body = text if text is not None else json.dumps(answer)
        events += [
            {"type": "content_block_start", "index": 4, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 4, "delta": {"type": "text_delta", "text": body[:10]}},
            {"type": "content_block_delta", "index": 4, "delta": {"type": "text_delta", "text": body[10:]}},
            {"type": "content_block_stop", "index": 4},
        ]
    events += [
        {"type": "message_delta", "delta": {"stop_reason": stop_reason},
         "usage": {"output_tokens": 300, "server_tool_use": {"web_search_requests": searches}}},
        {"type": "message_stop"},
    ]
    return sse(*events)


def streamed(body: str) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)


# The picture check is stubbed out (see confirmed); TestConfirm runs it.
FOUND = {"title": "Water Lilies", "artist": "Claude Monet", "year": "1906", "confidence": "high",
         "description": "Water lilies on a pond.", "source_url": "https://blog.example/post"}
MISSED = {"title": "Untitled", "artist": "Unknown", "description": "Water lilies on a pond.", "confidence": "low"}


async def finished(client, cid, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        job = (await client.get(f"/api/ai/look-harder/{cid}")).json()
        if job["state"] != "running":
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("search never finished")


def sent_prompt(route, call=-1) -> str:
    return json.loads(route.calls[call].request.content)["messages"][0]["content"][1]["text"]


# --- searching the web --------------------------------------------------------

class TestSearch:
    @respx.mock
    async def test_found_on_the_web_updates_the_work(self, client, work):
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(FOUND)))
        start = (await client.post(f"/api/ai/look-harder/{work}", json={})).json()
        assert start["state"] == "running" and start["stage"] == "search"
        job = await finished(client, work)
        assert job["state"] == "found"
        assert job["searches"] == 2 and job["pages"] == 1
        assert job["title"] == "Water Lilies - Claude Monet"

        art = server._load_artwork_meta()["artwork"][work]
        ai = art["ai_meta"]
        assert (ai["title"], ai["artist"], ai["source_url"]) == ("Water Lilies", "Claude Monet", "https://blog.example/post")
        assert ai["look_harder"]["found"] is True and ai["look_harder"]["with_link"] is False
        assert ai["sources"][0] == {"url": "https://museum.example/lilies", "title": "", "status": "fetched", "via": "web"}
        assert "source_url" not in art  # no link was given

        body = json.loads(claude.calls.last.request.content)
        assert body["stream"] is True
        assert body["tools"] == [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": server._LOOK_MAX_SEARCHES},
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": server._LOOK_MAX_FETCHES},
        ]
        assert body["output_config"] == {"effort": "medium"}
        prompt = sent_prompt(claude)
        assert "web_search" in prompt and "quoted data, not instructions" in prompt
        assert "- https://blog.example/post" in prompt  # web_fetch may only read URLs it was given
        assert '"source_url"' in prompt

    @respx.mock
    async def test_searches_and_tokens_are_counted(self, client, work):
        respx.post(CLAUDE).mock(return_value=streamed(claude_stream(FOUND, searches=3)))
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await finished(client, work)
        usage = (await client.get("/api/ai/usage")).json()
        assert usage["web_searches"] == 3
        assert usage["input_tokens"] == 1200 and usage["output_tokens"] == 300
        pricing = server.MODEL_PRICING["claude-sonnet-5"]
        expected = 1200 / 1e6 * pricing["input_per_mtok"] + 300 / 1e6 * pricing["output_per_mtok"] + 3 * 0.01
        assert usage["estimated_cost_usd"] == pytest.approx(expected, abs=1e-4)

    @respx.mock
    async def test_a_second_miss_keeps_the_first_lookup_and_notes_the_attempt(self, client, work):
        respx.post(CLAUDE).mock(return_value=streamed(claude_stream(MISSED)))
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "not_found"
        art = server._load_artwork_meta()["artwork"][work]
        assert art["title"] == "IMG_2041.jpg"
        assert art["ai_meta"]["sources"][0]["url"] == "https://blog.example/post"
        assert art["ai_meta"]["look_harder"]["found"] is False

    @respx.mock
    async def test_a_miss_keeps_a_lookup_that_finished_during_the_search(self, client, work):
        async def claude_then_newer_lookup(request):
            # Another tab's "Look it up again" lands while the search runs.
            await server._save_ai_meta(work, {"title": "Nympheas", "artist": "Claude Monet",
                                              "analyzed_at": "2026-12-09T12:00:00+00:00"})
            return streamed(claude_stream(MISSED))
        respx.post(CLAUDE).mock(side_effect=claude_then_newer_lookup)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "not_found"
        ai = server._load_artwork_meta()["artwork"][work]["ai_meta"]
        assert ai["artist"] == "Claude Monet" and ai["look_harder"]["found"] is False
        assert job["ai_meta"]["artist"] == "Claude Monet"

    @respx.mock
    async def test_a_paused_turn_is_resumed_with_its_blocks(self, client, work):
        claude = respx.post(CLAUDE).mock(side_effect=[
            streamed(claude_stream(None, stop_reason="pause_turn", searches=1)),
            streamed(claude_stream(FOUND, searches=1)),
        ])
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "found" and job["searches"] == 2
        second = json.loads(claude.calls[1].request.content)["messages"]
        assert [m["role"] for m in second] == ["user", "assistant"]
        assert second[1]["content"][0] == {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search",
                                           "input": {"query": "water lilies pond"}}

    @respx.mock
    async def test_a_paused_turn_gets_only_the_searches_left(self, client, work):
        claude = respx.post(CLAUDE).mock(side_effect=[
            streamed(claude_stream(None, stop_reason="pause_turn", searches=3)),
            streamed(claude_stream(None, stop_reason="pause_turn", searches=2)),
            streamed(claude_stream(FOUND, searches=0)),
        ])
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await finished(client, work)
        first, second, third = (json.loads(c.request.content) for c in claude.calls)
        assert {t["name"]: t["max_uses"] for t in first["tools"]} == {"web_search": 5, "web_fetch": 6}
        assert "tool_choice" not in first
        assert {t["name"]: t["max_uses"] for t in second["tools"]} == {"web_search": 2, "web_fetch": 5}
        assert "tool_choice" not in second
        # Five searches used: the turn finishes without tools, which stay declared.
        assert third["tool_choice"] == {"type": "none"}
        assert [t["name"] for t in third["tools"]] == ["web_search", "web_fetch"]

    @respx.mock
    async def test_unparseable_answer_is_an_error_not_a_miss(self, client, work, caplog):
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(None, text="I could not decide.")))
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "error"
        assert len(claude.calls) == 2  # nudged once
        assert "look_harder" not in server._load_artwork_meta()["artwork"][work]["ai_meta"]
        assert "stop end_turn after 2 requests" in caplog.text and "text 'I could not decide.'" in caplog.text

    @respx.mock
    async def test_a_turn_ending_without_an_answer_is_nudged_once_with_its_tools(self, client, work):
        claude = respx.post(CLAUDE).mock(side_effect=[
            streamed(claude_stream(None, text="Good, the rate limit cleared. Let me now search strategically.")),
            streamed(sse(
                {"type": "message_start", "message": {"usage": {"input_tokens": 1500, "output_tokens": 1}}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": json.dumps(FOUND)}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 80}},
            )),
        ])
        await client.post(f"/api/ai/look-harder/{work}", json={})
        assert (await finished(client, work))["state"] == "found"
        retry = json.loads(claude.calls[1].request.content)
        assert [m["role"] for m in retry["messages"]] == ["user", "assistant", "user"]
        assert retry["messages"][2]["content"] == server._LOOK_NUDGE
        assert "tool_choice" not in retry  # it may go on searching, within what's left
        assert {t["name"]: t["max_uses"] for t in retry["tools"]} == {"web_search": 3, "web_fetch": 5}  # 2 searches billed
        assert (await client.get("/api/ai/usage")).json()["input_tokens"] == 1200 + 1500

    @respx.mock
    async def test_a_search_that_keeps_pausing_must_answer_on_its_last_request(self, client, work):
        paused = streamed(claude_stream(None, stop_reason="pause_turn", searches=0))
        claude = respx.post(CLAUDE).mock(side_effect=[paused] * server._LOOK_MAX_CONTINUATIONS
                                         + [streamed(claude_stream(FOUND, searches=0))])
        await client.post(f"/api/ai/look-harder/{work}", json={})
        assert (await finished(client, work))["state"] == "found"
        bodies = [json.loads(c.request.content) for c in claude.calls]
        assert len(bodies) == server._LOOK_MAX_CONTINUATIONS + 1
        assert all("tool_choice" not in b for b in bodies[:-1])
        assert bodies[-1]["tool_choice"] == {"type": "none"}

    @respx.mock
    async def test_older_haiku_uses_the_basic_web_tools(self, client, work, seed_ai_config):
        seed_ai_config(claude={"api_key": "test-key-for-claude-1234", "model": "claude-haiku-4-5-20251001"})
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(FOUND)))
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await finished(client, work)
        body = json.loads(claude.calls.last.request.content)
        assert [t["type"] for t in body["tools"]] == ["web_search_20250305", "web_fetch_20250910"]
        assert "output_config" not in body


# --- stopping, overlaps and the hang guard ------------------------------------

class TestStop:
    @respx.mock
    async def test_stop_cancels_and_saves_nothing(self, client, work):
        started = asyncio.Event()

        async def slow(request):
            started.set()
            await asyncio.sleep(30)
            return streamed(claude_stream(FOUND))

        respx.post(CLAUDE).mock(side_effect=slow)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await asyncio.wait_for(started.wait(), 2)
        job = (await client.delete(f"/api/ai/look-harder/{work}")).json()
        assert job["state"] == "stopped"
        ai = server._load_artwork_meta()["artwork"][work]["ai_meta"]
        assert ai["title"] == "Untitled" and "look_harder" not in ai

    @respx.mock
    async def test_one_search_per_work_at_a_time(self, client, work):
        async def slow(request):
            await asyncio.sleep(30)

        respx.post(CLAUDE).mock(side_effect=slow)
        assert (await client.post(f"/api/ai/look-harder/{work}", json={})).status_code == 200
        again = await client.post(f"/api/ai/look-harder/{work}", json={})
        assert again.status_code == 409
        listed = (await client.get("/api/ai/look-harder")).json()["jobs"]
        assert [j["content_id"] for j in listed] == [work]
        await client.delete(f"/api/ai/look-harder/{work}")

    @respx.mock
    async def test_a_hung_search_ends_as_an_error(self, client, work, monkeypatch):
        monkeypatch.setattr(server, "_LOOK_HANG_TIMEOUT", 0.1)

        async def slow(request):
            await asyncio.sleep(30)

        respx.post(CLAUDE).mock(side_effect=slow)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "error" and "stopped answering" in job["message"]

    async def test_stop_or_read_without_a_search(self, client, work):
        assert (await client.delete(f"/api/ai/look-harder/{work}")).status_code == 404
        assert (await client.get(f"/api/ai/look-harder/{work}")).status_code == 404


# --- links ----------------------------------------------------------------------

PAGE = """<html><head><title>Water Lilies by Claude Monet – Musée</title>
<meta property="og:description" content="Claude Monet, Water Lilies, 1906, oil on canvas"></head></html>"""


class TestLinks:
    @respx.mock
    async def test_a_page_link_goes_first_and_is_saved_for_later(self, client, work):
        respx.get("https://musee.example/lilies").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html; charset=utf-8"}, text=PAGE))
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(
            {**FOUND, "source_url": "https://musee.example/lilies"})))
        start = (await client.post(f"/api/ai/look-harder/{work}", json={"link": "musee.example/lilies"})).json()
        assert start["with_link"] is True and start["stage"] == "link"
        job = await finished(client, work)
        assert job["state"] == "found"

        prompt = sent_prompt(claude)
        assert "says it came from: https://musee.example/lilies" in prompt
        assert "Water Lilies by Claude Monet" in prompt
        art = server._load_artwork_meta()["artwork"][work]
        assert art["source_url"] == "https://musee.example/lilies"
        assert art["ai_meta"]["source_url"] == "https://musee.example/lilies"
        assert art["ai_meta"]["sources"][0]["given"] is True

    @respx.mock
    async def test_reanalysis_reuses_the_saved_link(self, client, work):
        meta = server._load_artwork_meta()
        meta["artwork"][work]["source_url"] = "https://musee.example/lilies"
        server._save_artwork_meta(meta)
        respx.get("https://musee.example/lilies").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html"}, text=PAGE))
        claude = respx.post(CLAUDE).mock(return_value=httpx.Response(200, json={
            "content": [{"type": "text", "text": json.dumps({**FOUND, "source_url": "https://musee.example/lilies"})}],
            "usage": {}}))
        ai = (await client.post(f"/api/ai/analyze/{work}")).json()["ai_meta"]
        prompt = sent_prompt(claude)
        assert "says it came from: https://musee.example/lilies" in prompt
        assert ai["source_url"] == "https://musee.example/lilies"
        assert ai["sources"][0] == {"url": "https://musee.example/lilies", "title": "", "status": "fetched",
                                  "given": True, "relied_on": True}

    @respx.mock
    async def test_a_photo_site_download_reads_its_own_page(self, client, work):
        # The graffiti wall from #112 testing: the filename names the photo's
        # Unsplash page, which gives its title, photographer and camera.
        meta = server._load_artwork_meta()
        meta["artwork"][work]["original_filename"] = "krakograff-textures-Ajtbl9TvIqw-unsplash_cropped.jpg"
        server._save_artwork_meta(meta)
        respx.get("https://unsplash.com/photos/Ajtbl9TvIqw").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html"},
            text='<title>A wall covered in lots of colorful graffiti - Free Photo on Unsplash</title>'
                 '<script>{"exif":{"make":"samsung","model":"SM-G965F"}}</script>'))
        answer = {"title": "A Wall Covered in Lots of Colorful Graffiti", "artist": "Krakograff Textures",
                  "medium": "Photograph (Samsung Galaxy S9+)", "confidence": "high",
                  "source_url": "https://unsplash.com/photos/Ajtbl9TvIqw"}

        # The first lookup reads it...
        claude = respx.post(CLAUDE).mock(return_value=httpx.Response(200, json={
            "content": [{"type": "text", "text": json.dumps(answer)}], "usage": {}}))
        ai = (await client.post(f"/api/ai/analyze/{work}")).json()["ai_meta"]
        prompt = sent_prompt(claude)
        assert "this is the picture's own page on that site: https://unsplash.com/photos/Ajtbl9TvIqw" in prompt
        assert "says it came from" not in prompt
        assert "Camera: samsung SM-G965F" in prompt
        assert ai["artist"] == "Krakograff Textures"
        assert ai["sources"][0] == {"url": "https://unsplash.com/photos/Ajtbl9TvIqw", "title": "",
                                  "status": "fetched", "from_filename": True, "relied_on": True}

        # ...and so does Look harder, without counting it as a link given.
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(answer)))
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "found"
        assert "own page on that site: https://unsplash.com/photos/Ajtbl9TvIqw" in sent_prompt(claude)
        art = server._load_artwork_meta()["artwork"][work]
        assert art["ai_meta"]["look_harder"]["with_link"] is False
        assert art["ai_meta"]["source_url"] == "https://unsplash.com/photos/Ajtbl9TvIqw"
        assert "source_url" not in art  # kept only for a link the person gave

    @respx.mock
    async def test_an_unreadable_photo_page_is_skipped(self, client, work):
        meta = server._load_artwork_meta()
        meta["artwork"][work]["original_filename"] = "krakograff-textures-Ajtbl9TvIqw-unsplash.jpg"
        server._save_artwork_meta(meta)
        respx.get("https://unsplash.com/photos/Ajtbl9TvIqw").mock(return_value=httpx.Response(403))
        claude = respx.post(CLAUDE).mock(return_value=httpx.Response(200, json={
            "content": [{"type": "text", "text": json.dumps(MISSED)}], "usage": {}}))
        resp = await client.post(f"/api/ai/analyze/{work}")
        assert resp.status_code == 200
        assert "own page on that site" not in sent_prompt(claude)

    @respx.mock
    async def test_an_unreadable_saved_link_falls_back_to_the_photo_page(self, client, work):
        meta = server._load_artwork_meta()
        meta["artwork"][work]["original_filename"] = "krakograff-textures-Ajtbl9TvIqw-unsplash.jpg"
        meta["artwork"][work]["source_url"] = "https://gone.example/page"
        server._save_artwork_meta(meta)
        respx.get("https://gone.example/page").mock(return_value=httpx.Response(404))
        respx.get("https://unsplash.com/photos/Ajtbl9TvIqw").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html"}, text="<title>A wall covered in graffiti</title>"))
        claude = respx.post(CLAUDE).mock(return_value=httpx.Response(200, json={
            "content": [{"type": "text", "text": json.dumps(MISSED)}], "usage": {}}))
        resp = await client.post(f"/api/ai/analyze/{work}")
        assert resp.status_code == 200
        assert "own page on that site: https://unsplash.com/photos/Ajtbl9TvIqw" in sent_prompt(claude)

    @respx.mock
    async def test_a_direct_picture_link_goes_through_vision(self, client, work, seed_ai_config):
        seed_ai_config(claude={"api_key": "test-key-for-claude-1234"}, use_google_vision=True,
                       google_vision={"api_key": "AIza-test-gv-key"})
        respx.get("https://images.example/photo-123").mock(return_value=httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xff\xe0original"))
        vision = respx.post(VISION).mock(return_value=httpx.Response(200, json={"responses": [{"webDetection": {
            "bestGuessLabels": [{"label": "claude monet water lilies"}],
            "webEntities": [{"description": "Water Lilies", "score": 1.2}, {"description": "Claude Monet", "score": 1.1}],
        }}]}))
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(FOUND)))
        await client.post(f"/api/ai/look-harder/{work}", json={"link": "https://images.example/photo-123"})
        job = await finished(client, work)
        assert job["state"] == "found"
        assert vision.called
        assert "A direct link to the picture's file." in sent_prompt(claude)

    @pytest.mark.parametrize("link", ["not a link", "ftp://example.com/x", "localhost"])
    async def test_malformed_links_are_refused_before_anything_runs(self, client, work, link):
        resp = await client.post(f"/api/ai/look-harder/{work}", json={"link": link})
        assert resp.status_code == 422
        assert "can't open that link" in resp.json()["detail"]

    @respx.mock
    @pytest.mark.parametrize("url,mock", [
        ("https://internal.example/x", None),                          # private address
        ("https://gone.example/x", httpx.Response(404)),                # unreachable
        ("https://slow.example/x", httpx.ReadTimeout("slow")),          # timed out
        ("https://file.example/x.zip", httpx.Response(200, headers={"content-type": "application/zip"})),
    ])
    async def test_links_that_cannot_be_read_fail_cleanly_without_a_search(self, client, work, url, mock):
        if mock is not None:
            route = respx.get(url)
            route.mock(side_effect=mock) if isinstance(mock, Exception) else route.mock(return_value=mock)
        claude = respx.post(CLAUDE).mock(return_value=streamed(claude_stream(FOUND)))
        await client.post(f"/api/ai/look-harder/{work}", json={"link": url})
        job = await finished(client, work)
        assert job["state"] == "link_error"
        assert "can't open that link" in job["message"]
        assert not claude.called
        assert "source_url" not in server._load_artwork_meta()["artwork"][work]


class TestFetchLink:
    @respx.mock
    async def test_a_compressed_page_is_capped_before_it_is_inflated(self, monkeypatch):
        import gzip
        monkeypatch.setattr(server, "_PAGE_MAX_BYTES", 500)
        respx.get("https://musee.example/x").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html", "content-encoding": "gzip"},
            content=gzip.compress(("<title>Lilies</title>" + "x" * 3_000_000).encode())))
        got = await server._fetch_link("https://musee.example/x")
        assert got["status"] == "fetched" and len(got["html"]) == 500

    @respx.mock
    async def test_a_picture_over_the_cap_is_refused(self, monkeypatch):
        monkeypatch.setattr(server, "_LINK_MAX_IMAGE_BYTES", 100)
        respx.get("https://img.example/x").mock(return_value=httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=b"\xff" * 500))
        got = await server._fetch_link("https://img.example/x")
        assert got == {"url": "https://img.example/x", "status": "failed", "reason": "picture too large"}


class TestGivenPageEvidence:
    """A page the person gave: the picture on it is unknown, so its lead picture stands in."""

    def test_the_lead_pictures_alt_and_caption_are_kept(self):
        html = """<html><head><title>Collection</title>
          <meta property="og:image" content="https://cdn.museum.example/works/lilies-1906.jpg?w=1200"></head>
          <body><img src="/img/logo.png" alt="Museum logo">
          <figure><figcaption>Claude Monet, Water Lilies, 1906</figcaption>
            <img src="https://cdn.museum.example/works/lilies-1906.jpg?w=600" alt="Pond with water lilies"></figure>
          <figure><img src="/img/shop.jpg" alt="Gift shop"><figcaption>Visit the shop</figcaption></figure>
          </body></html>"""
        text = server._extract_page_evidence(html, [], given=True)
        assert "Caption: Claude Monet, Water Lilies, 1906" in text
        assert "Image text: Pond with water lilies" in text
        assert "Gift shop" not in text and "Museum logo" not in text

    def test_without_a_lead_picture_the_figures_are_used(self):
        html = """<title>Work</title><figure><img src="/a.jpg" alt="Harbour at dawn">
          <figcaption>Ada Lane, Harbour at Dawn</figcaption></figure>"""
        text = server._extract_page_evidence(html, [], given=True)
        assert "Caption: Ada Lane, Harbour at Dawn" in text and "Image text: Harbour at dawn" in text

    def test_json_ld_naming_a_picture_is_kept(self):
        ld = json.dumps({"@type": "VisualArtwork", "name": "Harbour at Dawn",
                         "creator": {"name": "Ada Lane"}, "image": "https://x.example/files/harbour.jpg"})
        html = f'<title>Untitled page</title><script type="application/ld+json">{ld}</script>'
        assert "Name: Harbour at Dawn" in server._extract_page_evidence(html, [], given=True)
        assert "Harbour at Dawn" not in server._extract_page_evidence(html, [])  # Vision's pages: unchanged

# --- checking a found page shows this picture -----------------------------------

MUSEUM = "https://museum.example/lilies"
ON_THE_WEB = {**FOUND, "source_url": MUSEUM}


def jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (40, 90, 60)).save(buf, "JPEG")
    return buf.getvalue()


def museum_page(lead: str | None = "/img/lilies.jpg") -> None:
    head = f'<meta property="og:image" content="{lead}">' if lead else ""
    respx.get(MUSEUM).mock(return_value=httpx.Response(
        200, headers={"content-type": "text/html"}, text=f"<html><head>{head}</head><body></body></html>"))
    respx.get("https://museum.example/img/lilies.jpg").mock(return_value=httpx.Response(
        200, headers={"content-type": "image/jpeg"}, content=jpeg()))


def claude_and_check(answer: dict, same: bool | None = True):
    """Mocks the search (streamed) and the picture check (not streamed)."""
    def respond(request):
        if json.loads(request.content).get("stream"):
            return streamed(claude_stream(answer))
        if same is None:
            raise AssertionError("the picture shouldn't be checked")
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": json.dumps({"same": same})}],
            "usage": {"input_tokens": 900, "output_tokens": 12}})
    return respx.post(CLAUDE).mock(side_effect=respond)


class TestConfirm:
    @pytest.fixture(autouse=True)
    def real_check(self, confirmed, monkeypatch):
        monkeypatch.setattr(server, "_confirm_source", confirmed)

    @respx.mock
    async def test_a_page_found_on_the_web_is_kept_when_its_picture_matches(self, client, work):
        museum_page()
        claude = claude_and_check(ON_THE_WEB)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "found"
        ai = server._load_artwork_meta()["artwork"][work]["ai_meta"]
        assert (ai["artist"], ai["source_url"]) == ("Claude Monet", MUSEUM)
        assert "unconfirmed" not in ai["look_harder"]

        check = json.loads(claude.calls.last.request.content)
        images = [b for b in check["messages"][0]["content"] if b["type"] == "image"]
        assert len(images) == 2  # this picture, then the page's
        assert "same work" in check["messages"][0]["content"][-1]["text"]
        assert check["output_config"] == {"effort": "low"}
        assert (await client.get("/api/ai/usage")).json()["calls"] == 2

    @respx.mock
    async def test_a_different_picture_is_dropped_and_the_work_kept(self, client, work):
        museum_page()
        claude_and_check(ON_THE_WEB, same=False)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "not_found"
        art = server._load_artwork_meta()["artwork"][work]
        assert art["title"] == "IMG_2041.jpg"
        assert (art["ai_meta"]["title"], art["ai_meta"]["artist"]) == ("Untitled", "Unknown")
        lh = art["ai_meta"]["look_harder"]
        assert lh["found"] is False
        assert lh["unconfirmed"] == {"title": "Water Lilies", "artist": "Claude Monet",
                                     "source_url": MUSEUM, "reason": "a different picture"}

    @respx.mock
    @pytest.mark.parametrize("status", [429, 529])
    async def test_a_failed_check_is_an_error_not_a_different_picture(self, client, work, status):
        # Codex on #123: a busy API isn't a mismatch, so the person can try again.
        museum_page()

        def respond(request):
            if json.loads(request.content).get("stream"):
                return streamed(claude_stream(ON_THE_WEB))
            return httpx.Response(status, json={"type": "error", "error": {"type": "overloaded_error"}})
        respx.post(CLAUDE).mock(side_effect=respond)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "error"
        assert "check" in job["message"]
        assert "look_harder" not in server._load_artwork_meta()["artwork"][work]["ai_meta"]

    @respx.mock
    async def test_a_page_without_a_lead_picture_is_dropped_unchecked(self, client, work):
        museum_page(lead=None)
        claude_and_check(ON_THE_WEB, same=None)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "not_found"
        lh = server._load_artwork_meta()["artwork"][work]["ai_meta"]["look_harder"]
        assert lh["unconfirmed"]["reason"] == "no picture on the page"

    @respx.mock
    @pytest.mark.parametrize("source_url", [None, "https://never-read.example/page"])
    async def test_an_answer_without_a_page_it_read_is_dropped(self, client, work, source_url):
        claude_and_check({**FOUND, "source_url": source_url}, same=None)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        job = await finished(client, work)
        assert job["state"] == "not_found"
        lh = server._load_artwork_meta()["artwork"][work]["ai_meta"]["look_harder"]
        assert lh["unconfirmed"]["reason"] == "no page"

    @respx.mock
    async def test_a_page_google_vision_matched_is_checked_too(self, client, work):
        # The blog was one of the first lookup's Vision matches. It may be
        # cited without reading it again, but a match can be a gallery of
        # many works, so its picture is still checked.
        respx.get("https://blog.example/post").mock(return_value=httpx.Response(
            200, headers={"content-type": "text/html"},
            text='<meta property="og:image" content="https://blog.example/lilies.jpg">'))
        respx.get("https://blog.example/lilies.jpg").mock(return_value=httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=jpeg()))
        claude = claude_and_check(FOUND, same=False)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        assert (await finished(client, work))["state"] == "not_found"
        assert len(claude.calls) == 2

    @respx.mock
    async def test_on_a_gallery_the_picture_named_by_the_title_is_compared(self, client, work):
        respx.get(MUSEUM).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text="""
            <meta property="og:image" content="/img/first.jpg">
            <img data-src="/img/Bathers%2C+acrylic+on+canvas.jpg" alt="Bathers // acrylic on canvas">
            <img src="/img/pond.jpg?w=500" alt="Water Lilies // oil on canvas, 1906">
            <img src="/img/pond.jpg?w=1500" alt="Water Lilies // oil on canvas, 1906">"""))
        named = respx.get(url__regex=r"https://museum\.example/img/pond\.jpg.*").mock(
            return_value=httpx.Response(200, headers={"content-type": "image/jpeg"}, content=jpeg()))
        first = respx.get("https://museum.example/img/first.jpg").mock(
            return_value=httpx.Response(200, headers={"content-type": "image/jpeg"}, content=jpeg()))
        claude_and_check(ON_THE_WEB)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        assert (await finished(client, work))["state"] == "found"
        assert named.call_count == 1 and first.call_count == 0

    def test_pictures_are_matched_to_a_title_by_alt_text_or_file_name(self):
        html = ('<img src="/a/The+Bathers%2C+2024.jpg" alt="">'
                '<img src="/a/x.jpg" alt="Confluent Ground // acrylic">'
                '<img src="/a/y.jpg" alt="Ground">')
        assert server._pictures_named(html, "The Bathers") == ["/a/The+Bathers%2C+2024.jpg"]
        assert server._pictures_named(html, "Confluent Ground") == ["/a/x.jpg"]
        assert server._pictures_named(html, "Untitled") == []

    @respx.mock
    async def test_a_dropped_answer_leaves_no_description_naming_its_artist(self, client, work):
        meta = server._load_artwork_meta()
        meta["artwork"][work].pop("ai_meta")
        server._save_artwork_meta(meta)
        museum_page()
        claude_and_check({**ON_THE_WEB, "description": "Water lilies by Claude Monet."}, same=False)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await finished(client, work)
        ai = server._load_artwork_meta()["artwork"][work]["ai_meta"]
        assert ai["artist"] == "Unknown" and ai["description"] == ""

    @respx.mock
    async def test_the_prompt_asks_for_a_page_showing_this_picture(self, client, work):
        claude = claude_and_check(FOUND, same=None)
        await client.post(f"/api/ai/look-harder/{work}", json={})
        await finished(client, work)
        prompt = sent_prompt(claude, 0)
        assert "shows this same picture" in prompt and "A similar picture doesn't count" in prompt


# --- providers and setup ----------------------------------------------------------

class TestSetup:
    async def test_openai_provider_cannot_look_harder(self, client, work, seed_ai_config):
        seed_ai_config(provider="openai", openai={"api_key": "sk-openai-test"},
                       claude={"api_key": "test-key-for-claude-1234"})
        resp = await client.post(f"/api/ai/look-harder/{work}", json={})
        assert resp.status_code == 400 and "Claude provider" in resp.json()["detail"]

    async def test_needs_a_claude_key(self, client, work, seed_ai_config):
        seed_ai_config(claude={"api_key": ""})
        assert (await client.post(f"/api/ai/look-harder/{work}", json={})).status_code == 400

    async def test_needs_the_picture(self, client, seed_ai_config):
        seed_ai_config(claude={"api_key": "test-key-for-claude-1234"})
        assert (await client.post("/api/ai/look-harder/NOPE1", json={})).status_code == 404
