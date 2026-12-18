"""Unit tests for pure/near-pure functions — no HTTP mocks needed."""
from __future__ import annotations

import json

import pytest

import server


# ---------------------------------------------------------------------------
# _parse_ai_response
# ---------------------------------------------------------------------------

class TestParseAiResponse:
    def test_raw_json(self):
        text = '{"title": "Starry Night", "artist": "Van Gogh"}'
        result = server._parse_ai_response(text)
        assert result == {"title": "Starry Night", "artist": "Van Gogh"}

    def test_fenced_json(self):
        text = '```json\n{"title": "Starry Night"}\n```'
        result = server._parse_ai_response(text)
        assert result["title"] == "Starry Night"

    def test_fenced_no_lang(self):
        text = '```\n{"title": "Starry Night"}\n```'
        result = server._parse_ai_response(text)
        assert result["title"] == "Starry Night"

    def test_json_after_prose(self):
        text = 'Here is the analysis:\n{"title": "Starry Night", "artist": "Van Gogh"}'
        result = server._parse_ai_response(text)
        assert result["title"] == "Starry Night"

    def test_invalid_text(self):
        assert server._parse_ai_response("no json here") is None

    def test_empty_string(self):
        assert server._parse_ai_response("") is None

    def test_nested_braces_in_strings(self):
        text = '{"title": "Still Life {with Flowers}", "artist": "Unknown"}'
        result = server._parse_ai_response(text)
        assert result["title"] == "Still Life {with Flowers}"

    def test_braces_in_the_prose_before_the_answer(self):
        # A Look harder reply carries its notes from the search before the
        # answer; a brace in them must not hide the answer.
        text = ('I searched for {graffiti flowers} and found nothing.\n\n'
                '```json\n{"title": "Untitled", "artist": "Unknown", "tags": ["a", "b"]}\n```')
        assert server._parse_ai_response(text) == {"title": "Untitled", "artist": "Unknown", "tags": ["a", "b"]}

    def test_the_last_object_is_the_answer(self):
        text = ('A draft: {"title": "Pond"}\nOn a closer look the page shows another picture.\n'
                '{"title": "Untitled", "artist": "Unknown"}')
        assert server._parse_ai_response(text) == {"title": "Untitled", "artist": "Unknown"}


# ---------------------------------------------------------------------------
# _extract_identification
# ---------------------------------------------------------------------------

class TestExtractIdentification:
    def test_empty_dict(self):
        title, artist, score, _ = server._extract_identification({})
        assert title == ""
        assert artist == ""
        assert score == 0.0

    def test_best_guess_labels_only(self):
        web = {"bestGuessLabels": [{"label": "The Starry Night"}],
               "pagesWithMatchingImages": [{"pageTitle": "The Starry Night print", "url": "https://shop.example/1"}]}
        title, artist, score, strength = server._extract_identification(web)
        assert title == "The Starry Night"
        assert artist == ""
        assert strength == "weak"

    def test_best_guess_no_page_mentions_is_dropped(self):
        # #108: MY_F0147, an abstract photo, got "beltracchi fälschungen".
        web = {"bestGuessLabels": [{"label": "beltracchi fälschungen"}],
               "pagesWithMatchingImages": [{"pageTitle": "Abstract wall art for sale", "url": "https://shop.example/2"}]}
        assert server._extract_identification(web)[0] == ""

    def test_museum_page_by_pattern(self):
        web = {
            "pagesWithMatchingImages": [{
                "pageTitle": "The Cornell Farm by Edward Hicks | Art Institute",
                "url": "https://artic.edu/artworks/12345",
            }],
        }
        title, artist, _, strength = server._extract_identification(web)
        assert title == "The Cornell Farm"
        assert artist == "Edward Hicks"
        assert strength == "strong"

    def test_wikipedia_pattern(self):
        web = {
            "pagesWithMatchingImages": [{
                "pageTitle": "Nighthawks (Edward Hopper) - Wikipedia",
                "url": "https://en.wikipedia.org/wiki/Nighthawks",
            }],
        }
        title, artist, _, _ = server._extract_identification(web)
        assert title == "Nighthawks"
        assert artist == "Edward Hopper"

    def test_non_museum_pages_skipped(self):
        web = {
            "pagesWithMatchingImages": [{
                "pageTitle": "Starry Night by Van Gogh",
                "url": "https://randomsite.com/art",
            }],
        }
        title, artist, _, _ = server._extract_identification(web)
        assert artist == ""

    def test_entity_fallback_for_artist(self):
        web = {
            "bestGuessLabels": [{"label": "The Starry Night"}],
            "pagesWithMatchingImages": [{"pageTitle": "The Starry Night poster, Vincent van Gogh", "url": "https://x.example/"}],
            "webEntities": [
                {"description": "Vincent van Gogh", "score": 1.2},
            ],
        }
        title, artist, _, _ = server._extract_identification(web)
        assert title == "The Starry Night"
        assert artist == "Vincent van Gogh"

    def test_generic_terms_filtered(self):
        web = {
            "bestGuessLabels": [{"label": "Some Painting"}],
            "webEntities": [
                {"description": "painting", "score": 2.0},
                {"description": "oil painting", "score": 1.5},
                {"description": "Claude Monet", "score": 0.8},
            ],
            "pagesWithMatchingImages": [{"pageTitle": "Claude Monet prints", "url": "https://x.example/"}],
        }
        _, artist, _, _ = server._extract_identification(web)
        assert artist == "Claude Monet"

    def test_museum_entities_filtered(self):
        web = {
            "bestGuessLabels": [{"label": "Some Painting"}],
            "webEntities": [
                {"description": "National Gallery of Art", "score": 1.5},
                {"description": "Rembrandt", "score": 0.7},
            ],
            "pagesWithMatchingImages": [{"pageTitle": "The Night Watch, Rembrandt", "url": "https://x.example/"}],
        }
        _, artist, _, _ = server._extract_identification(web)
        assert artist == "Rembrandt"

    def test_low_score_entities_skipped(self):
        web = {
            "bestGuessLabels": [{"label": "Some Painting"}],
            "webEntities": [
                {"description": "J.M.W. Turner", "score": 0.3},
            ],
        }
        _, artist, _, _ = server._extract_identification(web)
        assert artist == ""

    def test_generic_best_guess_does_not_become_the_title(self):
        # #103, from #71: "artwork" was the title and the real title the artist.
        web = {
            "bestGuessLabels": [{"label": "artwork"}],
            "webEntities": [
                {"description": "Sunset on the Seine at Lavacourt, Winter Effect", "score": 0.93},
                {"description": "Claude Monet", "score": 0.71},
                {"description": "Painting", "score": 0.6},
            ],
            "pagesWithMatchingImages": [{"pageTitle": "Claude Monet: Sunset on the Seine", "url": "https://x.example/"}],
        }
        title, artist, _, _ = server._extract_identification(web)
        assert title == "Sunset on the Seine at Lavacourt, Winter Effect"
        assert artist == "Claude Monet"

    def test_vague_best_guesses_are_dropped(self):
        # Seen on a real Frame: a text card came back as "style" (score 0.28).
        for guess in ("style", "Font", "text"):
            web = {"bestGuessLabels": [{"label": guess}]}
            assert server._extract_identification(web)[0] == ""

    def test_title_like_entity_is_never_the_artist(self):
        web = {
            "bestGuessLabels": [{"label": "Water Lilies"}],
            "webEntities": [
                {"description": "Water Lilies", "score": 1.1},
                {"description": "Bridge over a Pond of Water Lilies", "score": 0.9},
            ],
        }
        # With no page naming it, the best guess is no title, but it still
        # isn't taken for the artist.
        title, artist, _, _ = server._extract_identification(web)
        assert (title, artist) == ("Bridge over a Pond of Water Lilies", "")
        web["pagesWithMatchingImages"] = [{"pageTitle": "Monet, Water Lilies", "url": "https://x.example/"}]
        title, artist, _, _ = server._extract_identification(web)
        assert title == "Water Lilies"
        assert artist == ""

    def test_names_with_particles_still_count_as_artists(self):
        for name in ("Vincent van Gogh", "Leonardo da Vinci", "Pieter Bruegel the Elder"):
            web = {"bestGuessLabels": [{"label": "A landscape"}],
                   "webEntities": [{"description": name, "score": 0.8}],
                   "pagesWithMatchingImages": [{"pageTitle": f"A landscape by {name}", "url": "https://x.example/"}]}
            assert server._extract_identification(web)[1] == name

    def test_entities_alone_give_a_hint(self):
        web = {"webEntities": [{"description": "Edward Hopper", "score": 0.9}],
               "pagesWithMatchingImages": [{"pageTitle": "Edward Hopper - Prints", "url": "https://x.example/"}]}
        title, artist, _, strength = server._extract_identification(web)
        assert (title, artist, strength) == ("", "Edward Hopper", "weak")

    def test_entity_no_page_names_is_not_an_artist(self):
        # #108: MY_F0145 got "Dipinto Astratto", Italian for "abstract painting".
        web = {"webEntities": [{"description": "Dipinto Astratto", "score": 0.9}],
               "pagesWithMatchingImages": [{"pageTitle": "Acrylic Painting Technique - YouTube", "url": "https://youtube.com/"}]}
        assert server._extract_identification(web)[1] == ""

    # #108: what Vision returned for five Unsplash uploads (MY_F0144 to F0148).
    UNSPLASH_CASES = {
        "F0144": {"bestGuessLabels": [{"label": "art"}],
                  "webEntities": [{"description": "Drawing", "score": 0.7}]},
        "F0145": {"webEntities": [{"description": "Acrylic Paint", "score": 0.6}]},
        "F0146": {"bestGuessLabels": [{"label": "Abstract art"}],
                  "webEntities": [{"description": "Contemporary art", "score": 0.6}]},
        "F0147": {"bestGuessLabels": [{"label": "beltracchi fälschungen"}],
                  "webEntities": [{"description": "Abstract art", "score": 0.6}]},
        "F0148": {"webEntities": [{"description": "Drawing", "score": 0.7}],
                  "pagesWithMatchingImages": [{
                      "pageTitle": "Woman illustration painting - Free Photo on Unsplash",
                      "url": "https://unsplash.com/photos/woman-illustration-painting-Wa9ilX9XYOI"}]},
    }

    def test_category_words_never_become_hints(self):
        for name, web in self.UNSPLASH_CASES.items():
            title, artist, _, strength = server._extract_identification(web)
            assert (title, artist, strength) == ("", "", ""), name

    def test_titles_may_hold_category_words(self):
        web = {"bestGuessLabels": [{"label": "Portrait of Dr. Gachet"}],
               "pagesWithMatchingImages": [{"pageTitle": "Portrait of Dr. Gachet - Van Gogh", "url": "https://x.example/"}]}
        assert server._extract_identification(web)[0] == "Portrait of Dr. Gachet"

    def test_name_needs_a_page_that_says_it(self):
        entity = {"webEntities": [{"description": "Banksy", "score": 0.9}]}
        assert server._extract_identification(entity)[1] == ""
        backed = dict(entity, pagesWithMatchingImages=[{"pageTitle": "Girl with Balloon by Banksy", "url": "https://x.example/"}])
        assert server._extract_identification(backed)[1] == "Banksy"

    def test_names_holding_category_words_are_not_artists(self):
        for desc in ("Abstract Expressionism", "Oil Paint", "Street Art Mural"):
            web = {"webEntities": [{"description": desc, "score": 0.9}]}
            assert server._extract_identification(web)[1] == "", desc


class TestVisionRaw:
    def test_keeps_the_useful_parts(self):
        raw = server._vision_raw({
            "bestGuessLabels": [{"label": "art"}],
            "webEntities": [{"description": "Drawing", "score": 0.7123}],
            "pagesWithMatchingImages": [{"url": "https://unsplash.com/p", "pageTitle": "Woman"}],
            "fullMatchingImages": [{}, {}],
            "partialMatchingImages": [{}],
        })
        assert raw == {"best_guess": "art", "entities": [["Drawing", 0.71]],
                       "pages": [["https://unsplash.com/p", "Woman"]],
                       "full_matches": 2, "partial_matches": 1}

    def test_stays_small(self):
        long = "x" * 500
        raw = server._vision_raw({
            "bestGuessLabels": [{"label": long}],
            "webEntities": [{"description": long, "score": 1}] * 20,
            "pagesWithMatchingImages": [{"url": "https://e.com/" + long, "pageTitle": long}] * 20,
        })
        assert len(json.dumps(raw).encode()) <= 1024


# ---------------------------------------------------------------------------
# _extract_folder_id
# ---------------------------------------------------------------------------

class TestExtractFolderId:
    def test_folders_url(self):
        url = "https://drive.google.com/drive/folders/1A2B3C4D5E"
        assert server._extract_folder_id(url) == "1A2B3C4D5E"

    def test_id_query_param(self):
        url = "https://drive.google.com/open?id=1A2B3C4D5E"
        assert server._extract_folder_id(url) == "1A2B3C4D5E"

    def test_no_match(self):
        assert server._extract_folder_id("https://google.com") is None

    def test_empty_string(self):
        assert server._extract_folder_id("") is None


# ---------------------------------------------------------------------------
# _build_analysis_prompt
# ---------------------------------------------------------------------------

class TestBuildAnalysisPrompt:
    def test_thumbnail_source(self):
        prompt = server._build_analysis_prompt("low-resolution thumbnail", "TEST001")
        assert "small thumbnail" in prompt

    def test_original_source(self):
        prompt = server._build_analysis_prompt("high-resolution original", "TEST001")
        assert "high-resolution" in prompt

    def test_filename_hint_included(self, tmp_data_dir):
        meta = {"artwork": {"TEST001": {"original_filename": "Starry Night - Van Gogh.jpg"}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        prompt = server._build_analysis_prompt("thumbnail", "TEST001")
        assert "Starry Night - Van Gogh.jpg" in prompt

    def test_photo_site_filename_names_the_photographer(self, tmp_data_dir):
        # #110: MY_F0148 credited the Unsplash photographer as the artist.
        meta = {"artwork": {"TEST001": {"original_filename": "diogo-nunes-Wa9ilX9XYOI-unsplash_cropped.jpg"}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        prompt = server._build_analysis_prompt("thumbnail", "TEST001")
        assert "Unsplash's download pattern: 'Diogo Nunes' is the photographer" in prompt
        assert "depends on what the picture is" in prompt
        assert "may contain artist/title information" not in prompt

    @pytest.mark.parametrize("filename,page", [
        ("krakograff-textures-Ajtbl9TvIqw-unsplash_cropped.jpg", "https://unsplash.com/photos/Ajtbl9TvIqw"),
        ("steve-a-johnson-LOnPLLM4rpQ-unsplash (1).jpg", "https://unsplash.com/photos/LOnPLLM4rpQ"),
        ("pexels-steve-1871505.jpg", "https://www.pexels.com/photo/1871505/"),
        ("pexels-steve-12345-1871505.jpg", "https://www.pexels.com/photo/1871505/"),
        ("IMG_2041.jpg", None),
        ("", None),
    ])
    def test_photo_site_page_from_filename(self, filename, page):
        assert server._photo_site_page(filename) == page

    def test_prompt_says_when_a_photograph_is_the_work(self):
        # #112 testing: an Unsplash photo of a graffiti-covered wall came back
        # "Untitled, Unknown" though its page named the photo and photographer.
        prompt = " ".join(server._build_analysis_prompt("thumbnail", "TEST001").split())
        assert "the photograph is the work" in prompt
        assert "the photographer as the artist" in prompt
        assert '"Photograph (Samsung Galaxy S9+)"' in prompt
        # ...but a photographer still isn't credited for someone else's artwork.
        assert "the photographer is not its artist unless a page says they made the artwork itself" in prompt
        assert "only says who took the photo, so it is not enough" in prompt
        assert "never from a page about a similar photo" in prompt
        assert "don't use it as the artwork's title" in prompt
        assert "{photo_note}" not in prompt

    def test_hash_filename_suppressed(self, tmp_data_dir):
        meta = {"artwork": {"TEST001": {"original_filename": "full_landscape_abcdef1234567890abcdef1234567890.jpg"}}}
        (tmp_data_dir / "artwork_meta.json").write_text(json.dumps(meta))
        prompt = server._build_analysis_prompt("thumbnail", "TEST001")
        assert "full_landscape_" not in prompt

    def test_weak_vision_hint_is_worded_as_a_mention(self):
        prompt = server._build_analysis_prompt(
            "thumbnail", "TEST001", vision_artist="Steve Johnson", vision_strength="weak",
        )
        assert "results mention: Steve Johnson" in prompt
        assert "often unrelated" in prompt
        assert "strong context" not in prompt

    def test_no_vision_hint_without_one(self):
        prompt = server._build_analysis_prompt("thumbnail", "TEST001", vision_strength="")
        assert "reverse-image" not in prompt

    def test_vision_hint_included(self):
        prompt = server._build_analysis_prompt(
            "thumbnail", "TEST001",
            vision_title="The Starry Night", vision_artist="Vincent van Gogh",
        )
        assert "Google reverse-image search" in prompt
        assert "The Starry Night" in prompt
        assert "Vincent van Gogh" in prompt


class TestPhotoSiteCredit:
    def test_unsplash_downloads(self):
        cases = {
            "krakograff-textures-Ajtbl9TvIqw-unsplash_cropped.jpg": "Krakograff Textures",
            "steve-a-johnson-LOnPLLM4rpQ-unsplash_cropped.jpg": "Steve A Johnson",
            "steve-a-johnson-YJQeI8JLBLs-unsplash.jpg": "Steve A Johnson",
            "mayur-deshpande-zZPeoLxLRyM-unsplash_cropped.jpg": "Mayur Deshpande",
            "diogo-nunes-Wa9ilX9XYOI-unsplash (1).jpg": "Diogo Nunes",
        }
        for filename, name in cases.items():
            assert server._photo_site_credit(filename) == {
                "name": name, "role": "photographer", "site": "Unsplash"}, filename

    def test_pexels_downloads(self):
        assert server._photo_site_credit("pexels-steve-johnson-1047540.jpg")["name"] == "Steve Johnson"
        assert server._photo_site_credit("pexels-ana-bregantin-1930237-3618545.jpg")["name"] == "Ana Bregantin"
        assert server._photo_site_credit("pexels-photo-1047540.jpeg") is None

    def test_other_filenames_name_no_one(self):
        for filename in ("Starry Night - Van Gogh.jpg", "IMG_1234.jpg", "",
                         "full_landscape_abcdef1234567890.jpg", "my-unsplash.jpg"):
            assert server._photo_site_credit(filename) is None, filename


def test_mask_key():
    assert server._mask_key("example-key-1234") == "...1234"
    assert server._mask_key("abcd") == "****"
    assert server._mask_key("") == "****"
