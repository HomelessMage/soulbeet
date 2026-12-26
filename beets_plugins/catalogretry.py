"""One conservative fallback query and bounded MusicBrainz 503 backoff."""

import random
import re
import time
import unicodedata
from functools import wraps

from beets.plugins import BeetsPlugin, find_plugins
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InvalidHeader
from urllib3.util.retry import Retry

_YEAR = r"(?:19|20)\d{2}"
_NOISE = (
    rf"(?:{_YEAR}|(?:{_YEAR}\s+)?(?:re-?master(?:ed)?|ремастер(?:инг)?)(?:\s+{_YEAR})?"
    r"|(?:flac|mp3|wav|alac|aac|web|digital media|vinyl|lossless)(?:\s+\d+\s*(?:kbps|kbit/s)?)?"
    r"|(?:cd|disc|disk|диск)\s*\d+|\d{2,3}\s*kbps)"
)
_SUFFIX = re.compile(
    rf"(?:\s*[(\[]\s*{_NOISE}\s*[)\]]|\s+[-–—]\s+{_NOISE}|\s+(?:flac|mp3|remastered))\s*$",
    re.I,
)


def clean(value, title=False):
    """Build a search variant without changing items or candidate metadata."""
    text = " ".join(unicodedata.normalize("NFKC", value or "").split())
    if title:
        text = re.sub(rf"^{_YEAR}\s+[-–—]\s+", "", text)
        while trimmed := _SUFFIX.search(text):
            text = text[:trimmed.start()].rstrip()
    # Try compact spellings for deliberately spaced titles such as S L O W.
    if re.fullmatch(r"(?:[^\W\d_] ){2,}[^\W\d_]", text):
        text = text.replace(" ", "")
    text = text.translate(str.maketrans("ёЁ’–—", "еЕ'--"))
    text = " ".join(re.sub(r"[!…()\[\]_]+", " ", text).split())
    return text if any(c.isalnum() for c in text) else value


def key(value):
    return "".join(c for c in (value or "").casefold() if c.isalnum())


def fallback_search(provider, method, album, log):
    @wraps(method)
    def search(items, artist, name, *args, **kwargs):
        original = list(method(items, artist, name, *args, **kwargs))
        a, t = clean(artist), clean(name, title=True)
        if not a or not t:
            return original
        if any(key(m.artist) == key(a) and key(m.album if album else m.title) == key(t)
               for m in original):
            return original
        # Beets normally searches Discogs by title alone, even for common names.
        scoped = album and provider.data_source == "Discogs" and not (
            args[0] if args else kwargs.get("va_likely", False)
        )
        if not scoped and (artist, name) == (a, t):
            return original
        try:
            if scoped:
                hits = provider._search_api("album", t, {"type": "release", "artist": a})
                more = provider.albums_for_ids(h["id"] for h in hits)
            else:
                more = method(items, a, t, *args, **kwargs)
            seen = {m.id for m in original}
            for candidate in more:
                if candidate and candidate.id and candidate.id not in seen:
                    seen.add(candidate.id)
                    original.append(candidate)
            log.debug("Soulbeet fallback search completed for {}", provider.data_source)
        except Exception:
            if not original:
                raise
            log.warning("Fallback search failed for {}, keeping first results", provider.data_source)
        return original
    return search


class MusicBrainzRetry(Retry):
    def __init__(self, *args, retries_503=8, **kwargs):
        self.retries_503 = retries_503
        super().__init__(*args, **kwargs)

    def new(self, **kwargs):
        return super().new(retries_503=self.retries_503, **kwargs)

    def is_retry(self, method, status_code, has_retry_after=False):
        if status_code == 503:
            return method == "GET" and sum(h.status == 503 for h in self.history) < self.retries_503
        return len(self.history) < 6 and super().is_retry(method, status_code, has_retry_after)

    def sleep(self, response=None):
        if response is None or response.status != 503:
            return super().sleep(response)
        attempt = sum(h.status == 503 for h in self.history)
        delay = min(16, 2 ** max(0, attempt - 1)) + random.uniform(0, 0.5)
        try:
            after = self.get_retry_after(response)
        except (ValueError, InvalidHeader):
            after = None
        if after and after > 60:
            # Do not retry sooner than requested or occupy an importer indefinitely.
            raise TimeoutError("MusicBrainz 503 requested more than 60 seconds of backoff")
        time.sleep(max(delay, after or 0))


class CatalogRetryPlugin(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.config.add({"normalize": True, "retries_503": 8})
        self.register_listener("pluginload", self.install)

    def install(self):
        for provider in find_plugins():
            source = getattr(provider, "data_source", "").lower()
            if source not in ("musicbrainz", "discogs", "bandcamp"):
                continue
            if source == "musicbrainz":
                api = provider.mb_api
                limit = min(10, max(0, self.config["retries_503"].get(int)))
                api.session.mount(api.api_root + "/", HTTPAdapter(max_retries=MusicBrainzRetry(
                    total=max(6, limit), connect=6, read=6, retries_503=limit,
                    backoff_factor=0.5, status_forcelist=(500, 502, 503, 504),
                )))
            if self.config["normalize"].get(bool):
                for attr in ("candidates", "item_candidates"):
                    # Discogs already calls its album method for singleton lookup.
                    if source == "discogs" and attr == "item_candidates":
                        continue
                    method = getattr(provider, attr)
                    setattr(provider, attr, fallback_search(provider, method, attr == "candidates", self._log))
