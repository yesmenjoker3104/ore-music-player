from __future__ import annotations

import threading
from base64 import b64decode
from contextlib import contextmanager
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from mutagen.mp3 import MP3
from PySide6.QtWidgets import QApplication

from ore_music_player.application.cd_rip_service import (
    DEFAULT_ALBUM,
    CdDisc,
    CdRipCancelled,
    CdRipService,
    RipRequest,
    RipTrack,
)
from ore_music_player.application.ports import (
    CdMetadata,
    CdTextMetadata,
    CdTrackMetadata,
    MetadataLookupError,
    Mp3Tags,
)
from ore_music_player.domain.cd_toc import CdToc, CdTrack, compute_disc_id
from ore_music_player.infrastructure.audio.metadata import read_cover_image
from ore_music_player.infrastructure.cdrip.mp3_writer import LameMp3Writer
from ore_music_player.infrastructure.cdrip.windows_cd_reader import _parse_cd_text
from ore_music_player.ui.cd_rip_dialog import CdRipDialog

SECTOR_BYTES = 2352
PNG_IMAGE = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _two_track_toc() -> CdToc:
    return CdToc(tracks=(CdTrack(1, 0), CdTrack(2, 100)), leadout_lba=200)


class FakeDriveReader:
    def __init__(
        self,
        toc: CdToc,
        cancel_event: threading.Event | None = None,
        cancel_at_lba: int | None = None,
        cd_text: CdTextMetadata | None = None,
    ) -> None:
        self._toc = toc
        self._cancel_event = cancel_event
        self._cancel_at_lba = cancel_at_lba
        self._cd_text = cd_text
        self.session_opens = 0
        self.toc_reads = 0

    def list_drives(self) -> tuple[str, ...]:
        return ("E:",)

    def read_toc(self, drive: str) -> CdToc:
        self.toc_reads += 1
        return self._toc

    def read_cd_text(self, drive: str) -> CdTextMetadata | None:
        return self._cd_text

    @contextmanager
    def open_session(self, drive: str):
        self.session_opens += 1
        yield self

    def read_sectors(self, start_lba: int, sector_count: int) -> bytes:
        if start_lba == self._cancel_at_lba and self._cancel_event is not None:
            self._cancel_event.set()
        return b"\x00" * (sector_count * SECTOR_BYTES)


class FakeMetadataProvider:
    def __init__(
        self,
        metadata: CdMetadata | None = None,
        error: Exception | None = None,
    ) -> None:
        self._metadata = metadata
        self._error = error

    def lookup(self, disc_id: str, track_count: int) -> CdMetadata | None:
        if self._error is not None:
            raise self._error
        return self._metadata

    def fetch_cover(self, release_id: str) -> bytes | None:
        return None


class FakeMp3Writer:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, int, Mp3Tags]] = []

    def write(self, path: Path, pcm_chunks, bitrate_kbps: int, tags: Mp3Tags) -> None:
        path.write_bytes(b"partial")
        for _ in pcm_chunks:
            pass
        self.calls.append((path, bitrate_kbps, tags))


class FakeTrackRecognizer:
    def __init__(self, matches: tuple[CdTrackMetadata | None, ...]) -> None:
        self._matches = iter(matches)
        self.calls = 0

    def identify_track(self, pcm_chunks, duration_seconds: float):
        self.calls += 1
        for _ in pcm_chunks:
            pass
        return next(self._matches)


def test_disc_id_matches_musicbrainz_example() -> None:
    toc = CdToc(
        tracks=(
            CdTrack(1, 0),
            CdTrack(2, 15213),
            CdTrack(3, 32164),
            CdTrack(4, 46442),
            CdTrack(5, 63264),
            CdTrack(6, 80339),
        ),
        leadout_lba=95312,
    )

    assert compute_disc_id(toc) == "49HHV7Eb8UKF3aQiNmu1GR8vKTY-"


def test_rip_writes_named_files_with_requested_bitrate(tmp_path: Path) -> None:
    writer = FakeMp3Writer()
    reader = FakeDriveReader(_two_track_toc())
    service = CdRipService(reader, FakeMetadataProvider(), writer)
    disc = service.read_disc("E:")
    request = RipRequest(
        tracks=(RipTrack(1, "Intro"), RipTrack(2, "A/B:C")),
        album="Album",
        artist="Artist",
        output_dir=tmp_path,
        bitrate_kbps=256,
    )

    files = service.rip(disc, request)

    album_dir = tmp_path / "Artist" / "Album"
    assert files == (album_dir / "01 Intro.mp3", album_dir / "02 A_B_C.mp3")
    assert all(path.is_file() for path in files)
    assert reader.session_opens == 1
    assert [call[1] for call in writer.calls] == [256, 256]
    assert writer.calls[1][2] == Mp3Tags(
        title="A/B:C",
        album="Album",
        artist="Artist",
        track_number=2,
        cover=None,
    )


def test_rip_uses_per_track_metadata_for_paths_and_tags(tmp_path: Path) -> None:
    writer = FakeMp3Writer()
    service = CdRipService(
        FakeDriveReader(_two_track_toc()), FakeMetadataProvider(), writer
    )
    disc = service.read_disc("E:")
    request = RipRequest(
        tracks=(
            RipTrack(1, "First", artist="Artist A", album="Album A"),
            RipTrack(2, "Second", artist="Artist B", album="Album B"),
        ),
        album="Mix",
        artist="Various Artists",
        output_dir=tmp_path,
    )

    files = service.rip(disc, request)

    assert files == (
        tmp_path / "Artist A" / "Album A" / "01 First.mp3",
        tmp_path / "Artist B" / "Album B" / "02 Second.mp3",
    )
    assert writer.calls[0][2].artist == "Artist A"
    assert writer.calls[0][2].album == "Album A"
    assert writer.calls[1][2].artist == "Artist B"
    assert writer.calls[1][2].album == "Album B"


def test_rip_rejects_bitrate_outside_cbr_list(tmp_path: Path) -> None:
    service = CdRipService(
        FakeDriveReader(_two_track_toc()), FakeMetadataProvider(), FakeMp3Writer()
    )
    disc = service.read_disc("E:")
    request = RipRequest(
        tracks=(RipTrack(1, "Intro"),),
        album="Album",
        artist="",
        output_dir=tmp_path,
        bitrate_kbps=130,
    )

    with pytest.raises(ValueError):
        service.rip(disc, request)


def test_cancel_removes_partial_file_and_reports_completed(tmp_path: Path) -> None:
    cancel = threading.Event()
    reader = FakeDriveReader(_two_track_toc(), cancel_event=cancel, cancel_at_lba=100)
    service = CdRipService(reader, FakeMetadataProvider(), FakeMp3Writer())
    disc = service.read_disc("E:")
    request = RipRequest(
        tracks=(RipTrack(1, "Intro"), RipTrack(2, "Outro")),
        album="Album",
        artist="",
        output_dir=tmp_path,
    )

    with pytest.raises(CdRipCancelled) as excinfo:
        service.rip(disc, request, cancel_event=cancel)

    album_dir = tmp_path / "Unknown Artist" / "Album"
    assert excinfo.value.completed == (album_dir / "01 Intro.mp3",)
    assert (album_dir / "01 Intro.mp3").is_file()
    assert not (album_dir / "02 Outro.mp3").exists()


def test_read_disc_uses_default_names_when_metadata_lookup_fails() -> None:
    service = CdRipService(
        FakeDriveReader(_two_track_toc()),
        FakeMetadataProvider(error=MetadataLookupError("offline")),
        FakeMp3Writer(),
    )

    disc = service.read_disc("E:")

    assert disc.album == DEFAULT_ALBUM
    assert disc.track_titles == ("Track 01", "Track 02")
    assert disc.metadata_error == "offline"


def test_refresh_metadata_reuses_toc_and_replaces_disc_metadata() -> None:
    reader = FakeDriveReader(_two_track_toc())
    metadata = FakeMetadataProvider(error=MetadataLookupError("offline"))
    service = CdRipService(reader, metadata, FakeMp3Writer())
    disc = service.read_disc("E:")
    metadata._error = None
    metadata._metadata = CdMetadata(
        release_id="release-1",
        album="New Album",
        artist="New Artist",
        track_titles=("First", "Second"),
    )

    refreshed = service.refresh_metadata(disc)

    assert reader.toc_reads == 1
    assert refreshed.toc is disc.toc
    assert refreshed.disc_id == disc.disc_id
    assert refreshed.album == "New Album"
    assert refreshed.artist == "New Artist"
    assert refreshed.track_titles == ("First", "Second")
    assert refreshed.metadata_error is None


def test_refresh_metadata_only_reidentifies_unresolved_tracks() -> None:
    recognizer = FakeTrackRecognizer(
        (CdTrackMetadata("Song B", "Artist B", "Album B", 0.99),)
    )
    service = CdRipService(
        FakeDriveReader(_two_track_toc()),
        FakeMetadataProvider(),
        FakeMp3Writer(),
        recognizer,
    )
    existing = CdDisc(
        drive="E:",
        toc=_two_track_toc(),
        disc_id="disc-id",
        album="Album A",
        artist="Artist A",
        track_titles=("Song A", "Track 02"),
        track_artists=("Artist A", ""),
        track_albums=("Album A", "Audio CD"),
        metadata_error="503",
    )

    refreshed = service.refresh_metadata(existing)

    assert recognizer.calls == 1
    assert refreshed.track_titles == ("Song A", "Song B")
    assert refreshed.track_artists == ("Artist A", "Artist B")
    assert refreshed.track_albums == ("Album A", "Album B")


def test_read_disc_uses_cd_text() -> None:
    reader = FakeDriveReader(
        _two_track_toc(),
        cd_text=CdTextMetadata(
            album="Mix",
            artist="Various Artists",
            track_titles=("First Song", "Second Song"),
            track_artists=("Artist A", "Artist B"),
        ),
    )
    service = CdRipService(
        reader,
        FakeMetadataProvider(),
        FakeMp3Writer(),
    )

    disc = service.read_disc("E:")

    assert disc.album == "Mix"
    assert disc.track_titles == ("First Song", "Second Song")
    assert disc.track_artists == ("Artist A", "Artist B")


def test_read_disc_uses_fingerprint_for_unmatched_tracks() -> None:
    recognizer = FakeTrackRecognizer(
        (
            CdTrackMetadata("Song A", "Artist A", "Album A", 0.99),
            CdTrackMetadata("Song B", "Artist B", "Album B", 0.98),
        )
    )
    service = CdRipService(
        FakeDriveReader(_two_track_toc()),
        FakeMetadataProvider(),
        FakeMp3Writer(),
        recognizer,
    )

    disc = service.read_disc("E:")

    assert recognizer.calls == 2
    assert disc.track_titles == ("Song A", "Song B")
    assert disc.track_artists == ("Artist A", "Artist B")
    assert disc.track_albums == ("Album A", "Album B")


def test_read_disc_reports_monotonic_metadata_progress() -> None:
    recognizer = FakeTrackRecognizer(
        (
            CdTrackMetadata("Song A", "Artist A", "Album A", 0.99),
            CdTrackMetadata("Song B", "Artist B", "Album B", 0.98),
        )
    )
    service = CdRipService(
        FakeDriveReader(_two_track_toc()),
        FakeMetadataProvider(),
        FakeMp3Writer(),
        recognizer,
    )
    events: list[tuple[int, int, float, str]] = []

    service.read_disc("E:", lambda *args: events.append(args))

    assert events[0][3] == "CD情報を読み取り中..."
    assert events[-1][2] == 1.0
    assert events[-1][3] == "メタ情報の取得完了"
    assert all(
        current[2] >= previous[2]
        for previous, current in zip(events, events[1:])
    )
    assert any("AcoustID" in event[3] for event in events)


def test_cd_rip_dialog_refreshes_metadata_fields_in_place(tmp_path: Path) -> None:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    toc = _two_track_toc()
    disc = CdDisc(
        drive="E:",
        toc=toc,
        disc_id="disc-id",
        album="Audio CD",
        artist="",
        track_titles=("Track 01", "Track 02"),
        metadata_error="offline",
    )
    dialog = CdRipDialog(disc, (), tmp_path, 192)
    refreshed = CdDisc(
        drive="E:",
        toc=toc,
        disc_id="disc-id",
        album="Album",
        artist="Artist",
        track_titles=("Intro", "Outro"),
    )

    dialog.set_metadata_refreshing(True)
    assert dialog.refresh_button.text() == "再取得中..."
    assert not dialog.refresh_button.isEnabled()
    assert not dialog.import_button.isEnabled()

    dialog.update_disc(refreshed)
    dialog.set_metadata_refreshing(False)

    assert dialog.album_edit.text() == "Album"
    assert dialog.artist_edit.text() == "Artist"
    assert dialog.track_table.item(0, 2).text() == "Intro"
    assert dialog.track_table.item(1, 2).text() == "Outro"
    assert dialog.metadata_message.isHidden()
    assert dialog.import_button.isEnabled()
    dialog.close()
    application.processEvents()


def test_has_readable_disc_only_checks_toc() -> None:
    reader = FakeDriveReader(_two_track_toc())
    service = CdRipService(reader, FakeMetadataProvider(), FakeMp3Writer())

    assert service.has_readable_disc() is True
    assert reader.session_opens == 0


def test_parse_cd_text_extracts_disc_and_track_names() -> None:
    def pack(
        pack_type: int,
        track: int,
        sequence: int,
        text: bytes,
    ) -> bytes:
        return (
            bytes((pack_type, track, sequence, 0))
            + text.ljust(12, b"\0")[:12]
            + b"\0\0"
        )

    descriptors = b"".join(
        (
            pack(0x80, 0, 0, b"Mix"),
            pack(0x81, 0, 0, b"Various"),
            pack(0x80, 1, 1, b"One\0Two"),
            pack(0x81, 1, 1, b"A\0B"),
        )
    )
    parsed = _parse_cd_text(b"\0" * 4 + descriptors)

    assert parsed == CdTextMetadata(
        album="Mix",
        artist="Various",
        track_titles=("One", "Two"),
        track_artists=("A", "B"),
    )


def test_lame_writer_encodes_cbr_mp3_with_id3_tags(tmp_path: Path) -> None:
    path = tmp_path / "01 Intro.mp3"
    one_second_stereo = b"\x00" * (44100 * 4)
    tags = Mp3Tags(
        title="Intro",
        album="Album",
        artist="",
        track_number=1,
        cover=PNG_IMAGE,
    )

    LameMp3Writer().write(
        path,
        [one_second_stereo[:20000], one_second_stereo[20000:]],
        256,
        tags,
    )

    audio = MP3(path)
    assert audio.info.bitrate == 256000
    assert audio.info.sample_rate == 44100
    assert ID3(path)["TIT2"].text == ["Intro"]
    assert read_cover_image(path) == PNG_IMAGE
