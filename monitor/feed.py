"""Read-only Soulbeet release feed. Delegate session validation to Soulbeet."""
import json
import os
import sqlite3
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import requests


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d.%m.%Y %H:%M UTC") if ts else "—"


def link(url, label):
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(label)} ↗</a>'


def render(db, tab):
    artists = db.execute("SELECT * FROM artist ORDER BY name COLLATE NOCASE").fetchall()
    checked = sum(bool(a["checked"]) for a in artists)
    failed = sum(bool(a["error"]) for a in artists)
    dc = sum(a["source"] == "Discogs" for a in artists)
    counts = dict(db.execute("SELECT artist,count(*) FROM entry GROUP BY artist"))
    links = "".join(f'<a href="?tab={key}" class="{"selected" if key == tab else ""}">{text}</a>'
                    for key, text in [('new','Новые'),('recent','Последние в каталогах'),('artists','Исполнители')])
    cards = []
    if tab == 'artists':
        for a in artists:
            url = ('https://www.discogs.com/artist/' + str(a['discogs']) if a['discogs'] and a['source'] != 'MusicBrainz'
                   else 'https://musicbrainz.org/artist/' + a['id'])
            status = ('Повтор через 15 мин · ' + a['error'] if a['error']
                      else stamp(a['checked']) if a['checked'] else 'В очереди')
            source = a['source'] or ('Discogs' if a['discogs'] else 'MusicBrainz')
            cards.append(f"<article><div>{link(url,a['name'])}<small>{escape(status)}</small></div>"
                         f"<span>{source} · {counts.get(a['id'],0)}</span></article>")
    else:
        clause = "WHERE fresh=1 ORDER BY seen DESC" if tab == 'new' else (
            "WHERE year>0 AND entry.source=artist.source ORDER BY year DESC, name")
        for r in db.execute("SELECT entry.*,artist.name FROM entry JOIN artist "
                            "ON artist.id=entry.artist " + clause + " LIMIT 300"):
            url = ('https://www.discogs.com/' if r['source']=='Discogs' else
                   'https://musicbrainz.org/') + r['ref']
            cards.append(f"<article><div><small>{escape(r['name'])}</small>{link(url,r['title'])}"
                         f"<small>Обнаружен {stamp(r['seen'])}</small></div>"
                         f"<span>{r['year']} · {r['source']}</span></article>")
    return Path('/watch/page.html').read_text().replace('<!--tabs-->',links).replace(
        '<!--summary-->',f"Проверено {checked} из {len(artists)} · Discogs {dc} · "
        f"MusicBrainz {checked-dc} · Ошибок {failed}").replace(
        '<!--rows-->', ''.join(cards) or '<p>Пока нет релизов. Первый обход формирует исходный список.</p>')


class Feed(BaseHTTPRequestHandler):
    def reply(self, body, mime="text/html", status=200):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path)
        if path.path == '/releases/menu.js':
            return self.reply(Path('/watch/menu.js').read_text(), 'application/javascript')
        if path.path not in ('/releases/', '/releases/status'):
            return self.reply('',status=404)
        try:
            resp = requests.get('http://soulbeet:9765/api/auth/me', headers={
                'Cookie': self.headers.get('Cookie',''), 'Accept':'application/json'},
                timeout=6, allow_redirects=False)
            account = (resp.json() if resp.status_code == 200 else None) or {}
        except (requests.RequestException, ValueError):
            return self.reply('Soulbeet unavailable',status=503)
        if account.get('password_change_required') or account.get('user_id') not in os.environ['WATCH_USERS'].split(','):
            return self.reply('<a href="/">Войти в Soulbeet</a>',status=403)
        db = sqlite3.connect('file:/state/watch.db?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        try:
            if path.path.endswith('/status'):
                latest = db.execute('SELECT max(seen) FROM entry WHERE fresh=1').fetchone()[0]
                return self.reply(json.dumps({'latest':latest or 0}), 'application/json')
            tab = parse_qs(path.query).get('tab',['new'])[0]
            self.reply(render(db,tab if tab in ('artists','recent') else 'new'))
        finally:
            db.close()


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', 8080), Feed).serve_forever()
