"""Keep Discogs and Bandcamp identifiers out of MusicBrainz fields in Beets 2.11."""

from uuid import UUID

from beets.plugins import BeetsPlugin


def is_mbid(value):
    try:
        UUID(str(value))
    except ValueError:
        return False
    return True


def separate_ids(task, **kwargs):
    if (task.match.info.data_source or "").casefold() not in ("discogs", "bandcamp"):
        return
    # Beets reapplies this cached mapping to the album after adding tracks.
    # Clean both representations, retaining the native discogs_* fields.
    for item in [task.match.info.item_data, *task.imported_items()]:
        for field in (
            "mb_albumid", "mb_releasegroupid", "mb_releasetrackid",
            "mb_trackid", "mb_artistid", "mb_albumartistid",
        ):
            if item.get(field) and not is_mbid(item[field]):
                item[field] = ""
        for field in ("mb_artistids", "mb_albumartistids"):
            if item.get(field):
                item[field] = [v for v in item[field] if is_mbid(v)]


class DiscogsIdsPlugin(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.register_listener("import_task_apply", separate_ids)
        self.register_listener("pluginload", align_bandcamp_source)
        self.register_listener("pluginload", install_priority)


def align_bandcamp_source(**kwargs):
    # Beets 2.11 get_penalty compares case-sensitively. Beetcamp 0.26
    # advertises "Bandcamp" but returns "bandcamp" on albums and tracks.
    # Preserve the ID spelling already saved in pending picker choices.
    from beets.metadata_plugins import find_metadata_source_plugins

    for plugin in find_metadata_source_plugins():
        if plugin.data_source == "Bandcamp":
            plugin.data_source = "bandcamp"


def _text(value):
    return " ".join((value or "").casefold().split())


def _same_album(left, right):
    if not left.mapping or left.mapping.keys() != right.mapping.keys():
        return False
    for field in ("artist", "album"):
        name = _text(getattr(left.info, field))
        if not name or name != _text(getattr(right.info, field)):
            return False
    for field in ("year", "barcode", "catalognum"):
        a, b = getattr(left.info, field), getattr(right.info, field)
        if a and b and a != b:
            return False
    return all(
        _text(track.title) and _text(track.title) == _text(right.mapping[item].title)
        for item, track in left.mapping.items()
    )


def prefer_discogs(ranked):
    """Move one equivalent strong Discogs album up without changing distances."""
    from beets.autotag import match

    if len(ranked) < 2 or not isinstance(ranked[0], match.AlbumMatch):
        return ranked
    best = ranked[0]
    if (best.info.data_source == "Discogs" or best.extra_items or best.extra_tracks
            or match._recommendation(ranked) != match.Recommendation.strong):
        return ranked
    for i, candidate in enumerate(ranked[1:], 1):
        if float(candidate.distance) > float(best.distance) + 0.02:
            break
        if (candidate.info.data_source == "Discogs"
                and not candidate.extra_items and not candidate.extra_tracks
                and _same_album(best, candidate)
                and match._recommendation([candidate]) == match.Recommendation.strong):
            return [candidate, *ranked[:i], *ranked[i + 1:]]
    return ranked


def install_priority(**kwargs):
    # Beets 2.11 sorts automatic proposals here before calculating the final
    # recommendation. Explicit album ID lookups bypass this step.
    from beets.autotag import match

    original = match._sort_candidates
    if getattr(original, "_discogs_priority", False):
        return

    def rank(candidates):
        return prefer_discogs(original(candidates))

    rank._discogs_priority = True
    match._sort_candidates = rank
