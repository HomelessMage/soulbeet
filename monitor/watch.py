"""Poll artist catalogs. No access to music files or download clients."""
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

DB = os.getenv("WATCH_DB", "/state/watch.db")
HEADERS = {"User-Agent": "SoulbeetWatch/1.0 (+https://github.com/HomelessMage/soulbeet)"}
MB = "https://musicbrainz.org/ws/2/"
DC = "https://api.discogs.com/"
INTERVAL = 12 * 3600


def connect():
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS artist(
      id TEXT PRIMARY KEY, name TEXT NOT NULL, discogs INTEGER,
      checked INTEGER, due INTEGER DEFAULT 0, error TEXT, source TEXT,
      link_check INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS entry(
      artist TEXT, source TEXT, ref TEXT, title TEXT, year INTEGER, seen INTEGER,
      fresh INTEGER, PRIMARY KEY(artist,source,ref));
    CREATE TABLE IF NOT EXISTS baseline(
      artist TEXT, source TEXT, PRIMARY KEY(artist,source));
    """)
    return db


def artist_id(url):
    m = re.fullmatch(r"https?://(?:www\.)?discogs\.com/artist/(\d+)(?:[-/?#].*)?", url)
    return int(m[1]) if m else None


def migrate(db, path):
    old = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    rows = old.execute("""SELECT m.ForeignArtistId,m.Name,m.Links
        FROM Artists a JOIN ArtistMetadata m ON m.Id=a.ArtistMetadataId
        WHERE a.Monitored=1""").fetchall()
    with db:
        for mid, name, links in rows:
            ids = {artist_id(link.get("url") or "") for link in json.loads(links or "[]")}
            ids.discard(None)
            did = ids.pop() if len(ids) == 1 else None
            native = re.fullmatch(r"a([0-9]+)@discogs", mid)
            if native:
                did = int(native[1])
            else:
                mid = str(uuid.UUID(mid))
            db.execute("""INSERT INTO artist(id,name,discogs) VALUES(?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                discogs=coalesce(artist.discogs,excluded.discogs)""",
                       (mid, name, did))
    print("Imported", len(rows), "rows. Total / with Discogs ID:",
          tuple(db.execute("SELECT count(*),count(discogs) FROM artist").fetchone()))


last = {}
session = requests.Session()


def get(base, path, **params):
    headers = dict(HEADERS)
    if base == DC:
        cfg = yaml.safe_load(Path("/config/discogs.yaml").read_text())
        headers["Authorization"] = "Discogs token=" + cfg["discogs"]["user_token"]
    else:
        params["fmt"] = "json"
    for attempt in range(3):
        wait = last.get(base, 0) - time.monotonic()
        if wait > 30:
            raise requests.Timeout("Provider cooldown")
        time.sleep(max(0, wait))
        last[base] = time.monotonic() + (1.3 if base == DC else 1.6)
        r = session.get(base + path, params=params, headers=headers,
                         timeout=(6, 25), allow_redirects=False)
        if r.status_code not in (429, 502, 503, 504):
            break
        delay = max(2 ** (attempt + 1), int(r.headers.get("Retry-After", "0")))
        last[base] = time.monotonic() + delay
        if delay > 30:
            break
    r.raise_for_status()
    return r.json()


def resolve(links):
    ids = {artist_id(link["url"]["resource"]) for link in links if "url" in link}
    ids.discard(None)
    return ids.pop() if len(ids) == 1 else None


def groups(rows):
    for row in rows:
        yield "release-group/" + str(uuid.UUID(row["id"])), row["title"], int(
            (row.get("first-release-date") or "0")[:4])


def catalog(source, key):
    year = datetime.now(timezone.utc).year
    page = 1
    while True:
        if source == "Discogs":
            data = get(DC, f"artists/{key}/releases", sort="year", sort_order="desc",
                       per_page=100, page=page)
            for row in data["releases"]:
                if row.get("role") != "Main" or row["type"] not in ("master", "release"):
                    continue
                yield f'{row["type"]}/{int(row["id"])}', row["title"], int(row.get("year") or 0)
            if page >= data["pagination"]["pages"]:
                return
            # The endpoint sorts by descending year. Keep two years plus the first page.
            if data["releases"] and 0 < int(data["releases"][-1].get("year") or 0) < year - 1:
                return
        else:
            data = get(MB, "release-group", artist=key, limit=100, offset=(page - 1)*100)
            yield from groups(data["release-groups"])
            if page * 100 >= data["release-group-count"]:
                return
        page += 1


def record(db, mid, source, rows):
    now = int(time.time())
    with db:
        ready = db.execute("SELECT 1 FROM baseline WHERE artist=? AND source=?",
                           (mid, source)).fetchone()
        known = {(r[0].strip().casefold(), r[1]) for r in db.execute(
            "SELECT title,year FROM entry WHERE artist=?", (mid,))}
        for ref, title, year in rows:
            identity = (title.strip().casefold(), year)
            fresh = int(bool(ready) and identity not in known
                        and year >= datetime.now(timezone.utc).year - 1)
            db.execute("INSERT OR IGNORE INTO entry VALUES(?,?,?,?,?,?,?)",
                       (mid, source, ref, title, year, now, fresh))
            known.add(identity)
        db.execute("INSERT OR IGNORE INTO baseline VALUES(?,?)", (mid, source))
        db.execute("UPDATE artist SET checked=?,due=?,source=?,error=NULL WHERE id=?",
                   (now, now + INTERVAL, source, mid))


def poll(db, row):
    mid, did = row["id"], row["discogs"]
    now = int(time.time())
    if did:
        releases = list(catalog("Discogs", did))
        record(db, mid, "Discogs", releases)
        if releases or mid.endswith("@discogs"):
            return
    try:
        # Lookup includes at most 25 groups. Browse when it may be truncated.
        data = get(MB, "artist/" + mid, inc="url-rels release-groups")
    except requests.RequestException:
        data = {}
    if not did and now >= row["link_check"] and "relations" in data:
        did = resolve(data["relations"])
        with db:
            db.execute("UPDATE artist SET discogs=?,link_check=? WHERE id=?",
                       (did, now + 604800, mid))
        if did:
            releases = list(catalog("Discogs", did))
            record(db, mid, "Discogs", releases)
            if releases:
                return
    rows = data.get("release-groups")
    result = groups(rows) if rows is not None and len(rows) < 25 else catalog("MusicBrainz", mid)
    record(db, mid, "MusicBrainz", list(result))


def worker():
    db = connect()
    while True:
        row = db.execute("""SELECT * FROM artist WHERE due<=?
           ORDER BY due,discogs IS NULL,name LIMIT 1""", (int(time.time()),)).fetchone()
        if not row:
            time.sleep(20)
            continue
        try:
            poll(db, row)
        except Exception as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            error = str(code or type(exc).__name__)
            print("Retry in 15 minutes:", row["id"], error, flush=True)
            with db:
                db.execute("UPDATE artist SET due=?,error=? WHERE id=?",
                           (int(time.time()) + 900, error, row["id"]))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "lidarr":
        migrate(connect(), sys.argv[2])
    else:
        worker()
