# Release monitoring for an existing Soulbeet server

The optional worker polls artist catalogs every 12 hours. The first successful
scan per artist and source establishes a baseline. Later scans list newly seen
titles from this year or last year under **Релизы → Новые**. This is a catalog
change feed. A late submission or reissue can appear. It does not check ownership,
send messages or start downloads. A dot in the desktop sidebar indicates new
finds since that browser last opened the feed. The feed opens in a separate tab.

The worker uses Discogs artist IDs from Lidarr links or native
`a123@discogs` identifiers. If none is unambiguous it checks MusicBrainz URL
relations weekly and uses release groups while unmapped. Discogs entries must
credit the artist as Main. The scan reads at least the first 100 results and
continues until the descending years reach older material. A linked but empty
Discogs catalog also triggers a MusicBrainz query if an MBID exists. Provider
errors are retried, with failed artists rescheduled in 15 minutes. A partial
response never replaces a baseline. The same title and year for an artist
produce at most one alert. Open the **Исполнители** tab for source, last check
in UTC, error and catalog count. The two release views each show up to 300 results.

## Installation

The provided Compose snippet assumes an existing service named `soulbeet`
on port 9765, a local Soulbeet image with Python, requests and PyYAML, and
UID:GID 1000:138. Adjust the image, ownership and port for your host.
Copy this folder to `./soulbeet/monitor` beside your stack. Create a private
writable `./soulbeet/watch-data` directory for UID 1000. Keep the existing
Discogs overlay with `discogs.user_token` in `./soulbeet/discogs.yaml`.

1. Set `WATCH_USERS` in `./soulbeet/watch.env` to a comma-separated list of
   authorized Soulbeet user UUIDs. The feed is shared among these users.
   It verifies the session through `/api/auth/me`. Only the worker reads the token.
2. Merge the services in [compose.yaml](compose.yaml) into the same project.
   Publish only the gateway port, replacing the host port on Soulbeet.
   Keep the gateway behind your HTTPS proxy. No proxy routes are required
   outside the existing domain.
3. To add the optional desktop link, copy the running image's
   `/app/server/public/index.html`, insert
   `<script defer src="/releases/menu.js"></script>` before the closing head
   tag and mount that copy read-only at the same path in Soulbeet. Repeat when
   upgrading the server image so asset names stay current.
4. Use a consistent Lidarr SQLite snapshot, for example via SQLite's .backup.
   Run the following in the Compose directory. The import is additive and
   matches by artist ID. Repeating it leaves existing subscriptions intact.

```sh
docker compose run --rm --no-deps -v "$PWD/lidarr.snapshot:/old.db:ro" soulbeet-watch lidarr /old.db
docker compose up -d soulbeet soulbeet-watch soulbeet-feed soulbeet-gateway
```

For snapshots retaining WAL mode use a writable directory containing a
disposable copy with read access for UID 1000 so SQLite can create side files.
The worker never needs Lidarr after migration. To set a verified Discogs ID
for an ambiguous artist, use a parameterized SQLite update on watch.db
setting artist.discogs and due=0 for the exact artist.id. Do not copy the
private database, overlay or allowlist into version control.

Run `python -m pytest -q monitor/test_watch.py` from the repository root.
