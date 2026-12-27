from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from ore_music_player.application.ports import CdMetadata, MetadataLookupError
from ore_music_player.version import __version__

_MUSICBRAINZ_DISCID_URL = "https://musicbrainz.org/ws/2/discid/"
_COVER_ART_URL = "https://coverartarchive.org/release/{release_id}/front-500"
_USER_AGENT = f"OreMusicPlayer/{__version__} (https://github.com/yesmenjoker3104/ore-music-player)"
_TIMEOUT_SECONDS = 15
_MAX_COVER_BYTES = 5 * 1024 * 1024


def _fetch(url: str, accept: str) -> bytes | None:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": accept},
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return response.read(_MAX_COVER_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise MetadataLookupError(f"メタデータの取得に失敗しました (HTTP {exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MetadataLookupError("メタデータの取得にネットワークへ接続できませんでした") from exc


def _artist_name(artist_credit: list[dict[str, Any]]) -> str:
    return "".join(
        f"{credit.get('name', '')}{credit.get('joinphrase', '')}" for credit in artist_credit
    ).strip()


class MusicBrainzMetadataProvider:
    """Looks up disc titles on MusicBrainz and cover art on the Cover Art Archive."""

    def lookup(self, disc_id: str, track_count: int) -> CdMetadata | None:
        # Keep the literal "+" separators in `inc`; urlencode would escape them.
        url = f"{_MUSICBRAINZ_DISCID_URL}{disc_id}?inc=recordings+artist-credits&fmt=json"
        body = _fetch(url, accept="application/json")
        if body is None:
            return None
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise MetadataLookupError("MusicBrainz の応答を解析できませんでした") from exc

        for release in data.get("releases", []):
            for medium in release.get("media", []):
                tracks = medium.get("tracks") or []
                if len(tracks) != track_count:
                    continue
                titles = tuple(
                    _track_title(track, number=index + 1)
                    for index, track in enumerate(sorted(tracks, key=_position))
                )
                return CdMetadata(
                    release_id=str(release["id"]),
                    album=str(release.get("title", "")),
                    artist=_artist_name(release.get("artist-credit", [])),
                    track_titles=titles,
                )
        return None

    def fetch_cover(self, release_id: str) -> bytes | None:
        url = _COVER_ART_URL.format(release_id=release_id)
        data = _fetch(url, accept="image/*")
        if data is None:
            return None
        if len(data) > _MAX_COVER_BYTES:
            raise MetadataLookupError("ジャケット画像が大きすぎるため取得を中止しました")
        return data


def _position(track: dict[str, Any]) -> int:
    return int(track.get("position", 0))


def _track_title(track: dict[str, Any], number: int) -> str:
    title = str(track.get("title") or track.get("recording", {}).get("title") or "").strip()
    return title or f"Track {number:02d}"
