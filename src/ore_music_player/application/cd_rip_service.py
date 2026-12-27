from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ore_music_player.application.ports import (
    CdDriveReader,
    CdMetadataProvider,
    CdReadSession,
    CdTrackRecognizer,
    MetadataLookupError,
    Mp3Tags,
    Mp3Writer,
)
from ore_music_player.domain.cd_toc import CdToc, compute_disc_id

SUPPORTED_BITRATES_KBPS = (128, 192, 256, 320)
DEFAULT_BITRATE_KBPS = 192
DEFAULT_ALBUM = "Audio CD"
DEFAULT_ARTIST = "Unknown Artist"
SECTORS_PER_READ = 26

_INVALID_FILENAME_CHARS = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
_MAX_NAME_LENGTH = 120

ProgressCallback = Callable[[int, int, float], None]
MetadataProgressCallback = Callable[[int, int, float, str], None]


class CdRipCancelled(RuntimeError):
    def __init__(self, completed: tuple[Path, ...] = ()) -> None:
        super().__init__("CDの取り込みがキャンセルされました")
        self.completed = completed


def default_track_title(number: int) -> str:
    return f"Track {number:02d}"


@dataclass(frozen=True)
class CdDisc:
    drive: str
    toc: CdToc
    disc_id: str
    album: str
    artist: str
    track_titles: tuple[str, ...]
    cover: bytes | None = None
    metadata_error: str | None = None
    track_artists: tuple[str, ...] = ()
    track_albums: tuple[str, ...] = ()


@dataclass(frozen=True)
class RipTrack:
    number: int
    title: str
    artist: str = ""
    album: str = ""


@dataclass(frozen=True)
class RipRequest:
    tracks: tuple[RipTrack, ...]
    album: str
    artist: str
    output_dir: Path
    bitrate_kbps: int = DEFAULT_BITRATE_KBPS


class CdRipService:
    def __init__(
        self,
        drive_reader: CdDriveReader,
        metadata_provider: CdMetadataProvider,
        mp3_writer: Mp3Writer,
        track_recognizer: CdTrackRecognizer | None = None,
    ) -> None:
        self._reader = drive_reader
        self._metadata = metadata_provider
        self._writer = mp3_writer
        self._track_recognizer = track_recognizer

    def list_drives(self) -> tuple[str, ...]:
        return self._reader.list_drives()

    def has_readable_disc(self) -> bool:
        for drive in self.list_drives():
            try:
                self._reader.read_toc(drive)
            except Exception:
                continue
            return True
        return False

    def read_disc(
        self,
        drive: str,
        on_progress: MetadataProgressCallback | None = None,
    ) -> CdDisc:
        self._report_metadata_progress(on_progress, 0, 1, 0.0, "CD情報を読み取り中...")
        toc = self._reader.read_toc(drive)
        disc_id = compute_disc_id(toc)
        return self._read_metadata(
            CdDisc(
                drive=drive,
                toc=toc,
                disc_id=disc_id,
                album=DEFAULT_ALBUM,
                artist="",
                track_titles=tuple(
                    default_track_title(track.number) for track in toc.tracks
                ),
            ),
            on_progress,
        )

    def refresh_metadata(
        self,
        disc: CdDisc,
        on_progress: MetadataProgressCallback | None = None,
    ) -> CdDisc:
        return self._read_metadata(disc, on_progress, preserve_existing=True)

    def _read_metadata(
        self,
        disc: CdDisc,
        on_progress: MetadataProgressCallback | None,
        preserve_existing: bool = False,
    ) -> CdDisc:
        album = DEFAULT_ALBUM
        artist = ""
        titles = tuple(default_track_title(track.number) for track in disc.toc.tracks)
        cover: bytes | None = None
        metadata_error: str | None = None

        self._report_metadata_progress(
            on_progress, 0, 1, 0.1, "MusicBrainzを検索中..."
        )
        try:
            metadata = self._metadata.lookup(disc.disc_id, len(disc.toc.tracks))
        except MetadataLookupError as exc:
            metadata = None
            metadata_error = str(exc)

        if metadata is not None:
            album = metadata.album or DEFAULT_ALBUM
            artist = metadata.artist
            if len(metadata.track_titles) == len(disc.toc.tracks):
                titles = metadata.track_titles
            try:
                cover = self._metadata.fetch_cover(metadata.release_id)
            except MetadataLookupError as exc:
                metadata_error = str(exc)

        refreshed = CdDisc(
            drive=disc.drive,
            toc=disc.toc,
            disc_id=disc.disc_id,
            album=album,
            artist=artist,
            track_titles=titles,
            cover=cover,
            metadata_error=metadata_error,
            track_artists=tuple(artist for _ in disc.toc.tracks),
            track_albums=tuple(album for _ in disc.toc.tracks),
        )
        self._report_metadata_progress(
            on_progress, 0, 1, 0.25, "CD-Textを確認中..."
        )
        cd_text = self._reader.read_cd_text(disc.drive)
        if cd_text is not None:
            refreshed = CdDisc(
                drive=refreshed.drive,
                toc=refreshed.toc,
                disc_id=refreshed.disc_id,
                album=cd_text.album or refreshed.album,
                artist=cd_text.artist or refreshed.artist,
                track_titles=_prefer_tracks(cd_text.track_titles, refreshed.track_titles),
                cover=refreshed.cover,
                metadata_error=refreshed.metadata_error,
                track_artists=_prefer_tracks(
                    cd_text.track_artists,
                    tuple(refreshed.artist for _ in refreshed.toc.tracks),
                ),
                track_albums=tuple(
                    (cd_text.album or refreshed.album) for _ in refreshed.toc.tracks
                ),
            )
        if preserve_existing:
            refreshed = _merge_existing_metadata(disc, refreshed)
        return self._identify_unmatched_tracks(refreshed, on_progress)

    def _identify_unmatched_tracks(
        self,
        disc: CdDisc,
        on_progress: MetadataProgressCallback | None,
    ) -> CdDisc:
        if self._track_recognizer is None:
            self._report_metadata_progress(
                on_progress, len(disc.toc.tracks), len(disc.toc.tracks), 1.0, "完了"
            )
            return disc
        titles = list(disc.track_titles)
        artists = list(disc.track_artists or tuple("" for _ in disc.toc.tracks))
        albums = list(disc.track_albums or tuple("" for _ in disc.toc.tracks))
        errors: list[str] = []
        unmatched = [
            index
            for index, title in enumerate(titles)
            if title.startswith("Track ") and not artists[index].strip()
        ]
        if not unmatched:
            self._report_metadata_progress(
                on_progress, len(titles), len(titles), 1.0, "メタ情報の取得完了"
            )
        with self._reader.open_session(disc.drive) as session:
            for completed, index in enumerate(unmatched):
                self._report_metadata_progress(
                    on_progress,
                    completed,
                    len(unmatched),
                    0.3 + 0.7 * completed / len(unmatched),
                    f"曲 {index + 1}/{len(titles)} の音声を読み取り・指紋生成中...",
                )
                start_lba, sector_count = disc.toc.sector_range(index)

                def chunks() -> Iterator[bytes]:
                    for offset in range(0, sector_count, SECTORS_PER_READ):
                        self._report_metadata_progress(
                            on_progress,
                            completed,
                            len(unmatched),
                            0.3
                            + 0.7
                            * (completed + offset / max(1, sector_count))
                            / len(unmatched),
                            f"曲 {index + 1}/{len(titles)} の音声を読み取り中...",
                        )
                        yield session.read_sectors(
                            start_lba + offset,
                            min(SECTORS_PER_READ, sector_count - offset),
                        )
                    self._report_metadata_progress(
                        on_progress,
                        completed,
                        len(unmatched),
                        0.3 + 0.7 * (completed + 0.9) / len(unmatched),
                        f"曲 {index + 1}/{len(titles)} の指紋を生成・AcoustID照合中...",
                    )

                try:
                    match = self._track_recognizer.identify_track(
                        chunks(), sector_count / 75
                    )
                except MetadataLookupError as exc:
                    errors.append(str(exc))
                    continue
                if match is None:
                    continue
                titles[index] = match.title
                artists[index] = match.artist
                albums[index] = match.album
                self._report_metadata_progress(
                    on_progress,
                    completed + 1,
                    len(unmatched),
                    0.3 + 0.7 * (completed + 1) / len(unmatched),
                    f"曲 {index + 1}/{len(titles)} の解析完了",
                )
        self._report_metadata_progress(
            on_progress, len(unmatched), len(unmatched), 1.0, "メタ情報の取得完了"
        )
        error = "; ".join(dict.fromkeys(errors)) or disc.metadata_error
        return CdDisc(
            drive=disc.drive,
            toc=disc.toc,
            disc_id=disc.disc_id,
            album=disc.album,
            artist=disc.artist,
            track_titles=tuple(titles),
            cover=disc.cover,
            metadata_error=error,
            track_artists=tuple(artists),
            track_albums=tuple(albums),
        )

    @staticmethod
    def _report_metadata_progress(
        callback: MetadataProgressCallback | None,
        current: int,
        total: int,
        fraction: float,
        message: str,
    ) -> None:
        if callback is not None:
            callback(current, total, max(0.0, min(1.0, fraction)), message)

    def rip(
        self,
        disc: CdDisc,
        request: RipRequest,
        cancel_event: threading.Event | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[Path, ...]:
        if request.bitrate_kbps not in SUPPORTED_BITRATES_KBPS:
            raise ValueError(f"未対応のビットレートです: {request.bitrate_kbps}")
        if not request.tracks:
            raise ValueError("取り込むトラックが選択されていません")
        known_numbers = {track.number for track in disc.toc.tracks}
        for track in request.tracks:
            if track.number not in known_numbers:
                raise ValueError(f"CDに存在しないトラックです: {track.number}")

        cancel = cancel_event or threading.Event()
        completed: list[Path] = []
        total = len(request.tracks)

        with self._reader.open_session(disc.drive) as session:
            for index, track in enumerate(request.tracks):
                if cancel.is_set():
                    raise CdRipCancelled(tuple(completed))

                toc_index = next(
                    i
                    for i, item in enumerate(disc.toc.tracks)
                    if item.number == track.number
                )
                start_lba, sector_count = disc.toc.sector_range(toc_index)
                title = _sanitize_name(track.title, default_track_title(track.number))
                artist = track.artist or request.artist
                album = track.album or request.album
                album_dir = (
                    request.output_dir
                    / _sanitize_name(artist, DEFAULT_ARTIST)
                    / _sanitize_name(album, DEFAULT_ALBUM)
                )
                album_dir.mkdir(parents=True, exist_ok=True)
                path = _unique_path(album_dir, f"{track.number:02d} {title}.mp3")
                tags = Mp3Tags(
                    title=track.title,
                    album=album,
                    artist=artist,
                    track_number=track.number,
                    cover=disc.cover,
                )

                def report(fraction: float, current: int = index) -> None:
                    if on_progress is not None:
                        on_progress(current, total, fraction)

                chunks = self._read_chunks(
                    session, start_lba, sector_count, cancel, report
                )
                try:
                    self._writer.write(path, chunks, request.bitrate_kbps, tags)
                except CdRipCancelled:
                    path.unlink(missing_ok=True)
                    raise CdRipCancelled(tuple(completed)) from None
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
                completed.append(path)

        return tuple(completed)

    def _read_chunks(
        self,
        session: CdReadSession,
        start_lba: int,
        sector_count: int,
        cancel: threading.Event,
        report: Callable[[float], None],
    ) -> Iterator[bytes]:
        done = 0
        while done < sector_count:
            if cancel.is_set():
                raise CdRipCancelled()
            count = min(SECTORS_PER_READ, sector_count - done)
            yield session.read_sectors(start_lba + done, count)
            done += count
            report(done / sector_count)


def _sanitize_name(name: str, fallback: str) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", name).strip()
    cleaned = cleaned[:_MAX_NAME_LENGTH].rstrip(". ")
    return cleaned or fallback


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({counter}){suffix}"
        counter += 1
    return candidate


def _prefer_tracks(
    preferred: tuple[str, ...],
    fallback: tuple[str, ...],
) -> tuple[str, ...]:
    if len(preferred) != len(fallback):
        return fallback
    return tuple(
        candidate if candidate.strip() else existing
        for candidate, existing in zip(preferred, fallback)
    )


def _merge_existing_metadata(existing: CdDisc, refreshed: CdDisc) -> CdDisc:
    titles = list(refreshed.track_titles)
    artists = list(
        refreshed.track_artists
        or tuple("" for _ in refreshed.toc.tracks)
    )
    albums = list(
        refreshed.track_albums
        or tuple("" for _ in refreshed.toc.tracks)
    )
    for index, existing_title in enumerate(existing.track_titles):
        if existing_title.startswith("Track ") or index >= len(titles):
            continue
        titles[index] = existing_title
        if index < len(existing.track_artists) and existing.track_artists[index]:
            artists[index] = existing.track_artists[index]
        if index < len(existing.track_albums) and existing.track_albums[index]:
            albums[index] = existing.track_albums[index]
    return CdDisc(
        drive=refreshed.drive,
        toc=refreshed.toc,
        disc_id=refreshed.disc_id,
        album=refreshed.album if refreshed.album != DEFAULT_ALBUM else existing.album,
        artist=refreshed.artist or existing.artist,
        track_titles=tuple(titles),
        cover=refreshed.cover or existing.cover,
        metadata_error=refreshed.metadata_error,
        track_artists=tuple(artists),
        track_albums=tuple(albums),
    )
