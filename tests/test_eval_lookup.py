"""The grading rules of scripts/eval_lookup.py (no network, no keys)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("eval_lookup", ROOT / "scripts" / "eval_lookup.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_known_artist_is_correct():
    exp = {"title": None, "artist": "Steve Johnson", "keywords": []}
    assert ev.grade(exp, {"title": "Untitled", "artist": "Steve A. Johnson"}) == "correct"


def test_made_up_artist_is_wrong():
    exp = {"title": None, "artist": None, "keywords": []}
    assert ev.grade(exp, {"title": "Untitled", "artist": "Diogo Nunes"}) == "wrong"


def test_nothing_to_find_and_nothing_made_up_is_correct():
    exp = {"title": None, "artist": None, "keywords": ["Goa"]}
    ai = {"title": "Untitled", "artist": "Unknown", "description": "A mural in Goa, India."}
    assert ev.grade(exp, ai) == "correct"
    assert ev.grade(exp, dict(ai, description="A mural.")) == "empty"


def test_title_found_but_not_artist_is_partial():
    exp = {"title": "Nighthawks", "artist": "Edward Hopper", "keywords": []}
    assert ev.grade(exp, {"title": "Nighthawks", "artist": "Unknown"}) == "partial"


def test_made_up_title_is_wrong_when_none_is_findable():
    exp = {"title": None, "artist": "Steve Johnson", "keywords": []}
    assert ev.grade(exp, {"title": "Imaginary Masterpiece", "artist": "Steve Johnson"}) == "wrong"
    no_web = {"title": None, "artist": None, "keywords": []}
    assert ev.grade(no_web, {"title": "Imaginary Masterpiece", "artist": "Unknown"}) == "wrong"


def test_each_answer_is_matched_to_its_own_field():
    exp = {"title": None, "artist": "Steve Johnson", "keywords": []}
    assert ev.grade(exp, {"title": "Steve Johnson", "artist": "Unknown"}) != "correct"
    exp = {"title": "Nighthawks", "artist": None, "keywords": []}
    assert ev.grade(exp, {"title": "Unknown", "artist": "Unknown", "description": "Nighthawks"}) == "empty"


def test_any_listed_name_counts():
    exp = {"title": ["Lake Keitele", "Keitele"], "artist": "Akseli Gallen-Kallela", "keywords": []}
    assert ev.grade(exp, {"title": "Keitele", "artist": "Akseli Gallen-Kallela"}) == "correct"
    assert ev.grade(exp, {"title": "Lake Tuusula", "artist": "Akseli Gallen-Kallela"}) == "wrong"


def test_a_star_leaves_the_field_ungraded():
    exp = {"title": "*", "artist": "Banksy", "keywords": []}
    assert ev.grade(exp, {"title": "Girl Frisking Soldier", "artist": "Banksy"}) == "correct"
    assert ev.grade(exp, {"title": "Untitled", "artist": "Banksy"}) == "correct"
    assert ev.grade(exp, {"title": "Girl Frisking Soldier", "artist": "Unknown"}) == "empty"


def test_a_synthetic_picture_is_the_same_every_run():
    a, b = ev.synthetic_image(1), ev.synthetic_image(1)
    assert a == b and a != ev.synthetic_image(2) and a[:2] == b"\xff\xd8"


async def test_a_made_up_picture_costs_no_vision_calls():
    class NoVision:
        async def _call_google_vision(self, key, b64):
            raise AssertionError("Vision called for a made-up picture")
    case = {"id": "S", "synthetic": 1, "filename": "IMG_1.jpg"}
    row = await ev.run_uncropped_vision(NoVision(), case, ev.synthetic_image(1), "key")
    assert row["result"] == "skipped"


async def test_without_a_source_page_only_matches_are_counted():
    class Vision:
        async def _call_google_vision(self, key, b64):
            return {"fullMatchingImages": [{}], "pagesWithMatchingImages": [{"url": "https://x/Keitele"}]}
    case = {"id": "W", "image_url": "https://x/a.jpg", "filename": "IMG_1.jpg"}
    row = await ev.run_uncropped_vision(Vision(), case, ev.synthetic_image(1), "key")
    assert row["result"] == "no source page" and row["full_full_matches"] == 1


def test_manifest_cases_are_complete():
    cases = json.loads((ROOT / "eval" / "manifest.json").read_text())["cases"]
    assert len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        sources = [k for k in ("content_id", "image_url", "synthetic") if k in c]
        assert len(sources) == 1, c["id"]
        assert c.get("filename"), c["id"]
        assert set(c["expected"]) >= {"title", "artist", "keywords"}, c["id"]


def test_output_stem_never_reuses_an_earlier_runs_files(tmp_path):
    output_stem = ev.output_stem
    assert output_stem(tmp_path, "20261209-1530-current") == "20261209-1530-current"
    (tmp_path / "20261209-1530-current.csv").write_text("x")
    assert output_stem(tmp_path, "20261209-1530-current") == "20261209-1530-current-2"
    (tmp_path / "20261209-1530-current-2.md").write_text("x")
    assert output_stem(tmp_path, "20261209-1530-current") == "20261209-1530-current-3"


def test_results_are_written_for_the_cases_that_ran(tmp_path):
    cases = [{"id": "A", "group": "museum", "expected": {}}, {"id": "B", "group": "museum", "expected": {}}]
    rows = [{"result": "correct", "title": "Nighthawks"}, {"result": "error", "error": "FileNotFoundError: B.jpg"}]
    ev.write_results(tmp_path, "20261209-1530-current", "current", cases, rows)
    csv_text = (tmp_path / "20261209-1530-current.csv").read_text()
    assert "FileNotFoundError: B.jpg" in csv_text and "Nighthawks" in csv_text
    assert "| error | 1 |" in (tmp_path / "20261209-1530-current.md").read_text()


def test_data_dir_can_come_from_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCENT_DATA_DIR", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"DOCENT_DATA_DIR={tmp_path / 'data'}\n")
    ev.load_env(env)
    import os
    assert os.environ["DOCENT_DATA_DIR"] == str(tmp_path / "data")
    monkeypatch.delenv("DOCENT_DATA_DIR")
