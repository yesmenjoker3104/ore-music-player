from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ore_music_player.application.ports import CdTrackMetadata, MetadataLookupError
from ore_music_player.infrastructure.windows_credentials import load_credential
from ore_music_player.version import __version__

ACOUSTID_APP_TARGET = "OreMusicPlayer/AcoustID/AppKey"
ACOUSTID_USER_TARGET = "OreMusicPlayer/AcoustID/UserKey"
_LOOKUP_URL = "https://api.acoustid.org/v2/lookup"
_MUSICBRAINZ_RECORDING_URL = "https://musicbrainz.org/ws/2/recording/"
_USER_AGENT = f"OreMusicPlayer/{__version__} (AcoustID lookup)"
_MIN_SCORE = 0.8
_MIN_REQUEST_INTERVAL_SECONDS = 0.35
_MIN_MUSICBRAINZ_INTERVAL_SECONDS = 1.1
_MAX_RETRIES = 3


class AcoustIdTrackRecognizer:
    def __init__(self, fpcalc_path: Path) -> None:
        self._fpcalc_path = fpcalc_path
        self._last_request = 0.0
        self._request_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return (
            self._fpcalc_path.is_file()
            and bool(load_credential(ACOUSTID_APP_TARGET))
            and bool(load_credential(ACOUSTID_USER_TARGET))
        )

    def identify_track(
        self,
        pcm_chunks: Iterable[bytes],
        duration_seconds: float,
    ) -> CdTrackMetadata | None:
        app_key = load_credential(ACOUSTID_APP_TARGET)
        user_key = load_credential(ACOUSTID_USER_TARGET)
        if not self._fpcalc_path.is_file() or not app_key or not user_key:
            return None
        fingerprint = self._fingerprint(pcm_chunks, duration_seconds)
        payload = self._lookup(fingerprint, duration_seconds, app_key, user_key)
        best: tuple[float, CdTrackMetadata] | None = None
        recording_candidates: dict[str, float] = {}
        for result in payload.get("results", []):
            score = float(result.get("score", 0))
            if score < _MIN_SCORE:
                continue
            for recording in result.get("recordings", []):
                if recording.get("title"):
                    metadata = _recording_metadata(recording, score)
                else:
                    recording_id = str(recording.get("id", ""))
                    if recording_id:
                        recording_candidates[recording_id] = (
                            recording_candidates.get(recording_id, 0.0) + score
                        )
                    continue
                if metadata is not None and (best is None or score > best[0]):
                    best = (score, metadata)
        if recording_candidates and (best is None or best[0] < 0.99):
            recording_id, _ = max(recording_candidates.items(), key=lambda item: item[1])
            max_score = max(
                float(result.get("score", 0))
                for result in payload.get("results", [])
                if any(
                    str(recording.get("id", "")) == recording_id
                    for recording in result.get("recordings", [])
                )
            )
            metadata = self._fetch_musicbrainz_recording(recording_id, max_score)
            if metadata is not None and (best is None or max_score > best[0]):
                best = (max_score, metadata)
        return best[1] if best is not None else None

    def _fingerprint(
        self,
        pcm_chunks: Iterable[bytes],
        duration_seconds: float,
    ) -> str:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temporary:
            wav_path = Path(temporary.name)
        try:
            with wave.open(str(wav_path), "wb") as wav_file:
                wav_file.setnchannels(2)
                wav_file.setsampwidth(2)
                wav_file.setframerate(44100)
                for chunk in pcm_chunks:
                    wav_file.writeframesraw(chunk)
            try:
                completed = subprocess.run(
                    [str(self._fpcalc_path), "-json", str(wav_path)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=max(60, duration_seconds + 30),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise MetadataLookupError("音響指紋の生成に失敗しました") from exc
            try:
                output = json.loads(completed.stdout)
            except json.JSONDecodeError as exc:
                raise MetadataLookupError(
                    "音響指紋ツールの応答を解析できませんでした"
                ) from exc
            fingerprint = str(output.get("fingerprint", ""))
            if not fingerprint:
                raise MetadataLookupError("音響指紋を生成できませんでした")
            return fingerprint
        finally:
            wav_path.unlink(missing_ok=True)

    def _lookup(
        self,
        fingerprint: str,
        duration_seconds: float,
        app_key: str,
        user_key: str,
    ) -> dict[str, Any]:
        body = urllib.parse.urlencode(
            {
                "duration": round(duration_seconds),
                "fingerprint": fingerprint,
                "meta": "recordingids",
            }
        ).encode()
        request = urllib.request.Request(
            _LOOKUP_URL,
            data=body,
            headers={
                "User-Agent": _USER_AGENT,
                "Acoustid-App-Key": app_key,
                "Acoustid-User-Key": user_key,
            },
        )
        with self._request_lock:
            delay = _MIN_REQUEST_INTERVAL_SECONDS - (
                time.monotonic() - self._last_request
            )
            if delay > 0:
                time.sleep(delay)
            try:
                payload = self._request_json(request)
            except (OSError, TimeoutError) as exc:
                raise MetadataLookupError("AcoustIDに接続できませんでした") from exc
            except json.JSONDecodeError as exc:
                raise MetadataLookupError("AcoustIDの応答を解析できませんでした") from exc
            finally:
                self._last_request = time.monotonic()
        if payload.get("status") != "ok":
            raise MetadataLookupError("AcoustIDで曲を検索できませんでした")
        return payload

    def _fetch_musicbrainz_recording(
        self,
        recording_id: str,
        score: float,
    ) -> CdTrackMetadata | None:
        if not recording_id:
            return None
        url = (
            f"{_MUSICBRAINZ_RECORDING_URL}{recording_id}"
            "?inc=artist-credits+releases&fmt=json"
        )
        request = urllib.request.Request(
            url,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        )
        try:
            with self._request_lock:
                delay = _MIN_MUSICBRAINZ_INTERVAL_SECONDS - (
                    time.monotonic() - self._last_request
                )
                if delay > 0:
                    time.sleep(delay)
                try:
                    recording = self._request_json(request)
                finally:
                    self._last_request = time.monotonic()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise MetadataLookupError(
                f"MusicBrainzの曲情報取得に失敗しました (HTTP {exc.code})"
            ) from exc
        except (OSError, TimeoutError) as exc:
            raise MetadataLookupError("MusicBrainzに接続できませんでした") from exc
        return _recording_metadata(recording, score)

    @staticmethod
    def _request_json(request: urllib.request.Request) -> dict[str, Any]:
        last_http_error: urllib.error.HTTPError | None = None
        for attempt in range(_MAX_RETRIES):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504):
                    raise
                last_http_error = exc
                time.sleep(1.5 * (2**attempt))
            except json.JSONDecodeError as exc:
                raise MetadataLookupError("外部サービスの応答を解析できませんでした") from exc
        assert last_http_error is not None
        raise last_http_error


def _recording_metadata(
    recording: dict[str, Any],
    score: float,
) -> CdTrackMetadata | None:
    title = str(recording.get("title", "")).strip()
    artist = "".join(
        f"{str(credit.get('name', '')).strip()}{credit.get('joinphrase', '')}"
        for credit in recording.get("artist-credit", [])
    ).strip() or " / ".join(
        str(item.get("name", "")).strip()
        for item in recording.get("artists", [])
        if str(item.get("name", "")).strip()
    )
    release_titles = Counter(
        str(release.get("title", "")).strip()
        for release in recording.get("releases", [])
        if str(release.get("title", "")).strip()
    )
    album = release_titles.most_common(1)[0][0] if release_titles else ""
    if not title:
        return None
    return CdTrackMetadata(title=title, artist=artist, album=album, score=score)
