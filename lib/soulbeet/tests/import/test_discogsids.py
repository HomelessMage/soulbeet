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
