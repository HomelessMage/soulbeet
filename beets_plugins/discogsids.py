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
