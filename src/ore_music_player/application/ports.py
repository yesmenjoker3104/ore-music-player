from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ore_music_player.domain.cd_toc import CdToc
from ore_music_player.domain.models import Playlist, Track


class PlaybackBackendError(RuntimeError):
    pass


class PlaybackBackend(Protocol):
    def load(self, track: Track) -> None:
        ...

    def play(self) -> None:
        ...

    def pause(self) -> None:
        ...

    def stop(self) -> None:
        ...

    def seek(self, position: float) -> None:
        ...

    def set_speed(self, speed: float) -> None:
        ...

    def set_volume(self, volume: float) -> None:
        ...

    def set_loop(
        self,
        start_seconds: float | None,
        end_seconds: float | None,
    ) -> None:
        ...

    @property
    def position_seconds(self) -> float:
        ...

    @property
    def duration_seconds(self) -> float | None:
        ...


class PlaylistRepository(Protocol):
    def get(self, playlist_id: str) -> Playlist | None:
        ...

    def list_all(self) -> tuple[Playlist, ...]:
        ...

    def reorder_playlists(self, ordered_playlist_ids: Sequence[str]) -> None:
        ...

    def save(self, playlist: Playlist) -> None:
        ...

    def delete(self, playlist_id: str) -> None:
        ...


class CdReadError(RuntimeError):
    pass


class MetadataLookupError(RuntimeError):
    pass


class CdDriveReader(Protocol):
    def list_drives(self) -> tuple[str, ...]:
        """Return the drive identifiers (e.g. ``E:``) that contain a CD-ROM drive."""
        ...

    def read_toc(self, drive: str) -> CdToc:
        ...

    def read_cd_text(self, drive: str) -> CdTextMetadata | None:
        ...

    def open_session(self, drive: str) -> AbstractContextManager[CdReadSession]:
        ...


class CdReadSession(Protocol):
    def read_sectors(self, start_lba: int, sector_count: int) -> bytes:
        """Return raw 16-bit stereo 44.1 kHz PCM for the given sectors (2352 bytes each)."""
        ...


@dataclass(frozen=True)
class CdMetadata:
    release_id: str
    album: str
    artist: str
    track_titles: tuple[str, ...]


@dataclass(frozen=True)
class CdTextMetadata:
    album: str
    artist: str
    track_titles: tuple[str, ...]
    track_artists: tuple[str, ...]


@dataclass(frozen=True)
class CdTrackMetadata:
    title: str
    artist: str
    album: str
    score: float


class CdTrackRecognizer(Protocol):
    def identify_track(
        self,
        pcm_chunks: Iterable[bytes],
        duration_seconds: float,
    ) -> CdTrackMetadata | None:
        ...


class CdMetadataProvider(Protocol):
    def lookup(self, disc_id: str, track_count: int) -> CdMetadata | None:
        """Return metadata for the disc, or None when the disc is unknown."""
        ...

    def fetch_cover(self, release_id: str) -> bytes | None:
        ...


@dataclass(frozen=True)
class Mp3Tags:
    title: str
    album: str
    artist: str
    track_number: int
    cover: bytes | None = None


class Mp3Writer(Protocol):
    def write(
        self,
        path: Path,
        pcm_chunks: Iterable[bytes],
        bitrate_kbps: int,
        tags: Mp3Tags,
    ) -> None:
        """Encode PCM chunks to a CBR MP3 at ``path`` and write ID3 tags."""
        ...