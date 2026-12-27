import sqlite3
from datetime import datetime, timezone

import pytest

import watch


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "DB", str(tmp_path / "test.db"))
    return watch.connect()


def test_import_mixed_ids(db, tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as old:
        old.executescript("""
        CREATE TABLE Artists(ArtistMetadataId,Monitored);
        CREATE TABLE ArtistMetadata(Id,ForeignArtistId,Name,Links);
        INSERT INTO Artists VALUES(1,1),(2,1),(3,0);
        INSERT INTO ArtistMetadata VALUES
        (1,'a555@discogs','Native','[]'),
        (2,'00000000-0000-0000-0000-000000000001','Other',
         '[{"url":"https://www.discogs.com/artist/123-name"}]'),
        (3,'a777@discogs','Ignored','[]');
        """)
    watch.migrate(db,path)
    watch.migrate(db,path)
    assert sorted(r[0] for r in db.execute("select discogs from artist")) == [123,555]


def test_baseline_and_dedup(db):
    year = datetime.now(timezone.utc).year
    first = ("master/1", "Album", year)
    second = ("release/2", "New", year)
    watch.record(db, "a", "Discogs", [first])
    watch.record(db, "a", "Discogs", [first, second, ("master/3","NEW",year),
                                        ("release/4","Old",2000)])
    watch.record(db, "a", "Discogs", [second])
    watch.record(db, "a", "MusicBrainz", [("release-group/x","Other", year)])
    assert [r[0] for r in db.execute("select title from entry where fresh")] == ["New"]


def test_preference_and_empty_fallback(db,monkeypatch):
    calls = []
    monkeypatch.setattr(watch, "get", lambda *args, **kwargs: {})
    def catalog(source, key):
        calls.append(source)
        return [] if key == 2 else [("release/1","Name",2026)]
    monkeypatch.setattr(watch, "catalog", catalog)
    watch.poll(db,dict(id="a",discogs=1))
    assert calls == ["Discogs"]
    watch.poll(db,dict(id="b",discogs=2))
    assert calls == ["Discogs","Discogs","MusicBrainz"]


def test_interrupted_scan_does_not_set_baseline(db,monkeypatch):
    def broken(*args):
        yield ("master/1","First",2026)
        raise TimeoutError
    monkeypatch.setattr(watch, "catalog", broken)
    with pytest.raises(TimeoutError):
        watch.poll(db,dict(id="a",discogs=1))
    assert not db.execute("select * from baseline").fetchall()


def test_musicbrainz_combined_lookup(db, monkeypatch):
    row = dict(id="a", discogs=None, link_check=0)
    data = {"relations": [], "release-groups": [
        {"id":"00000000-0000-0000-0000-000000000001","title":"A","first-release-date":"2025"}]}
    monkeypatch.setattr(watch, "get", lambda *args, **kwargs: data)
    watch.poll(db, row)
    assert db.execute("select title from entry").fetchone()[0] == "A"
    data["release-groups"] *= 25
    monkeypatch.setattr(watch, "catalog", lambda *args: [("group/b", "B", 2026)])
    watch.poll(db, row)
    assert db.execute("select count(*) from entry").fetchone()[0] == 2
