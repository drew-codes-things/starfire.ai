import asyncio
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server_configs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import builtin_tools
import capped_replies
import citations
import deep_research
import search_server
import search_server_routes
import test_auto_model_routes
import web_search
from config import config
from measured_time import answers_within
from test_auto_model_routes import login

SETTINGS = "/api/search-server"
SERVER = "http://10.20.30.60:8888/find"
RESULT = '<div id="links"><a rel="nofollow" class="result__a" href="https://a.example">Site</a><a class="result__snippet">words</a></div>'
RESULT_START = '<a rel="nofollow" class="result__a" href="https://a.example">'
NOTHING = '<div id="links" class="results"><div class="no-results">No results.</div></div>'
HUMAN_CHECK = '<div id="links"></div><form id="challenge-form"><div class="anomaly-modal__title">One last step</div></form>'
served_app = test_auto_model_routes.app


@pytest.fixture
def app(served_app):
    served_app.include_router(search_server_routes.router)
    return served_app


@pytest.fixture
def outside(monkeypatch):
    real_client = httpx.AsyncClient
    asked = []
    answers = {"site": httpx.Response(200, text=RESULT), "server": httpx.ConnectError("no route")}

    def answer(request):
        asked.append(request)
        told = answers["site" if request.url.host == "html.duckduckgo.com" else "server"]
        if isinstance(told, Exception):
            raise told
        return told

    monkeypatch.setattr(web_search.httpx, "AsyncClient",
                        lambda **options: real_client(**{**options, "transport": httpx.MockTransport(answer)}))
    return SimpleNamespace(asked=asked, answers=answers)


def hosts(outside):
    return [request.url.host for request in outside.asked]


def search_web(query="lighthouse"):
    return asyncio.run(builtin_tools._search_web({"query": query}, citations.Ledger()))


def server_list(*results, **more):
    return httpx.Response(200, text=json.dumps({"results": list(results), **more}))


FOUND = {"title": "A <b>tower</b>", "url": "https://sea.example/a", "content": "Tall &amp; old [3]"}


def test_a_page_that_says_nothing_was_found_is_told_as_nothing_found(outside):
    outside.answers["site"] = httpx.Response(200, text=NOTHING)
    assert search_web() == "no results found"


@pytest.mark.parametrize("words", ["result__a", "challenge-form", "anomaly-modal"])
def test_a_page_that_repeats_the_words_searched_for_is_still_read_as_empty(outside, words):
    outside.answers["site"] = httpx.Response(200, text=f'<title>{words}</title><input name="q" value="{words}">{NOTHING}<p>{words}</p>')
    assert search_web(words) == "no results found"


@pytest.mark.parametrize("answer", [
    httpx.Response(202, text=HUMAN_CHECK), httpx.Response(403), httpx.Response(429), httpx.Response(200, text=HUMAN_CHECK),
    httpx.Response(202, text=NOTHING), httpx.Response(200, text="<p>hello</p>"), httpx.Response(200, text=""),
    httpx.Response(200, text='<div id="links"><a class="result__a new">changed</a></div>'),
    httpx.Response(200, text='<div id="links" class="results"></div>'), httpx.Response(200, text=NOTHING + HUMAN_CHECK)])
def test_a_site_that_refuses_is_told_as_refusing_and_asked_only_once(outside, answer):
    outside.answers["site"] = answer
    told = search_web()
    assert told == f"error: {web_search.SITE_REFUSES}" and "searching again now will not help" in told
    assert len(outside.asked) == 1


@pytest.mark.parametrize("answer", [httpx.ConnectError("gone"), httpx.ReadTimeout("slow"), httpx.Response(500)])
def test_a_site_that_cannot_be_reached_is_told_as_such(outside, answer):
    outside.answers["site"] = answer
    assert search_web() == f"error: {web_search.SITE_NOT_REACHED}"


def test_deep_research_tells_a_refused_search_and_reads_no_page(outside):
    outside.answers["site"] = httpx.Response(202, text=HUMAN_CHECK)

    async def chat(prompt):
        raise AssertionError("no report without sources")

    assert asyncio.run(deep_research.research("lighthouse", chat)) == f"error: {web_search.SITE_REFUSES}"


def test_without_a_server_only_the_site_is_asked(outside):
    assert json.loads(search_web())[0]["title"] == "Site"
    assert hosts(outside) == ["html.duckduckgo.com"]


def test_a_server_is_asked_first_and_its_results_are_cleaned_and_numbered_like_the_others(outside):
    search_server.setting().set_address(SERVER + "/")
    outside.answers["server"] = server_list(FOUND, *[{**FOUND, "url": f"https://sea.example/{n}"} for n in range(9)])
    found = json.loads(search_web("tall lighthouse"))
    [request] = outside.asked
    assert (request.method, request.url.path, dict(request.url.params)) == (
        "GET", "/find/search", {"q": "tall lighthouse", "format": "json"})
    assert found[0] == {"title": "A tower", "url": "https://sea.example/a", "snippet": "Tall & old (3)", "source": 1}
    assert [each["source"] for each in found] == [1, 2, 3, 4, 5]


def test_deep_research_uses_the_server_too(outside, monkeypatch):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = server_list(FOUND)

    async def no_page(client, url):
        return ""

    async def chat(prompt):
        return prompt

    monkeypatch.setattr(deep_research, "_fetch_page", no_page)
    assert "Tall & old" in asyncio.run(deep_research.research("lighthouse", chat))
    assert hosts(outside) == ["10.20.30.60"]


def test_a_server_that_finds_nothing_is_believed(outside):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = server_list(unresponsive_engines=[])
    assert search_web() == "no results found" and len(outside.asked) == 1


@pytest.mark.parametrize("answer, problem", [
    (httpx.ConnectError("no route"), web_search.SERVER_NOT_REACHED),
    (httpx.ReadTimeout("slow"), web_search.SERVER_NOT_REACHED),
    (httpx.Response(200, content=b" " * (web_search.MAX_SEARCH_PAGE_BYTES + 1)), web_search.SERVER_NOT_REACHED),
    (httpx.Response(403), web_search.SERVER_ALLOWS_NO_JSON),
    (httpx.Response(500), "the search server answered with status 500"),
    (httpx.Response(302, headers={"location": "http://elsewhere.example/"}), web_search.SERVER_POINTS_ELSEWHERE),
    (httpx.Response(200, text="<html>"), web_search.SERVER_SENT_NO_LIST),
    (httpx.Response(200, json=[1]), web_search.SERVER_SENT_NO_LIST),
    (httpx.Response(200, json={"results": "x"}), web_search.SERVER_SENT_NO_LIST),
    (server_list(unresponsive_engines=[["a", "CAPTCHA"]]), web_search.SERVER_ENGINES_SILENT)])
def test_a_server_that_fails_is_logged_and_the_site_is_asked_instead(outside, caplog, answer, problem):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = answer
    assert json.loads(search_web("private words"))[0]["title"] == "Site"
    assert hosts(outside) == ["10.20.30.60", "html.duckduckgo.com"]
    told = " ".join(record.getMessage() for record in caplog.records if record.name == "web_search")
    assert problem in told and "private words" not in told


def test_entries_of_a_server_in_a_wrong_shape_or_without_a_web_address_are_left_out(outside):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = server_list(None, 5, {}, {"url": "javascript:alert(1)"}, {"url": 7}, {**FOUND, "title": None, "content": 4})
    assert asyncio.run(web_search.search("x")) == [{"title": "", "url": "https://sea.example/a", "snippet": ""}]


def test_the_environment_names_a_server_until_an_admin_enters_one(monkeypatch, caplog):
    monkeypatch.setattr(config, "searxng_url", "http://box:8888")
    assert search_server.address() == "http://box:8888"
    search_server.setting().set_address(SERVER)
    assert search_server.address() == SERVER
    search_server.setting().set_address("")
    monkeypatch.setattr(config, "searxng_url", "http://sam:secret@box")
    assert search_server.address() == ""
    assert "SEARXNG_URL is not used" in caplog.text and "secret" not in caplog.text


def test_only_an_admin_sees_changes_and_tests_the_address(app, outside):
    sam, admin = login(app, "sam@example.com"), login(app, "admin@example.com")
    assert [sam.get(SETTINGS).status_code, sam.put(SETTINGS, json={"address": SERVER}).status_code,
            sam.post(SETTINGS + "/test", json={"address": SERVER}).status_code] == [403, 403, 403]
    assert admin.put(SETTINGS, json={"address": f" {SERVER} "}).json() == {"address": SERVER, "from_environment": ""}
    assert admin.get(SETTINGS).json()["address"] == SERVER
    for wrong in ("box:8888", "http://sam:pw@box", "file:///etc", "http://box/?q=1"):
        for refused in (admin.put(SETTINGS, json={"address": wrong}), admin.post(SETTINGS + "/test", json={"address": wrong})):
            assert refused.status_code == 400 and refused.json()["detail"] == search_server.NOT_AN_ADDRESS
    assert admin.get(SETTINGS).json()["address"] == SERVER and outside.asked == []


def test_the_test_button_counts_the_results_or_says_what_failed_and_saves_nothing(app, outside):
    admin = login(app, "admin@example.com")

    def tried(address):
        return admin.post(SETTINGS + "/test", json={"address": address}).json()

    outside.answers["server"] = server_list(*[FOUND] * 12)
    assert tried(SERVER) == {"asked": "server", "results": 12, "problem": ""}
    outside.answers["server"] = httpx.Response(403)
    assert tried(SERVER) == {"asked": "server", "results": 0, "problem": web_search.SERVER_ALLOWS_NO_JSON}
    assert hosts(outside) == ["10.20.30.60"] * 2
    outside.answers["site"] = httpx.Response(202, text=HUMAN_CHECK)
    assert tried("") == {"asked": "site", "results": 0, "problem": web_search.SITE_REFUSES}
    assert admin.get(SETTINGS).json()["address"] == ""


MEGABYTE = 1_000_000
LARGE_TEXTS = ["<", "<a", "&"]


@pytest.mark.parametrize("sign", LARGE_TEXTS)
def test_a_huge_text_of_signs_from_the_server_is_cleaned_at_once(outside, sign):
    huge = sign * (MEGABYTE // len(sign) // 2)
    outside.answers["server"] = server_list({**FOUND, "title": huge, "content": huge})
    with answers_within(0.5):
        [found] = asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))
    assert len(found["title"]) <= web_search.MAX_TITLE_CHARS and len(found["snippet"]) <= web_search.MAX_SNIPPET_CHARS


@pytest.mark.parametrize("page", [*(sign * (MEGABYTE // len(sign)) for sign in LARGE_TEXTS),
                                  *(RESULT_START + sign * (MEGABYTE // len(sign)) for sign in LARGE_TEXTS),
                                  RESULT_START * 20_000, (RESULT_START + "</a>") * 20_000, 'class="' * (MEGABYTE // 7),
                                  'class="no-' * (MEGABYTE // 10), "class='" + "no-result_ " * (MEGABYTE // 11)])
def test_a_huge_page_of_the_site_is_read_at_once(outside, page):
    outside.answers["site"] = httpx.Response(200, text=page)
    with answers_within(0.5):
        search_web()


def test_of_twenty_thousand_results_only_the_wanted_ones_are_cleaned(outside, monkeypatch):
    cleaned = []
    real = web_search._strip_tags
    monkeypatch.setattr(web_search, "_strip_tags", lambda *given: cleaned.append(given) or real(*given))
    outside.answers["server"] = server_list(*[FOUND] * 20_000)
    with answers_within(0.5):
        assert len(asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))) == 5
    assert len(cleaned) == 10


def test_a_list_of_empty_entries_is_looked_through_only_to_a_limit(outside, monkeypatch):
    looked_at = []
    real = web_search._result_of_the_server
    monkeypatch.setattr(web_search, "_result_of_the_server", lambda found: looked_at.append(1) or real(found))
    monkeypatch.setattr(capped_replies, "memory_for_values", lambda text, enough: pytest.fail("the values were counted"))
    outside.answers["server"] = server_list(*[{}] * (web_search.MAX_ENTRIES_LOOKED_AT - 1), FOUND, *[{}] * 400_000)
    assert [each["url"] for each in asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))] == [FOUND["url"]]
    assert len(looked_at) == web_search.MAX_ENTRIES_LOOKED_AT


def test_a_result_of_the_site_ends_where_the_next_one_starts(outside):
    without_words = RESULT_START + "First</a>"
    outside.answers["site"] = httpx.Response(200, text=without_words + RESULT)
    found = asyncio.run(web_search.ask_the_search_site("x", 5))
    assert [(each["title"], each["snippet"]) for each in found] == [("First", ""), ("Site", "words")]


def test_the_last_result_of_the_site_is_read_to_the_last_sign_of_the_page(outside):
    outside.answers["site"] = httpx.Response(200, text=RESULT_START + "Last</a>")
    assert [each["title"] for each in asyncio.run(web_search.ask_the_search_site("x", 5))] == ["Last"]


def test_a_result_of_the_site_is_read_only_to_its_limit(outside):
    far_away = "x" * web_search.MAX_RESULT_CHARS + '<a class="result__snippet">words</a>'
    outside.answers["site"] = httpx.Response(200, text=RESULT_START + "Far</a>" + far_away)
    [found] = asyncio.run(web_search.ask_the_search_site("x", 5))
    assert (found["title"], found["snippet"]) == ("Far", "")


@pytest.mark.parametrize("broken", ['<a rel="nofollow" class="result__a" href="">No link</a>', RESULT_START + "No end"])
def test_a_result_of_the_site_without_a_link_or_an_end_is_left_out(outside, broken):
    outside.answers["site"] = httpx.Response(200, text=broken + RESULT)
    assert [each["title"] for each in asyncio.run(web_search.ask_the_search_site("x", 5))] == ["Site"]


def test_a_result_whose_link_is_too_long_is_left_out_and_never_points_elsewhere(outside):
    too_long = "https://a.example/" + "x" * web_search.MAX_URL_CHARS
    outside.answers["server"] = server_list({**FOUND, "url": too_long}, FOUND)
    assert [each["url"] for each in asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))] == [FOUND["url"]]
    outside.answers["site"] = httpx.Response(200, text=RESULT.replace("https://a.example", too_long) + RESULT)
    assert [each["url"] for each in asyncio.run(web_search.ask_the_search_site("x", 5))] == ["https://a.example"]


def test_a_long_text_is_cut_without_half_a_tag_and_words_beside_signs_stay(outside):
    long = "w" * (web_search.MAX_TITLE_CHARS - 2) + "<b>bold</b>"
    outside.answers["server"] = server_list({**FOUND, "title": long, "content": "1 < 2 and <b>3</b> > 2"})
    found = asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))
    assert found[0]["title"] == "w" * (web_search.MAX_TITLE_CHARS - 2) and found[0]["snippet"] == "1 < 2 and 3 > 2"


def test_a_result_with_half_a_character_does_not_take_the_others_along(outside):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = server_list({**FOUND, "title": "a\ud800b", "content": "c\ud800"}, {**FOUND, "url": "https://x.example/\ud800"}, FOUND)
    assert [(each["title"], each["url"]) for each in json.loads(search_web())] == [
        ("a\ufffdb", "https://sea.example/a"), ("A tower", "https://sea.example/a")]


def test_a_search_for_half_a_character_is_sent_as_a_whole_one(outside):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = server_list(FOUND)
    assert json.loads(search_web("a\ud800"))[0]["title"] == "A tower"


def test_an_unexpected_fault_of_the_server_leads_to_the_site_and_is_told_by_the_test_button(app, outside, caplog):
    search_server.setting().set_address(SERVER)
    outside.answers["server"] = ZeroDivisionError("private words")
    assert json.loads(search_web("private words"))[0]["title"] == "Site"
    assert "ZeroDivisionError" in caplog.text and "private words" not in caplog.text
    told = login(app, "admin@example.com").post(SETTINGS + "/test", json={"address": SERVER}).json()
    assert told == {"asked": "server", "results": 0, "problem": web_search.SERVER_FAULT}


def test_a_server_that_sends_its_answer_in_drips_is_left_after_the_time_for_the_whole_answer(outside, monkeypatch):
    assert web_search.SEARCH_SECONDS == 8.0
    monkeypatch.setattr(web_search, "SEARCH_SECONDS", 0.3)

    async def drips():
        for _ in range(100):
            await asyncio.sleep(0.05)
            yield b" "

    outside.answers["server"] = httpx.Response(200, content=drips())
    with answers_within(2):
        with pytest.raises(web_search.SearchFailed, match=web_search.SERVER_NOT_REACHED):
            asyncio.run(web_search.ask_the_search_server(SERVER, "x", 5))
