"""Discogs identifiers should not be mistaken for MusicBrainz matches."""

from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

separate_ids = run_path(
    str(Path(__file__).resolve().parents[4] / "beets_plugins" / "discogsids.py")
)["separate_ids"]


def test_discogs_fields_on_tracks_and_album():
    mbid = "6a09041b-cc7f-45d3-b302-39752c525af6"
    album = dict(mb_albumid="42", discogs_albumid=42, mb_albumartistids=["123"])
    track = dict(mb_trackid="42-A", mb_artistids=["123", mbid], mb_artistid=mbid)
    info = SimpleNamespace(data_source="Discogs", item_data=album)
    task = SimpleNamespace(match=SimpleNamespace(info=info), imported_items=lambda: [track])
    separate_ids(task)
    assert album == dict(mb_albumid="", discogs_albumid=42, mb_albumartistids=[])
    assert track == dict(mb_trackid="", mb_artistids=[mbid], mb_artistid=mbid)


def test_other_sources_are_untouched():
    info = SimpleNamespace(data_source="MusicBrainz", item_data={"mb_albumid": "test"})
    separate_ids(SimpleNamespace(match=SimpleNamespace(info=info)))
    assert info.item_data == {"mb_albumid": "test"}


def test_bandcamp_lowercase_source_does_not_write_urls_as_mbids():
    album = {"mb_albumid": "https://example.bandcamp.com/album/example"}
    info = SimpleNamespace(data_source="bandcamp", item_data=album)
    separate_ids(SimpleNamespace(match=SimpleNamespace(info=info), imported_items=lambda: []))
    assert album["mb_albumid"] == ""


def test_bandcamp_candidates_use_the_configured_penalty(monkeypatch):
    from beets import metadata_plugins

    plugin = SimpleNamespace(data_source="Bandcamp", data_source_mismatch_penalty=0.1)
    monkeypatch.setattr(metadata_plugins, "find_metadata_source_plugins", lambda: [plugin])
    align = run_path(
        str(Path(__file__).resolve().parents[4] / "beets_plugins" / "discogsids.py")
    )["align_bandcamp_source"]
    metadata_plugins.get_penalty.cache_clear()
    try:
        align()
        assert metadata_plugins.get_penalty("bandcamp") == 0.1
    finally:
        metadata_plugins.get_penalty.cache_clear()


def test_discogs_priority(monkeypatch):
    from beets import config
    from beets.autotag import match
    from beets.autotag.distance import Distance
    from beets.autotag.hooks import AlbumInfo, AlbumMatch, TrackInfo

    plugin = run_path(str(Path(__file__).resolve().parents[4] / "beets_plugins/discogsids.py"))
    monkeypatch.setattr(match, "_sort_candidates", match._sort_candidates)
    plugin["install_priority"]()
    installed = match._sort_candidates
    plugin["install_priority"]()
    assert installed is match._sort_candidates

    def album(source, score, year=2020, title="Song"):
        track = TrackInfo(title=title)
        info = AlbumInfo([track], artist="Artist", album="Album", year=year, data_source=source)
        distance = Distance()
        distance.add("album", score)
        return AlbumMatch(distance, info, {1: track})

    limit = config["match"]["strong_rec_thresh"].as_number()
    for source in ("MusicBrainz", "bandcamp"):
        best = album(source, 0)
        close = album("Discogs", 0.01)
        assert installed(iter([best, close])) == [close, best]
        assert float(close.distance) == 0.01
        assert installed([best]) == [best]
        assert installed([best, album("Discogs", 0)])[0].info.data_source == "Discogs"
        for other in (album("Discogs", 0.03), album("Discogs", 0.01, 2021),
                      album("Discogs", 0.01, title="Different")):
            assert installed([other, best])[0] is best
        close.extra_tracks.append(TrackInfo(title="Bonus"))
        assert installed([best, close])[0] is best
        borderline = album(source, limit - 0.005)
        assert installed([borderline, album("Discogs", limit + 0.005)])[0] is borderline
    assert installed([]) == []
