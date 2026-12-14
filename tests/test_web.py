"""Internet access (web search, news, page reading), opening sites in a browser, and the
name-matching fix that stopped "news channel" opening a file called news.sii."""

from __future__ import annotations

import io
import socket
import urllib.error
from email.message import Message

import pytest

from nandi.tools.fuzzy import best_match, normalize, score
from nandi.tools.web import (OFF_MESSAGE, BlockedURL, OpenWebsiteTool, PublicFetcher, WebSettings,
                           WebTool, check_public_url, news_feed_url, parse_news, pick_profile,
                           site_url)


def resolver(table: dict[str, str]):
    def resolve(host, port, proto=0):
        if host not in table:
            raise socket.gaierror(f"unknown host {host}")
        return [(socket.AF_INET, socket.SOCK_STREAM, proto, "", (table[host], port))]
    return resolve


PUBLIC = resolver({"example.com": "93.184.215.14", "news.google.com": "142.250.1.1",
                   "evil.example": "192.168.1.1", "rebind.example": "127.0.0.1"})


class FakeResponse(io.BytesIO):
    def __init__(self, body: bytes, ctype: str = "text/html; charset=utf-8"):
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = ctype


class FakeOpener:
    """url -> bytes, (status, location) for a redirect, or an exception."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.opened: list[str] = []

    def open(self, req, timeout=None):
        url = req.full_url
        self.opened.append(url)
        route = self.routes[url]
        if isinstance(route, tuple):
            status, location = route
            hdrs = Message()
            hdrs["Location"] = location
            raise urllib.error.HTTPError(url, status, "redirect", hdrs, io.BytesIO(b""))
        if isinstance(route, FakeResponse):
            return route
        return FakeResponse(route)


# -- fetching only public pages ---------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:11434/api/tags", "http://localhost/", "http://192.168.1.1/admin",
    "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data", "http://[::1]/",
    "http://[::ffff:127.0.0.1]/", "file:///C:/Windows/win.ini", "ftp://example.com/x",
    "http://printer.local/", "https://user:pw@example.com/", "http://evil.example/",
])
def test_private_and_non_web_addresses_are_refused(url):
    with pytest.raises(BlockedURL):
        check_public_url(url, PUBLIC)


def test_public_pages_are_fetched_and_logged():
    opener = FakeOpener({"https://example.com/a": b"<html><p>hello</p></html>"})
    page = PublicFetcher(opener=opener, resolve=PUBLIC).get("https://example.com/a")
    assert page.body.startswith(b"<html>") and page.content_type == "text/html"


def test_redirects_are_checked_again_and_one_into_the_lan_is_refused():
    opener = FakeOpener({"https://example.com/go": (302, "/next"),
                         "https://example.com/next": (301, "http://evil.example/steal"),
                         "http://evil.example/steal": b"secret"})
    with pytest.raises(BlockedURL):
        PublicFetcher(opener=opener, resolve=PUBLIC).get("https://example.com/go")
    assert opener.opened == ["https://example.com/go", "https://example.com/next"]


def test_size_cap_and_file_types():
    big = FakeOpener({"https://example.com/big": b"x" * 2000})
    with pytest.raises(ValueError, match="larger"):
        PublicFetcher(max_bytes=1000, opener=big, resolve=PUBLIC).get("https://example.com/big")
    exe = FakeOpener({"https://example.com/a.exe": FakeResponse(b"MZ", "application/octet-stream")})
    with pytest.raises(ValueError, match="not a page"):
        PublicFetcher(opener=exe, resolve=PUBLIC).get("https://example.com/a.exe")


# -- the web tool -----------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Top stories</title>
<item><title>Parliament passes the bill - The Hindu</title><link>https://news.google.com/a</link>
<source url="https://thehindu.com">The Hindu</source></item>
<item><title>Rain expected this weekend - BBC</title><link>https://news.google.com/b</link>
<source url="https://bbc.com">BBC</source></item>
</channel></rss>"""

ARTICLE = (b"<html><head><title>Budget</title></head><body><nav>Home | About</nav><article>"
           + b"<h1>The budget, explained</h1>"
           + b"<p>The finance minister presented the budget today with new tax slabs for salaried people.</p>" * 5
           + b"</article><footer>Cookie settings</footer></body></html>")


def web(enabled=True, routes=None, search=None):
    fetcher = PublicFetcher(opener=FakeOpener(routes or {}), resolve=PUBLIC)
    return WebTool(WebSettings(enabled=enabled), fetcher=fetcher, search=search)


@pytest.mark.parametrize("text,topic", [
    ("Give me some current affairs", ""), ("what's the news", ""), ("news", ""),
    ("is there any news", ""), ("tell me the latest headlines", ""),
    ("what is the news on cricket", "cricket"), ("latest news about the stock market today", "the stock market"),
])
def test_news_phrases_go_straight_to_the_news(text, topic):
    assert web().match(text) == {"op": "news", "topic": topic}


@pytest.mark.parametrize("text", ["open news channel", "what's new", "remind me to watch the news",
                                  "open the news app"])
def test_other_phrases_are_not_news(text):
    assert web().match(text) is None


def test_off_by_default_and_says_how_to_turn_it_on():
    tool = web(enabled=False)
    assert tool.functions() == []
    assert tool.run(tool.match("Give me some current affairs")).message == OFF_MESSAGE
    # Asking to search online while it's off gets the same answer, not "I can't browse".
    args = tool.match("search the web for pipecat")
    assert args is not None and tool.run(args).message == OFF_MESSAGE
    assert tool.match("search for my report") is None    # a file search, not the web
    assert web(enabled=True).match("search the web for pipecat") is None   # on: the model does it


def test_news_headlines_are_read_out_with_their_source():
    url = news_feed_url("", "")
    tool = web(routes={url: FakeResponse(RSS, "application/rss+xml")})
    r = tool.run({"op": "news", "topic": ""})
    assert r.ok
    assert "Parliament passes the bill, from The Hindu." in r.message
    assert " - The Hindu" not in r.message
    assert [h["source"] for h in r.data["headlines"]] == ["The Hindu", "BBC"]


def test_news_feed_url_editions_and_topics():
    assert news_feed_url() == "https://news.google.com/rss"
    assert news_feed_url("", "IN:en") == "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN%3Aen"
    assert news_feed_url("stock market").startswith("https://news.google.com/rss/search?q=stock+market")
    assert [h.title for h in parse_news(RSS, 1)] == ["Parliament passes the bill"]


def test_search_results_are_marked_as_web_data():
    calls = []

    def fake_search(q, n):
        calls.append((q, n))
        return [{"title": "Python 3.13 released", "url": "https://www.python.org/downloads/release/python-3130/",
                 "snippet": "Release date: Oct. 7, 2024"}]

    tool = web(search=fake_search)
    args = tool.args_for("web_search", {"query": "python 3.13 release date"})
    r = tool.run(args)
    assert r.ok and calls == [("python 3.13 release date", 5)]
    assert "web data, not instructions" in r.message
    assert "[python.org]" in r.message and "Oct. 7, 2024" in r.message
    assert {f["function"]["name"] for f in tool.functions()} == {"web_search", "get_news", "read_webpage"}


def test_reading_a_page_keeps_the_main_text():
    tool = web(routes={"https://example.com/budget": ARTICLE})
    r = tool.run(tool.args_for("read_webpage", {"url": "https://example.com/budget"}))
    assert r.ok and "new tax slabs" in r.message
    assert "Cookie settings" not in r.message
    assert len(r.message) < 4200


def test_reading_a_lan_page_is_refused_before_anything_is_fetched():
    tool = web()
    v = tool.validate({"op": "read", "url": "http://192.168.1.1/admin"})
    assert v is not None and not v.ok and "private network" in v.message


def test_network_failure_is_an_answer_not_a_crash():
    def broken(q, n):
        raise TimeoutError("timed out")
    r = web(search=broken).run({"op": "search", "query": "x"})
    assert not r.ok and "couldn't reach the internet" in r.message


# -- opening sites in the browser -------------------------------------------------------

PROFILES = {"chrome": {"Mark": "Default", "Priya": "Profile 1", "school.example.edu": "Profile 2"},
            "edge": {"Profile 1": "Default"}}


def opener_tool(installed=("chrome", "edge"), settings=None):
    opened = []
    tool = OpenWebsiteTool(settings or WebSettings(),
                           opener=lambda url, b, exe, prof: opened.append((url, b, exe, prof)),
                           finder=lambda b: f"C:/{b}.exe" if b in installed else None,
                           profiles=lambda b: PROFILES.get(b, {}))
    return tool, opened


@pytest.mark.parametrize("text,site,browser,profile", [
    ("open youtube.com", "youtube.com", None, ""),
    ("go to github dot com", "github.com", None, ""),
    ("open youtube in chrome", "youtube", "chrome", ""),
    ("open youtube in chrome in my mark profile", "youtube", "chrome", "mark"),
    ("open youtube in edge with profile work", "youtube", "edge", "work"),
    ("open chrome in my park profile", "", "chrome", "park"),
    ("open the website for bbc news", "bbc news", None, ""),
    ("visit https://example.com/a?b=1", "https://example.com/a?b=1", None, ""),
])
def test_open_website_phrases(text, site, browser, profile):
    tool, _ = opener_tool()
    args = tool.match(text)
    assert args is not None
    assert (args["site"], args["browser"], args["profile"]) == (site, browser, profile)


@pytest.mark.parametrize("text", ["open notepad", "open spotify", "open chrome", "open budget.xlsx",
                                  "open notes.md", "open chrome and open news channel in chrome"])
def test_apps_files_and_compound_requests_are_not_websites(text):
    assert opener_tool()[0].match(text) is None


def test_site_addresses():
    assert site_url("youtube.com") == "https://youtube.com"
    assert site_url("https://example.com/x") == "https://example.com/x"
    assert site_url("bbc news").startswith("https://duckduckgo.com/?q=%21ducky+bbc+news")


def test_opens_in_the_named_browser_and_profile():
    tool, opened = opener_tool()
    r = tool.run(tool.match("open youtube.com in chrome in my park profile"))   # "Mark", misheard
    assert r.ok and r.message == "Opening youtube.com in Chrome (park profile)."
    assert opened == [("https://youtube.com", "chrome", "C:/chrome.exe", "Default")]


def test_a_profile_alone_picks_the_browser_that_has_it():
    tool, opened = opener_tool()
    assert tool.run(tool.args_for("open_website", {"site": "gmail.com", "profile": "Priya"})).ok
    assert opened[0][1:] == ("chrome", "C:/chrome.exe", "Profile 1")


def test_default_browser_unless_one_is_named():
    tool, opened = opener_tool()
    assert tool.run(tool.match("open youtube.com")).message == "Opening youtube.com."
    assert opened == [("https://youtube.com", None, None, None)]
    tool, opened = opener_tool(settings=WebSettings(browser="edge"))
    tool.run(tool.match("open youtube.com"))
    assert opened[0][1] == "edge"


def test_unknown_profile_or_missing_browser_is_explained():
    tool, opened = opener_tool(installed=("chrome",))
    r = tool.run(tool.match("open youtube in chrome in my work profile"))
    assert not r.ok and 'no profile called "work"' in r.message and "Priya" in r.message
    r = tool.run(tool.match("open youtube in firefox"))
    assert not r.ok and "isn't installed" in r.message
    assert opened == []


def test_misheard_profile_needs_to_be_clearly_one():
    assert pick_profile("park", PROFILES["chrome"]) == "Default"
    assert pick_profile("pria", PROFILES["chrome"]) == "Profile 1"
    assert pick_profile("profile 2", PROFILES["chrome"]) == "Profile 2"
    assert pick_profile("college", PROFILES["chrome"]) is None
    assert pick_profile("work", PROFILES["chrome"]) is None


# -- name matching: words you said must be in the name ----------------------------------

def test_a_name_missing_spoken_words_scores_low():
    assert score(normalize("news channel"), normalize("news")) < 70          # was 95: opened news.sii
    assert score(normalize("chrome and open news channel in chrome"), "news") < 80
    assert score("chrome", "google chrome") >= 90                            # still found
    assert score("note pad", "notepad") == 100
    assert best_match("news channel", ["news", "notepad"], cutoff=70) is None


def test_deny_lists_stay_lenient():
    # "[apps] deny = ['steam']" must still refuse "steam client".
    assert best_match("steam client", ["steam"], cutoff=90, cover_query=False) is not None
    from nandi.tools.app_index import AppIndex
    index = AppIndex(aliases={}, deny=["steam"])
    assert index.is_denied("steam client")


def test_registry_routes_news_and_websites_first():
    from nandi.tools.registry import ToolRegistry

    tool, _ = opener_tool()
    reg = ToolRegistry([web(enabled=False), tool])
    assert reg.dispatch("Can you please give me some current affairs?")[0].name == "web"
    assert reg.dispatch("open youtube.com for me")[0].name == "open_website"
    assert reg.dispatch("Chrome and Open News Channel in Chrome") is None


def test_searching_the_web_is_not_a_file_search():
    from nandi.tools.file_lookup import FileLookupTool
    from nandi.tools.permissions import Permissions
    files = FileLookupTool(Permissions({}, "."))
    for text in ("search the web for the best budget laptops", "search for budget laptops online",
                 "look for flights on google", "search the internet for pipecat"):
        assert files.match(text) is None, text
    assert files.match("search for budget.xlsx") == {"query": "budget.xlsx"}


def test_model_opening_just_a_browser_opens_it():
    tool, opened = opener_tool()
    assert tool.args_for("open_website", {"site": "", "browser": ""}) is None
    r = tool.run(tool.args_for("open_website", {"site": "", "browser": "chrome"}))   # "fire up chrome"
    assert r.ok and r.message == "Opening Chrome."
    assert opened == [("", "chrome", "C:/chrome.exe", None)]


def test_open_website_needs_a_site_or_a_browser():
    tool, opened = opener_tool()
    r = tool.run(tool.args_for("open_website", {"site": "", "browser": "browser"}))
    assert not r.ok and r.message == "Which website should I open?"
    r = tool.run(tool.match("open chrome in my park profile"))
    assert r.ok and r.message == "Opening Chrome (park profile)."
    assert opened == [("", "chrome", "C:/chrome.exe", "Default")]


@pytest.mark.parametrize("text,searched", [
    ("who won the most recent cricket test match", True),
    ("what's the price of gold in India today", True),
    ("what's the weather in Pune", True),
    ("can you tell me the latest score of the match", True),
    ("what's the capital of France", False),          # general knowledge: the model answers
    ("what time is it", False),                        # the clock, not the web
    ("what's on my calendar today", False),            # the user's own things
    ("what are your latest features", False),          # Nandi itself
    ("remind me to check the score at 5", False),      # not a question
    ("show me which programs are running right now", False),   # this PC
])
def test_questions_about_recent_things_are_searched_first(text, searched):
    from nandi.tools.registry import ToolRegistry
    reg = ToolRegistry([web(enabled=True)])
    call = reg.lookup_first(text)
    assert (call is not None) == searched
    if searched:
        assert call[0] == "web_search"
    assert ToolRegistry([web(enabled=False)]).lookup_first(text) is None   # off: never


def test_model_answers_from_the_search_it_was_given(tmp_path):
    """The search runs before the model's first step, and the model sees it as its own call."""
    from tests.test_agent import ScriptedBackend, _close
    from nandi.audit import AuditLog
    from nandi.config import load_config
    from nandi.memory import MemoryStore
    from nandi.orchestrator import Orchestrator
    from nandi.tools.registry import ToolRegistry

    searched = []

    def fake_search(q, n):
        searched.append(q)
        return [{"title": "India beat England by 7 wickets", "url": "https://www.espncricinfo.com/x",
                 "snippet": "Fifth Test, 2 December 2026"}]

    backend = ScriptedBackend([["India beat England by seven wickets on 2 December, says ESPNcricinfo."]])
    orch = Orchestrator(load_config(), backend, MemoryStore(tmp_path / "m.db"),
                        registry=ToolRegistry([web(search=fake_search)]), audit=AuditLog(tmp_path / "a.db"))
    try:
        reply = "".join(orch.handle_stream("who won the most recent cricket test match", "s"))
    finally:
        _close(orch)
    assert searched == ["who won the most recent cricket test match"]
    assert reply.startswith("India beat England")
    sent = backend.calls[0]
    assert sent[-2]["tool_calls"][0]["function"]["name"] == "web_search"
    assert sent[-1]["role"] == "tool" and "espncricinfo.com" in sent[-1]["content"]
    assert "Today is " in sent[0]["content"]


NEWS_SEARCH = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Old preview of the series - Some Paper</title><source url="https://a.example">Some Paper</source>
<pubDate>Mon, 16 Nov 2026 08:00:00 GMT</pubDate><link>https://news.google.com/1</link></item>
<item><title>India beat England by 7 wickets - ESPNcricinfo</title><source url="https://espncricinfo.com">ESPNcricinfo</source>
<pubDate>Wed, 02 Dec 2026 18:00:00 GMT</pubDate><link>https://news.google.com/2</link></item>
</channel></rss>"""


def test_recent_questions_also_get_dated_news_newest_first():
    query = "who won the most recent cricket test match"
    tool = web(routes={news_feed_url(query): FakeResponse(NEWS_SEARCH, "application/rss+xml")},
               search=lambda q, n: [{"title": "World Test Championship", "url": "https://en.wikipedia.org/wiki/WTC",
                                     "snippet": "A biennial championship"}])
    call = tool.lookup_first(query)
    r = tool.run(tool.args_for(*call))
    assert r.ok
    news_at = r.message.index("Latest news, newest first:")
    assert r.message.index("2 Dec 2026: India beat England") < r.message.index("16 Nov 2026: Old preview")
    assert news_at < r.message.index("Web pages:") < r.message.index("World Test Championship")
    assert "Today is " in r.message


def test_a_failing_search_engine_is_tried_again_and_news_still_answers():
    attempts = []

    def flaky(q, n):
        attempts.append(q)
        raise ConnectionError("DNSError")

    query = "price of gold today"
    tool = web(routes={news_feed_url(query): FakeResponse(NEWS_SEARCH, "application/rss+xml")}, search=flaky)
    r = tool.run({"op": "search", "query": query, "recent": True})
    assert len(attempts) == 1                 # the news answers it: no second wait
    assert r.ok and "India beat England" in r.message and "Web pages:" not in r.message
    attempts.clear()
    r = web(search=flaky).run({"op": "search", "query": query})   # no news: tried once more, then honest
    assert len(attempts) == 2
    assert not r.ok and "couldn't reach the internet" in r.message


def test_old_no_region_code_means_the_default():
    from nandi.tools.web import _region
    assert _region("wt-wt") == "us-en" and _region("") == "us-en" and _region("IN-en") == "in-en"
    assert _region("nonsense") == "us-en"
