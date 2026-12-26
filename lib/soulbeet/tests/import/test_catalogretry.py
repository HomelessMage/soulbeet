"""Offline regression tests for fallback queries and MusicBrainz transport."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from runpy import run_path
from threading import Thread
from types import SimpleNamespace

import pytest
import requests
from requests.adapters import HTTPAdapter
from urllib3.response import HTTPResponse

plugin = run_path(str(Path(__file__).resolve().parents[4] / "beets_plugins/catalogretry.py"))
clean = plugin["clean"]
fallback = plugin["fallback_search"]
Retry = plugin["MusicBrainzRetry"]


@pytest.mark.parametrize("text,expected", [
    ("  Хрупко (2025) FLAC", "Хрупко"),
    ("2021 - Небо [MP3 320] (2019 Remastered)", "Небо"),
    ("Love [Disc 1]", "Love"),
    ("S L O W", "SLOW"),
    ("Звёзды — Ночь", "Звезды - Ночь"),
    ("1984", "1984"),
    ("(1999)", "(1999)"),
    ("AC/DC", "AC/DC"),
    ("!!!", "!!!"),
])
def test_query_variants(text, expected):
    assert clean(text, title=True) == expected


def test_second_search_preserves_files_and_first_results():
    calls = []
    first = SimpleNamespace(artist="Other", album="Slow", id="a")
    second = SimpleNamespace(artist="Group", album="Slow", id="b")
    def lookup(items, artist, album, va):
        calls.append((artist, album))
        return [first] if len(calls) == 1 else [first, second]
    files = [SimpleNamespace(album="Slow (2020)")]
    log = SimpleNamespace(debug=lambda *a: None, warning=lambda *a: None)
    wrapped = fallback(SimpleNamespace(data_source="Bandcamp"), lookup, True, log)
    assert wrapped(files, "Group!", files[0].album, False) == [first, second]
    assert calls == [("Group!", "Slow (2020)"), ("Group", "Slow")]
    assert files[0].album == "Slow (2020)"


def test_exact_result_does_not_repeat():
    hits = []
    def lookup(*args):
        hits.append(1)
        return [SimpleNamespace(artist="A!", album="S L O W", id="id")]
    fallback(SimpleNamespace(data_source="Discogs"), lookup, True, None)([], "A!", "S L O W", False)
    assert len(hits) == 1


@pytest.mark.parametrize("statuses,limit,expected", [
    ([503, 503, 200], 2, 200), ([503, 503, 503, 200], 2, 503),
    ([404, 200], 2, 404), ([503, 200], 0, 503),
])
def test_real_http_attempts(monkeypatch, statuses, limit, expected):
    calls, delays = [], []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = statuses[len(calls)]
            calls.append(code)
            self.send_response(code)
            if code == 503 and len(calls) == 1:
                self.send_header("Retry-After", "4")
            self.end_headers()

    monkeypatch.setattr(plugin["time"], "sleep", delays.append)
    with HTTPServer(("127.0.0.1", 0), Handler) as server, requests.Session() as session:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/ws/2/"
            session.mount(url, HTTPAdapter(max_retries=Retry(total=8, retries_503=limit)))
            assert session.get(url + "release", timeout=3).status_code == expected
        finally:
            server.shutdown()
            worker.join()
    assert len(calls) == (3 if limit and statuses[0] == 503 else 1)
    if len(calls) > 1:
        assert delays[0] == 4 and 2 <= delays[1] <= 2.5


def test_long_retry_after_does_not_retry_early():
    response = HTTPResponse(status=503, headers={"Retry-After": "120"})
    with pytest.raises(TimeoutError):
        Retry().sleep(response)


def test_discogs_fallback_scopes_by_artist_and_keeps_first_hit():
    calls = []
    first = SimpleNamespace(artist="Unrelated", album="Demo", id="1")
    second = SimpleNamespace(artist="Group", album="Demo", id="2")

    def query(kind, name, filters):
        calls.append((kind, name, filters))
        return [{"id": "1"}, {"id": "2"}]

    provider = SimpleNamespace(data_source="Discogs", _search_api=query,
                               albums_for_ids=lambda ids: [first, second])
    log = SimpleNamespace(debug=lambda *a: None, warning=lambda *a: None)
    lookup = fallback(provider, lambda *args: [first], True, log)
    assert lookup([], "Group", "Demo", False) == [first, second]
    assert calls == [("album", "Demo", {"type": "release", "artist": "Group"})]


def test_fallback_failure_does_not_discard_a_candidate():
    first = SimpleNamespace(artist="Group", album="Other", id="1")

    def lookup(items, artist, name, va):
        if name == "Demo":
            raise TimeoutError
        return [first]

    log = SimpleNamespace(warning=lambda *a: None)
    wrapped = fallback(SimpleNamespace(data_source="bandcamp"), lookup, True, log)
    assert wrapped([], "Group", "Demo [FLAC]", False) == [first]
