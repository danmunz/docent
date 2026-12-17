"""Measure how well Docent's lookup identifies pictures from around the web.

Runs Docent's real analysis pipeline (Google Vision, then Claude or OpenAI)
on the cases in eval/manifest.json and writes a CSV and a Markdown summary
to eval/results/. It calls paid APIs and downloads images, so it is run by
hand, never by pytest. It uses the keys in your ai_config.json, in a
throwaway data folder that is deleted afterwards; your own artwork metadata
is never touched.

    uv run python scripts/eval_lookup.py                  # every case, "current"
    uv run python scripts/eval_lookup.py --variants current,uncropped-vision
    uv run python scripts/eval_lookup.py --only F0145,F0147 --yes

Variants:
  current           the pipeline as it is on this branch
  no-pages          the same, without reading the pages Vision finds (#107),
                    to compare against current
  uncropped-lookup  the whole pipeline with Vision given the whole picture and
                    everything else the crop, as #111 proposes. Needs an image_url.
  uncropped-vision  Vision only: the 16:9 crop Docent sends today vs. the whole
                    picture (#111). Needs cases with an image_url; a case
                   without a source_match reports only match counts.
  look-harder       the current lookup, then a web search without a link, as
                    the Look harder button does (#112). Its cost includes web
                    searches; the first lookup's cost is reported apart.

Each manifest case has:
  id            short name
  group         unsplash-pexels | flickr-wikimedia | blogs-shops | museum | street-art | no-web | real-use
  content_id    a work already in this Docent's .cache/originals (cropped), or
  image_url     a picture to download (cropped to 16:9 like an upload), or
  synthetic     a seed: a made-up abstract picture that exists nowhere online
  filename      the name it was uploaded under, which Docent reads for hints
  source_match  text that appears in the URL of the picture's real source page
  expected      {"title": str|[str]|"*"|null, "artist": (the same), "keywords": [str]}
                null means "nothing a person could find"; then any answer is wrong.
                A list gives names that all count ("Paul Cézanne", "Paul Cezanne");
                "*" alone leaves that field ungraded (a mural known by no one name).
  source_match  should name the one page the picture came from (an Unsplash id);
                leave it out when there is no such page, as for famous paintings.
                keywords are words a good description should contain (a place).
"""

from __future__ import annotations

import argparse
import base64
import asyncio
import csv
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
UNKNOWN = {"", "unknown", "untitled", "n/a", "none"}
UNGRADED = "*"  # expected value for a field that isn't graded
USER_AGENT = "Docent-eval/1.0 (+https://github.com/danmunz/docent)"


def _words(text: str | None) -> set[str]:
    return set(re.findall(r"[^\W_]+", (text or "").lower()))


def _known(text: str | None) -> bool:
    t = (text or "").strip().lower()
    return bool(t) and t not in UNKNOWN and not t.startswith("untitled")


def _matches(expected: str | list[str], got: str | None) -> bool:
    """Every word of the expected answer (or of one of them) appears in what
    Docent said."""
    if isinstance(expected, list):
        return any(_matches(e, got) for e in expected)
    want = _words(expected) - {"a", "the", "of"}
    return bool(want) and want <= _words(got)


def output_stem(out_dir: Path, stem: str) -> str:
    """A file name stem no earlier run has used, so a run never overwrites
    results already paid for: stem, then stem-2, stem-3, ..."""
    candidate, n = stem, 1
    while (out_dir / f"{candidate}.csv").exists() or (out_dir / f"{candidate}.md").exists():
        n += 1
        candidate = f"{stem}-{n}"
    return candidate


def grade(expected: dict, ai: dict) -> str:
    """correct | partial | empty | wrong, for one answer.

    Title is checked against the title and artist against the artist. A
    title or artist given where none is findable (expected null) is wrong.
    """
    title, artist = ai.get("title"), ai.get("artist")
    desc = ai.get("description", "")
    exp_title, exp_artist = expected.get("title"), expected.get("artist")
    keywords = expected.get("keywords", [])

    def wrong(exp, got):
        return _known(got) and (exp is None or not _matches(exp, got))

    graded = [(e, g) for e, g in ((exp_title, title), (exp_artist, artist)) if e != UNGRADED]
    if any(wrong(e, g) for e, g in graded):
        return "wrong"
    wanted = [(e, g) for e, g in graded if e]
    hits = [e for e, g in wanted if _matches(e, g)]
    kw_hits = [k for k in keywords if k.lower() in desc.lower()]
    if len(hits) == len(wanted) and len(kw_hits) == len(keywords):
        return "correct"  # also: nothing to find, and Docent made nothing up
    if hits or kw_hits:
        return "partial"
    return "empty"


def _fetch_image(case: dict, cache: Path) -> bytes:
    url = case["image_url"]
    path = cache / f"{case['id']}{Path(urlparse(url).path).suffix or '.jpg'}"
    if not path.exists():
        import httpx
        resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=60)
        resp.raise_for_status()
        if not resp.headers.get("content-type", "").startswith("image/"):
            raise ValueError(f"{url} is not an image")
        path.write_bytes(resp.content)
    return path.read_bytes()


def synthetic_image(seed: int) -> bytes:
    """A made-up abstract picture: soft colour fields and strokes that no web
    page has, so the honest answer is "Untitled / Unknown"."""
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(seed)
    w, h = 1600, 1200
    img = Image.new("RGB", (w, h), tuple(rnd.randint(150, 240) for _ in range(3)))
    d = ImageDraw.Draw(img)
    for _ in range(rnd.randint(5, 9)):
        x, y = rnd.randint(-200, w), rnd.randint(-200, h)
        d.rectangle((x, y, x + rnd.randint(200, 900), y + rnd.randint(150, 700)),
                    fill=tuple(rnd.randint(20, 230) for _ in range(3)))
    img = img.filter(ImageFilter.GaussianBlur(18))
    d = ImageDraw.Draw(img)
    for _ in range(rnd.randint(20, 40)):
        pts = [(rnd.randint(0, w), rnd.randint(0, h)) for _ in range(rnd.randint(2, 4))]
        d.line(pts, fill=tuple(rnd.randint(0, 255) for _ in range(3)), width=rnd.randint(4, 30), joint="curve")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _crop_16x9(img):
    w, h = img.size
    if w / h > 16 / 9:
        nw = round(h * 16 / 9)
        return img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    nh = round(w * 9 / 16)
    return img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))


def _jpeg(img, box) -> bytes:
    img = img.copy()
    img.thumbnail(box)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _source_found(web: dict | None, case: dict) -> bool | None:
    needle = case.get("source_match")
    if not needle or web is None:
        return None
    return any(needle in p.get("url", "") for p in web.get("pagesWithMatchingImages", []))


def _cost(server, usage_before: dict, usage_after: dict) -> float:
    def month_of(u):
        month = max(u.get("monthly", {}) or {"": {}})
        return u.get("monthly", {}).get(month, {})

    def by_model(u):
        return month_of(u).get("by_model", {})
    before, after, total = by_model(usage_before), by_model(usage_after), 0.0
    searches = month_of(usage_after).get("web_searches", 0) - month_of(usage_before).get("web_searches", 0)
    total += searches * getattr(server, "WEB_SEARCH_PRICE_USD", 0.01)
    for model, stats in after.items():
        price = server.MODEL_PRICING.get(model)
        if not price:
            continue
        prev = before.get(model, {})
        total += (stats["input_tokens"] - prev.get("input_tokens", 0)) / 1e6 * price["input_per_mtok"]
        total += (stats["output_tokens"] - prev.get("output_tokens", 0)) / 1e6 * price["output_per_mtok"]
    return total


async def run_current(server, case: dict, image: bytes, read_pages: bool = True,
                      vision_image: bytes | None = None) -> dict:
    """The whole pipeline on one case, as a fresh upload. With vision_image,
    Vision gets that picture instead of the upload (#111)."""
    cid = f"EVAL_{case['id']}"
    (server.ORIGINALS_DIR / f"{cid}.jpg").write_bytes(image)
    meta = server._load_artwork_meta()
    meta["artwork"][cid] = {"original_filename": case["filename"]}
    server._save_artwork_meta(meta)

    seen: dict = {}
    real_vision = server._call_google_vision

    async def spy(api_key, image_b64):
        if vision_image is not None:
            image_b64 = base64.b64encode(vision_image).decode()
        seen["web"] = await real_vision(api_key, image_b64)
        return seen["web"]

    server._call_google_vision = spy
    real_reader = getattr(server, "_read_matching_pages", None)
    if not read_pages and real_reader:
        async def no_pages(web):
            return [], []
        server._read_matching_pages = no_pages
    usage_before = server._load_api_usage()
    start = time.monotonic()
    try:
        result = await server._analyze_artwork(cid)
        ai, error = result["ai_meta"], ""
    except Exception as e:  # a failed lookup is a result too
        ai, error = {}, f"{type(e).__name__}: {e}"
    finally:
        server._call_google_vision = real_vision
        if real_reader:
            server._read_matching_pages = real_reader
    seconds = time.monotonic() - start
    web = seen.get("web")
    sources = ai.get("sources") or []
    return {
        "result": grade(case["expected"], ai) if ai else "error",
        "title": ai.get("title", ""),
        "artist": ai.get("artist", ""),
        "confidence": ai.get("confidence", ""),
        "vision_hint": ai.get("vision_hint") or "",
        "source_returned": _source_found(web, case),
        "pages_fetched": sum(1 for s in sources if s.get("status") == "fetched"),
        "source_fetched": any(
            case.get("source_match") and case["source_match"] in s.get("url", "") and s.get("status") == "fetched"
            for s in sources
        ) if case.get("source_match") else None,
        "seconds": round(seconds, 1),
        "cost_usd": round(_cost(server, usage_before, server._load_api_usage()), 4),
        "description": ai.get("description", "")[:200],
        "error": error,
    }


async def run_look_harder(server, case: dict, image: bytes) -> dict:
    """The current lookup, then Look harder without a link (#112)."""
    first = await run_current(server, case, image)
    cid = f"EVAL_{case['id']}"
    job = {"content_id": cid, "state": "running", "stage": "search", "with_link": False, "link": None,
           "searches": 0, "pages": 0, "read_urls": []}
    usage_before = server._load_api_usage()
    start = time.monotonic()
    try:
        await server._look_harder(cid, "", job)
        ai, error = server._load_artwork_meta()["artwork"][cid].get("ai_meta") or {}, ""
    except Exception as e:
        ai, error = {}, f"{type(e).__name__}: {e}"
    return {
        "first_result": first["result"],
        "first_cost_usd": first["cost_usd"],
        "first_seconds": first["seconds"],
        "result": grade(case["expected"], ai) if ai else "error",
        "state": job.get("state", ""),
        "title": ai.get("title", ""),
        "artist": ai.get("artist", ""),
        "searches": job["searches"],
        "pages_read": job["pages"],
        "seconds": round(time.monotonic() - start, 1),
        "cost_usd": round(_cost(server, usage_before, server._load_api_usage()), 4),
        "description": ai.get("description", "")[:200],
        "error": error or (job.get("message") or ""),
    }


async def run_uncropped_vision(server, case: dict, original: bytes | None, key: str) -> dict:
    """Vision's web detection on the crop and on the whole picture (#111)."""
    if not case.get("image_url"):  # a made-up picture has no page to find
        return {"result": "skipped", "error": "needs an image_url"}
    from PIL import Image
    img = Image.open(io.BytesIO(original))
    row = {}
    for label, data in (("crop", _jpeg(_crop_16x9(img), (1280, 720))), ("full", _jpeg(img, (1280, 1280)))):
        web = await server._call_google_vision(key, base64.b64encode(data).decode())
        row[f"{label}_full_matches"] = len(web.get("fullMatchingImages", []))
        row[f"{label}_partial_matches"] = len(web.get("partialMatchingImages", []))
        row[f"{label}_source_returned"] = _source_found(web, case)
    if not case.get("source_match"):
        row["result"] = "no source page"
        return row
    gained = bool(row["full_source_returned"]) and not row["crop_source_returned"]
    lost = bool(row["crop_source_returned"]) and not row["full_source_returned"]
    row["result"] = "gained" if gained else "lost" if lost else "same"
    return row


def summarize(variant: str, cases: list[dict], rows: list[dict]) -> str:
    lines = [f"# Lookup evaluation: {variant}", "", f"{datetime.now():%Y-%m-%d %H:%M}, {len(rows)} cases", ""]
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    lines.append("| Result | Cases |\n|---|---|")
    lines += [f"| {k} | {v} |" for k, v in sorted(counts.items())]
    if variant == "look-harder":
        secs = sorted(r["seconds"] for r in rows if "seconds" in r)
        costs = sorted(r.get("cost_usd", 0) for r in rows)
        searches = [r.get("searches", 0) for r in rows]
        if secs:
            lines.append(
                f"\nLook harder: median {secs[len(secs) // 2]}s, longest {secs[-1]}s; "
                f"median cost ${costs[len(costs) // 2]:.3f}, highest ${costs[-1]:.3f}, "
                f"${sum(costs):.3f} in all; {sum(searches)} web searches "
                f"({sum(searches) / len(searches):.1f} a lookup)."
            )
            improved = sum(1 for r in rows if r.get("first_result") != "correct" and r["result"] == "correct")
            lines.append(f"Found by looking harder after the first lookup missed: {improved}.")
    if variant in ("current", "no-pages", "uncropped-lookup"):
        found = [r for r in rows if r.get("source_returned") is not None]
        if found:
            lines.append(f"\nVision returned the source page for {sum(bool(r['source_returned']) for r in found)} of {len(found)} cases with a known source.")
        secs = [r["seconds"] for r in rows if "seconds" in r]
        cost = sum(r.get("cost_usd", 0) for r in rows)
        if secs:
            lines.append(f"Median time {sorted(secs)[len(secs) // 2]}s, longest {max(secs)}s; model cost ${cost:.3f} in all.")
    lines += ["", "| Case | Group | Result | Title | Artist |", "|---|---|---|---|---|"]
    for c, r in zip(cases, rows):
        lines.append(f"| {c['id']} | {c.get('group', '')} | {r['result']} | {r.get('title', '')} | {r.get('artist', '')} |")
    return "\n".join(lines) + "\n"


VARIANTS = ("current", "no-pages", "look-harder", "uncropped-vision", "uncropped-lookup")


async def run_case(server, variant: str, case: dict, cache: Path, real_data: Path, gv_key: str) -> dict:
    from PIL import Image
    original = None
    if case.get("synthetic") is not None:
        original = synthetic_image(case["synthetic"])
    elif case.get("image_url"):
        original = _fetch_image(case, cache)
    if original is not None:
        upload = _jpeg(_crop_16x9(Image.open(io.BytesIO(original))), (1280, 720))
    else:
        upload = (real_data / ".cache" / "originals" / f"{case['content_id']}.jpg").read_bytes()
    if variant in ("current", "no-pages"):
        return await run_current(server, case, upload, read_pages=variant == "current")
    if variant == "uncropped-lookup":
        if not case.get("image_url"):
            return {"result": "skipped", "error": "needs an image_url"}
        whole = _jpeg(Image.open(io.BytesIO(original)), (1280, 1280))
        return await run_current(server, case, upload, vision_image=whole)
    if variant == "look-harder":
        return await run_look_harder(server, case, upload)
    return await run_uncropped_vision(server, case, original, gv_key)


def write_results(out_dir: Path, stem: str, variant: str, cases: list[dict], rows: list[dict]) -> None:
    fields = ["id", "group"] + sorted({k for r in rows for k in r})
    stem = output_stem(out_dir, stem)
    with open(out_dir / f"{stem}.csv", "x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for c, r in zip(cases, rows):
            w.writerow({"id": c["id"], "group": c.get("group", ""), **r})
    (out_dir / f"{stem}.md").write_text(summarize(variant, cases, rows))
    print(f"Wrote eval/results/{stem}.csv and .md")


def load_env(path: Path) -> None:
    """Load the project's .env without overriding what the shell exported."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(path, override=False)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", default=str(EVAL_DIR / "manifest.json"))
    ap.add_argument("--variants", default="current")
    ap.add_argument("--only", default="", help="comma-separated case ids")
    ap.add_argument("--yes", action="store_true", help="don't ask before spending")
    args = ap.parse_args()

    cases = json.loads(Path(args.manifest).read_text())["cases"]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    variants = args.variants.split(",")
    for c in cases:
        c.setdefault("filename", Path(urlparse(c.get("image_url", "")).path).name or f"{c['id']}.jpg")

    # Where this Docent keeps its keys and pictures (Docker: /data), read
    # before DOCENT_DATA_DIR is pointed at the throwaway folder. Load .env
    # first, as the server does, since DOCENT_DATA_DIR may be set there.
    load_env(ROOT / ".env")
    real_data = Path(os.environ.get("DOCENT_DATA_DIR") or ROOT)
    config_file = real_data / "ai_config.json"
    if not config_file.exists():
        print("No ai_config.json: set up Docent's AI keys first.")
        return 1
    downloads = sum(1 for c in cases if c.get("image_url") and not list((EVAL_DIR / ".cache").glob(f"{c['id']}.*")))
    calls = {"current": "1 Vision + 1-2 model calls", "no-pages": "1 Vision + 1-2 model calls",
             "uncropped-vision": "2 Vision calls", "uncropped-lookup": "1 Vision + 1-2 model calls",
             "look-harder": "the current lookup, then 1 streamed Claude search (at most 5 web searches)"}
    print(f"{len(cases)} cases; per case: " + "; ".join(f"{v}: {calls.get(v, '?')}" for v in variants))
    print(f"{downloads} images to download into eval/.cache/.")
    if not args.yes and input("Go ahead? [y/N] ").strip().lower() != "y":
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="docent-eval-"))
    try:
        (tmp / ".cache" / "originals").mkdir(parents=True)
        (tmp / ".cache" / "thumbnails").mkdir(parents=True)
        shutil.copy(config_file, tmp / "ai_config.json")
        os.environ["DOCENT_DATA_DIR"] = str(tmp)
        sys.path.insert(0, str(ROOT))
        import server  # noqa: E402  (paths are fixed when it's imported)
        from PIL import Image

        cache = EVAL_DIR / ".cache"
        cache.mkdir(parents=True, exist_ok=True)
        out_dir = EVAL_DIR / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        gv_key = json.loads(config_file.read_text()).get("google_vision", {}).get("api_key", "")

        for variant in variants:
            if variant not in VARIANTS:
                raise SystemExit(f"unknown variant {variant}")
            rows = []
            try:
                for case in cases:
                    # One case that can't run (a missing original, a failed
                    # download, an API error) is an error row, not the end of
                    # the run: the cases before it are already paid for.
                    try:
                        row = await run_case(server, variant, case, cache, real_data, gv_key)
                    except Exception as e:
                        row = {"result": "error", "error": f"{type(e).__name__}: {e}"}
                    rows.append(row)
                    print(f"{variant:>16}  {case['id']:<12} {row['result']:<8} {row.get('title', '')!s:.40} | {row.get('artist', '')}")
            finally:
                if rows:  # also after Ctrl-C: keep what was done
                    write_results(out_dir, f"{stamp}-{variant}", variant, cases[:len(rows)], rows)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # it holds a copy of the API keys
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
