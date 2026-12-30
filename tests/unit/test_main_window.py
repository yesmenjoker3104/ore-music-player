import gc
import json
import tempfile
import wave
from base64 import b64decode
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import FakePlaylistRepository
from PySide6.QtCore import QItemSelectionModel, QSettings, QSize, Qt
from PySide6.QtGui import QIcon, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMessageBox,
    QPushButton,
    QSlider,
)

from ore_music_player.application.playback_service import PlaybackService
from ore_music_player.application.playlist_service import PlaylistService
from ore_music_player.application.ports import PlaybackBackendError
from ore_music_player.domain.models import Track
from ore_music_player.ui.icon_button import IconButton
from ore_music_player.ui.main_window import (
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    PRACTICE_STEP_BUTTON_SIZE,
    SLIDER_GROOVE_HEIGHT,
    MainWindow,
    PlaybackMode,
)
from ore_music_player.version import __version__

TEST_SETTINGS_PATH = Path(tempfile.gettempdir()) / "ore-music-player-test-settings.ini"
PNG_IMAGE = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@dataclass
class FakePlaybackBackend:
    speed_calls: list[float] = field(default_factory=list)
    volume_calls: list[float] = field(default_factory=list)
    seek_calls: list[float] = field(default_factory=list)
    loop_calls: list[tuple[float | None, float | None]] = field(
        default_factory=list
    )
    play_calls: int = 0
    pause_calls: int = 0
    stop_calls: int = 0
    position_seconds: float = 0.0
    duration_seconds: float | None = None
    fail_seek: bool = False
    stem_volume_values: dict[str, float] = field(default_factory=dict)

    def load(self, track) -> None:
        pass

    def play(self) -> None:
        self.play_calls += 1

    def pause(self) -> None:
        self.pause_calls += 1

    def stop(self) -> None:
        self.stop_calls += 1

    def seek(self, position: float) -> None:
        if self.fail_seek:
            raise PlaybackBackendError("seek failed")
        self.seek_calls.append(position)
        self.position_seconds = position

    def set_speed(self, speed: float) -> None:
        self.speed_calls.append(speed)

    def set_volume(self, volume: float) -> None:
        self.volume_calls.append(volume)

    def set_loop(
        self,
        start_seconds: float | None,
        end_seconds: float | None,
    ) -> None:
        self.loop_calls.append((start_seconds, end_seconds))

    @property
    def stem_volumes(self) -> dict[str, float]:
        return dict(self.stem_volume_values)

    def set_stem_volume(self, stem_name: str, volume: float) -> None:
        self.stem_volume_values[stem_name] = volume


@dataclass
class FakeSeparationService:
    stem_track_ids: set[str] = field(default_factory=set)

    def has_stems(self, track_id: str) -> bool:
        return track_id in self.stem_track_ids


@pytest.fixture(scope="session")
def qt_application() -> QApplication:
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    return application


@pytest.fixture(autouse=True)
def clear_test_settings() -> None:
    settings = QSettings(str(TEST_SETTINGS_PATH), QSettings.Format.IniFormat)
    settings.clear()
    settings.sync()
    yield
    settings.clear()
    settings.sync()


@pytest.fixture(autouse=True)
def delete_test_windows(qt_application: QApplication) -> Iterator[None]:
    yield
    for widget in QApplication.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    qt_application.processEvents()
    gc.collect()


def make_window(
    qt_application: QApplication,
) -> tuple[MainWindow, FakePlaybackBackend]:
    backend = FakePlaybackBackend()
    repository = FakePlaylistRepository()
    window = MainWindow(
        PlaybackService(backend),
        PlaylistService(repository),
        TEST_SETTINGS_PATH,
    )
    return window, backend


def test_switching_to_stems_stops_normal_playback(
    qt_application: QApplication,
) -> None:
    normal_backend = FakePlaybackBackend()
    stem_backend = FakePlaybackBackend()
    window = MainWindow(
        PlaybackService(normal_backend),
        PlaylistService(FakePlaylistRepository()),
        TEST_SETTINGS_PATH,
        separation_service=FakeSeparationService({"track-with-stems"}),
        stem_playback_backend=stem_backend,
    )
    normal_backend.play()

    window._switch_playback_backend(
        Track("track-with-stems", "song.wav", "Song"),
    )

    assert normal_backend.stop_calls == 1
    assert window.playback_service.backend is stem_backend
    window.close()


def test_playback_session_is_saved_and_restored(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"audio")
    second_path.write_bytes(b"audio")
    repository = FakePlaylistRepository()
    playlist_service = PlaylistService(repository)
    first_backend = FakePlaybackBackend()
    first_window = MainWindow(
        PlaybackService(first_backend),
        playlist_service,
        TEST_SETTINGS_PATH,
    )
    first_track = Track("track-001", str(first_path), "First", duration_seconds=120.0)
    second_track = Track("track-002", str(second_path), "Second", duration_seconds=90.0)
    playlist_service.create("playlist-001", "Practice")
    playlist_service.add_track("playlist-001", first_track)
    playlist_service.add_track("playlist-001", second_track)
    first_window.playlist_view.refresh()
    first_window.load_tracks(
        (first_track, second_track),
        index=1,
        playlist_id="playlist-001",
    )
    first_window.playback_service.set_speed("0.75")
    first_window.playback_service.set_a(10.0)
    first_window.playback_service.set_b(40.0)
    first_window.playback_service.enable_loop()
    first_window._playback_mode = PlaybackMode.REPEAT_ONE
    first_window._update_playback_mode_button()
    first_backend.position_seconds = 25.0
    first_window.close()

    restored_backend = FakePlaybackBackend()
    restored_window = MainWindow(
        PlaybackService(restored_backend),
        PlaylistService(repository),
        TEST_SETTINGS_PATH,
    )
    try:
        assert [track.track_id for track in restored_window._queue] == [
            "track-001",
            "track-002",
        ]
        assert restored_window._queue_index == 1
        assert restored_window._current_track is not None
        assert restored_window._current_track.track_id == "track-002"
        assert restored_window._playback_playlist_id == "playlist-001"
        assert restored_window.playlist_view.selected_playlist_id() == "playlist-001"
        assert restored_window.playback_service.state.speed == Decimal("0.75")
        assert restored_window.playback_service.state.a_point_seconds == 10.0
        assert restored_window.playback_service.state.b_point_seconds == 40.0
        assert restored_window.playback_service.state.loop_enabled is True
        assert restored_backend.position_seconds == 25.0
        assert restored_backend.play_calls == 0
        assert restored_window._playback_mode is PlaybackMode.REPEAT_ONE
    finally:
        restored_window.close()


def test_stem_volumes_are_saved_and_restored(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "stem-track.wav"
    audio_path.write_bytes(b"audio")
    repository = FakePlaylistRepository()
    separation_service = FakeSeparationService({"stem-track"})
    first_stem_backend = FakePlaybackBackend()
    first_window = MainWindow(
        PlaybackService(FakePlaybackBackend()),
        PlaylistService(repository),
        TEST_SETTINGS_PATH,
        separation_service=separation_service,
        stem_playback_backend=first_stem_backend,
    )
    first_window.load_tracks(
        (Track("stem-track", str(audio_path), "Stem Track"),),
    )
    first_window._on_stem_volume_changed("vocals", 25)
    first_window._on_stem_volume_changed("drums", 60)
    first_window.close()

    restored_stem_backend = FakePlaybackBackend()
    restored_window = MainWindow(
        PlaybackService(FakePlaybackBackend()),
        PlaylistService(repository),
        TEST_SETTINGS_PATH,
        separation_service=separation_service,
        stem_playback_backend=restored_stem_backend,
    )
    try:
        assert restored_window._stem_volume_values == {
            "vocals": 0.25,
            "drums": 0.6,
        }
        assert restored_stem_backend.stem_volumes == {
            "vocals": 0.25,
            "drums": 0.6,
        }
    finally:
        restored_window.close()


def test_invalid_playback_session_is_ignored(
    qt_application: QApplication,
) -> None:
    settings = QSettings(str(TEST_SETTINGS_PATH), QSettings.Format.IniFormat)
    settings.setValue(MainWindow._PLAYBACK_SESSION_KEY, "not-json")
    settings.sync()

    window, backend = make_window(qt_application)
    try:
        assert window._queue == ()
        assert backend.play_calls == 0
    finally:
        window.close()


def test_missing_tracks_are_removed_from_playback_session(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    missing_path = tmp_path / "missing.wav"
    settings = QSettings(str(TEST_SETTINGS_PATH), QSettings.Format.IniFormat)
    settings.setValue(
        MainWindow._PLAYBACK_SESSION_KEY,
        json.dumps(
            {
                "version": MainWindow._PLAYBACK_SESSION_VERSION,
                "queue": [
                    {
                        "track_id": "missing-track",
                        "path": str(missing_path),
                        "title": "Missing",
                    }
                ],
                "queue_index": 0,
                "current_track_id": "missing-track",
            },
        ),
    )
    settings.sync()

    window, backend = make_window(qt_application)
    try:
        assert window._queue == ()
        assert backend.play_calls == 0
    finally:
        window.close()


def test_unplayed_registered_tracks_do_not_create_playback_session(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "registered-only.wav"
    audio_path.write_bytes(b"audio")
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._append_tracks(window._tracks_from_paths((audio_path,)))
    window.playback_service.stop()
    window._current_track = None
    window.close()

    settings = QSettings(str(TEST_SETTINGS_PATH), QSettings.Format.IniFormat)
    assert not settings.contains(MainWindow._PLAYBACK_SESSION_KEY)


def test_file_operations_are_in_file_menu_not_tile_buttons(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)

    file_menu_action = next(
        action for action in window.menuBar().actions() if action.text() == "ファイル"
    )
    file_menu = file_menu_action.menu()
    assert file_menu is not None
    assert [action.text() for action in file_menu.actions()] == [
        "音声ファイルを開く",
        "フォルダを開く",
        "CDから取り込み...",
        "AcoustID設定...",
        "更新を確認",
    ]

    button_texts = {
        button.text() for button in window.findChildren(QPushButton)
    }
    assert "音声ファイル\nを開く" not in button_texts
    assert "フォルダを開く" not in button_texts

    window.close()


def test_current_track_displays_embedded_cover_art(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    track = Track(
        track_id="cover-track",
        path="C:/Music/cover.mp3",
        title="Cover",
    )

    with patch(
        "ore_music_player.ui.main_window.read_cover_image",
        return_value=PNG_IMAGE,
    ):
        window.load_tracks((track,))

    assert window.cover_art_label.isHidden() is False
    assert window.cover_art_label.pixmap() is not None
    assert window.cover_art_label.width() == 52
    assert window.cover_art_label.height() == 52
    window.close()


def test_current_track_without_cover_displays_placeholder(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    track = Track(
        track_id="no-cover-track",
        path="C:/Music/no-cover.mp3",
        title="No Cover",
    )

    with patch(
        "ore_music_player.ui.main_window.read_cover_image",
        return_value=None,
    ):
        window.load_tracks((track,))

    assert window.cover_art_label.isHidden() is False
    assert window.cover_art_label.text() == "♪"
    assert window.cover_art_label.toolTip() == "ジャケット画像なし"
    assert window.cover_art_label.width() == 52
    assert window.cover_art_label.height() == 52
    window.close()


def test_clicking_cover_opens_track_details(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    track = Track(
        track_id="detail-track",
        path="C:/Music/detail.mp3",
        title="Detail",
    )
    window.load_tracks((track,))

    with patch(
        "ore_music_player.ui.main_window.TrackDetailsDialog"
    ) as dialog_class:
        window.cover_art_label.clicked.emit()

    dialog_class.assert_called_once_with(track, window)
    dialog_class.return_value.exec.assert_called_once_with()
    window.close()


def test_cd_rip_button_is_active_only_while_disc_is_present(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    assert window.cd_rip_button.isEnabled() is False

    window._update_cd_presence(True)
    assert window.cd_rip_button.isEnabled() is True
    assert window.cd_rip_button.toolTip() == "CDを取り込む"

    window._update_cd_presence(False)
    assert window.cd_rip_button.isEnabled() is False
    assert "挿入" in window.cd_rip_button.toolTip()
    window.close()


def test_application_icon_is_configured(
    qt_application: QApplication,
) -> None:
    from ore_music_player.app import _application_icon_path

    icon_path = _application_icon_path()
    assert icon_path.is_file()
    qt_application.setWindowIcon(QIcon(str(icon_path)))
    assert not qt_application.windowIcon().isNull()


def test_file_tree_uses_filesystem_hierarchy_and_duration_column(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    music_folder = tmp_path / "music"
    nested_folder = music_folder / "practice"
    nested_folder.mkdir(parents=True)
    audio_path = nested_folder / "second.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(100)
        audio.writeframes(b"\0\0" * 100)

    window.load_tracks(
        (Track("track-001", str(audio_path), "Second", duration_seconds=1.0),)
    )
    QTest.qWait(100)

    assert window.file_system_model.columnCount() == 2
    assert [
        window.file_system_model.headerData(
            column,
            Qt.Orientation.Horizontal,
        )
        for column in range(window.file_system_model.columnCount())
    ] == ["ファイル名", "再生時間"]
    index = window.file_system_model.index(str(audio_path))
    assert index.isValid()
    assert window.file_system_model.fileName(index) == "second.wav"
    assert (
        window.file_system_model.data(
            index.siblingAtColumn(1),
            Qt.ItemDataRole.DisplayRole,
        )
        == "0:01"
    )

    window.close()


def test_file_tree_loads_duration_for_track_without_cached_duration(
    qt_application: QApplication,
    tmp_path,
):
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "uncached.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(100)
        audio.writeframes(b"\0\0" * 250)

    try:
        window.load_tracks((Track("uncached", str(audio_path), "Uncached"),))
        QTest.qWait(100)
        index = window.file_system_model.index(str(audio_path))

        assert window.file_system_model.data(index.siblingAtColumn(1)) == "0:02"
    finally:
        window.close()


def test_file_tree_reuses_duration_cache_after_restart(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
):
    import ore_music_player.ui.main_window as main_window_module

    window, _ = make_window(qt_application)
    audio_path = tmp_path / "cached.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(100)
        audio.writeframes(b"\0\0" * 250)

    window.load_tracks((Track("cached", str(audio_path), "Cached"),))
    QTest.qWait(100)
    index = window.file_system_model.index(str(audio_path))
    assert window.file_system_model.data(index.siblingAtColumn(1)) == "0:02"
    window.close()

    monkeypatch.setattr(
        main_window_module,
        "read_duration_seconds",
        lambda _path: pytest.fail("duration must be loaded from the persistent cache"),
    )
    restarted_window, _ = make_window(qt_application)
    try:
        index = restarted_window.file_system_model.index(str(audio_path))
        assert restarted_window.file_system_model.data(index.siblingAtColumn(1)) == "0:02"
    finally:
        restarted_window.close()


def test_file_tree_filter_hides_non_matching_audio_files(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")
    window._set_file_tree_root(tmp_path)
    window.load_tracks(window._tracks_from_paths((first_path, second_path)))
    QTest.qWait(100)

    window.file_filter_edit.setText("first")
    QTest.qWait(100)
    first_index = window.file_system_model.index(str(first_path))
    second_index = window.file_system_model.index(str(second_path))

    assert not window.file_tree.isRowHidden(first_index.row(), first_index.parent())
    assert window.file_tree.isRowHidden(second_index.row(), second_index.parent())
    window.close()


def test_playing_file_tree_row_uses_background_highlight(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "playing.wav"
    audio_path.write_bytes(b"audio")
    window._settings.clear()
    window._set_file_tree_root(tmp_path)
    window.load_tracks(
        (Track("track-001", str(audio_path), "Playing"),)
    )
    QTest.qWait(100)

    index = window.file_system_model.index(str(audio_path))
    background = window.file_system_model.data(
        index,
        Qt.ItemDataRole.BackgroundRole,
    )

    assert background is not None
    assert background.name() == "#b8d8e8"
    foreground = window.file_system_model.data(
        index,
        Qt.ItemDataRole.ForegroundRole,
    )
    assert foreground is not None
    assert foreground.name() == "#102a43"
    window.close()


def test_loading_track_updates_recent_menu(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    audio_path = tmp_path / "recent.wav"
    audio_path.write_bytes(b"audio")

    window.load_tracks(window._tracks_from_paths((audio_path,)))

    assert window._recent_paths[0] == audio_path.resolve()
    assert window.recent_menu.actions()[0].text() == audio_path.name
    window.close()


def test_open_folders_keep_both_folders_visible(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()
    window._queue = ()
    window._drive_roots.clear()
    window.drive_selector.clear()
    parent_folder = tmp_path / "band-practice"
    first_folder = parent_folder / "first-band"
    second_folder = parent_folder / "second-band"
    first_folder.mkdir(parents=True)
    second_folder.mkdir()
    first_path = first_folder / "first.wav"
    second_path = second_folder / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(first_folder),
    )
    window.open_folder()
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(second_folder),
    )
    window.open_folder()

    assert Path(window.file_root_label.text()) == first_folder
    assert {Path(track.path) for track in window._queue} == {
        first_path,
        second_path,
    }
    window.close()


def test_registered_folder_roots_merge_nested_folder_under_parent(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()
    pc_folder = tmp_path / "04_PC"
    music_folder = tmp_path / "05_MUSIC"
    nested_folder = music_folder / "band" / "OT"
    pc_folder.mkdir()
    nested_folder.mkdir(parents=True)

    window._registered_folders.update({pc_folder, music_folder, nested_folder})
    window._registered_paths.update(
        {
            pc_folder / "pc.wav",
            nested_folder / "ot.wav",
        }
    )
    window.file_system_model.set_root_paths(window._registered_folders)

    assert window.file_system_model._root_paths == (pc_folder, music_folder)
    assert not window.file_system_model.parent(
        window.file_system_model.index(str(music_folder))
    ).isValid()
    window.close()


def test_file_tree_accepts_dropped_audio_files_and_folders(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    direct_file = tmp_path / "direct.mp3"
    dropped_folder = tmp_path / "album"
    nested_file = dropped_folder / "nested" / "song.flac"
    ignored_file = dropped_folder / "cover.jpg"
    direct_file.write_bytes(b"audio")
    nested_file.parent.mkdir(parents=True)
    nested_file.write_bytes(b"audio")
    ignored_file.write_bytes(b"image")

    assert window.file_tree.acceptDrops()
    assert window.file_panel.acceptDrops()
    assert window.file_filter_edit.acceptDrops()
    window.file_tree.paths_dropped.emit([direct_file, dropped_folder, ignored_file])
    qt_application.processEvents()

    assert {Path(track.path) for track in window._queue} == {
        direct_file,
        nested_file,
    }
    assert dropped_folder.resolve() in window._registered_folders
    assert direct_file.resolve() in window._registered_paths
    assert nested_file.resolve() in window._registered_paths
    assert Path(window.file_root_label.text()) == tmp_path
    window.close()


def test_left_pane_event_filter_accepts_url_drop(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "song.mp3"
    audio_path.write_bytes(b"audio")

    class DropMimeData:
        def hasUrls(self) -> bool:
            return True

        def urls(self):
            from PySide6.QtCore import QUrl

            return [QUrl.fromLocalFile(str(audio_path))]

    class DropEvent:
        def mimeData(self):
            return DropMimeData()

        def type(self):
            from PySide6.QtCore import QEvent

            return QEvent.Type.Drop

        def acceptProposedAction(self) -> None:
            pass

    assert window.eventFilter(window.file_filter_edit, DropEvent())
    assert {Path(track.path) for track in window._queue} == {audio_path}
    window.close()


def test_dropping_nested_registered_folder_still_reveals_it(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    parent = tmp_path / "music"
    child = parent / "202707_LIVE"
    child.mkdir(parents=True)
    audio_path = child / "song.mp3"
    audio_path.write_bytes(b"audio")
    window._registered_folders.add(parent.resolve())
    window._append_tracks(window._tracks_from_paths([audio_path], read_durations=False))
    window._set_file_tree_root(parent)

    window._add_dropped_paths([child])
    qt_application.processEvents()

    assert window._queue
    assert len(window._queue) == 1
    assert Path(window.file_root_label.text()) == child.resolve()
    child_index = window.file_system_model.index(str(child))
    assert child_index.isValid()
    window.close()


def test_expanding_folder_updates_only_that_folder(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    parent = tmp_path / "music"
    child = parent / "child"
    child.mkdir(parents=True)
    (child / "song.mp3").write_bytes(b"audio")
    window._registered_folders.add(parent.resolve())
    window._append_tracks(window._tracks_from_paths([child / "song.mp3"], read_durations=False))
    window._set_file_tree_root(parent)
    parent_index = window.file_system_model.index(str(parent))
    child_index = window.file_system_model.index(str(child))

    calls: list = []
    original = window._update_file_tree_children
    window._update_file_tree_children = lambda index: calls.append(index) or original(index)

    window._update_expanded_file_tree_visibility(parent_index)

    assert calls == [parent_index]
    assert child_index.isValid()
    window.close()


@pytest.mark.parametrize("via_drop", [False, True])
def test_adding_folder_inside_registered_folder_shows_it_in_tree(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
    via_drop: bool,
) -> None:
    window, _ = make_window(qt_application)
    parent = tmp_path / "music"
    child = parent / "202707_LIVE"
    child.mkdir(parents=True)
    (parent / "old.mp3").write_bytes(b"audio")
    song = child / "song.mp3"
    song.write_bytes(b"audio")
    nested_song = child / "Mela!" / "nested.mp3"
    nested_song.parent.mkdir()
    nested_song.write_bytes(b"audio")
    window.show()
    window._registered_folders.add(parent.resolve())
    window._set_file_tree_root(parent)
    # With a queue already present, new tracks are not auto-loaded and selected.
    window._append_tracks(window._tracks_from_paths([parent / "old.mp3"], read_durations=False))

    if via_drop:
        window._add_dropped_paths([child])
    else:
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(child))
        window.open_folder()

    def visible_names() -> set[str]:
        model = window.file_system_model
        child_index = model.index(str(child))
        rows = (model.index(row, 0, child_index) for row in range(model.rowCount(child_index)))
        return {
            Path(model.filePath(index)).name
            for index in rows
            if index.isValid()
            and not window.file_tree.isRowHidden(index.row(), index.parent())
        }

    for _ in range(30):
        if visible_names() == {"song.mp3", "Mela!"}:
            break
        QTest.qWait(100)

    model = window.file_system_model
    parent_index = model.index(str(parent))
    child_index = model.index(str(child))
    assert window.file_tree.isExpanded(parent_index)
    assert window.file_tree.isExpanded(child_index)
    assert visible_names() == {"song.mp3", "Mela!"}


def test_file_tree_drop_ignores_unsupported_and_missing_paths(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    document = tmp_path / "notes.txt"
    document.write_text("notes")

    window.file_tree.paths_dropped.emit([document, tmp_path / "missing.wav"])
    qt_application.processEvents()

    assert window._queue == ()
    assert not window._registered_folders
    assert not window._registered_paths
    window.close()


def test_delete_button_unregisters_multiple_selected_audio_files(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.mp3"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")
    window._set_file_tree_root(tmp_path)
    window.load_tracks(
        (
            Track("track-001", str(first_path), "First"),
            Track("track-002", str(second_path), "Second"),
        )
    )
    QTest.qWait(100)

    selection_model = window.file_tree.selectionModel()
    select_rows = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    selection_model.select(window.file_system_model.index(str(first_path)), select_rows)
    selection_model.select(window.file_system_model.index(str(second_path)), select_rows)

    assert window.delete_file_button.isEnabled()
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    window.delete_selected_files()

    assert first_path.exists()
    assert second_path.exists()
    assert not window.file_system_model.index(str(first_path)).isValid()
    assert not window.file_system_model.index(str(second_path)).isValid()
    assert window._queue == ()
    assert window._current_track is None
    assert not window.delete_file_button.isEnabled()
    window.close()


def test_readding_unregistered_subfolder_shows_it_in_file_tree(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    parent = tmp_path / "music"
    sub = parent / "practice"
    sub.mkdir(parents=True)
    (sub / "song.wav").write_bytes(b"audio")

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(parent))
    window.open_folder()
    QTest.qWait(100)

    select_rows = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    window.file_tree.selectionModel().select(
        window.file_system_model.index(str(sub)),
        select_rows,
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )
    window.delete_selected_files()
    sub_index = window.file_system_model.index(str(sub))
    assert window.file_tree.isRowHidden(sub_index.row(), sub_index.parent())

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(sub))
    window.open_folder()
    QTest.qWait(100)

    sub_index = window.file_system_model.index(str(sub))
    assert not window.file_tree.isRowHidden(sub_index.row(), sub_index.parent())
    assert [Path(track.path).name for track in window._queue] == ["song.wav"]
    window.close()


def test_delete_button_supports_folders_and_cancel_keeps_file(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()
    folder_path = tmp_path / "practice"
    folder_path.mkdir()
    audio_path = tmp_path / "practice.wav"
    audio_path.write_bytes(b"audio")
    window._set_file_tree_root(tmp_path)
    window._registered_folders.add(folder_path.resolve())
    window._update_file_tree_visibility()
    QTest.qWait(100)
    window._update_file_tree_visibility()

    selection_model = window.file_tree.selectionModel()
    select_rows = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    selection_model.select(window.file_system_model.index(str(folder_path)), select_rows)
    qt_application.processEvents()
    monkeypatch.setattr(
        window,
        "_selected_unregister_paths",
        lambda: (folder_path,),
    )
    window._update_delete_button_state()
    assert window.delete_file_button.isEnabled()

    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.No,
    )
    window.delete_selected_files()
    assert folder_path.exists()
    assert not window.file_tree.isRowHidden(
        window.file_system_model.index(str(folder_path)).row(),
        window.file_system_model.index(str(folder_path)).parent(),
    )

    selection_model.clearSelection()
    selection_model.select(window.file_system_model.index(str(audio_path)), select_rows)
    assert window.delete_file_button.isEnabled()
    window.delete_selected_files()

    assert audio_path.exists()
    window.close()


def test_delete_button_unregisters_folder_without_deleting_it(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    folder_path = tmp_path / "practice"
    folder_path.mkdir()
    audio_path = folder_path / "song.wav"
    audio_path.write_bytes(b"audio")
    window._set_file_tree_root(tmp_path)
    window._registered_folders.add(folder_path.resolve())
    window.load_tracks(window._tracks_from_paths((audio_path,)))
    QTest.qWait(100)

    selection_model = window.file_tree.selectionModel()
    select_rows = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    selection_model.select(window.file_system_model.index(str(folder_path)), select_rows)
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    window.delete_selected_files()

    assert folder_path.exists()
    assert audio_path.exists()
    assert window._queue == ()
    assert audio_path.resolve() not in window._registered_paths
    window.close()


def test_left_pane_settings_are_saved_and_restored(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window._registered_paths.clear()
        window.show()
        qt_application.processEvents()
        window._set_file_tree_root(tmp_path)
        window.resize(700, 520)
        qt_application.processEvents()
        window.main_splitter.setSizes([180, 500])
        window.right_splitter.setSizes([150, 300])
        window.file_tree.setColumnWidth(0, 320)
        window.file_tree.setColumnWidth(1, 95)
        qt_application.processEvents()
        window._save_left_pane_settings()
        saved_left_width = window.main_splitter.sizes()[0]
        saved_right_sizes = window.right_splitter.sizes()
        saved_window_size = window.size()
        saved_file_columns = (
            window.file_tree.columnWidth(0),
            window.file_tree.columnWidth(1),
        )
    finally:
        window.close()

    restored_window, _ = make_window(qt_application)
    try:
        restored_window.resize(saved_window_size)
        restored_window.show()
        qt_application.processEvents()
        assert Path(restored_window.file_system_model.rootPath()) == tmp_path
        assert not restored_window.file_tree.rootIndex().isValid()
        assert restored_window.main_splitter.sizes()[0] == saved_left_width
        # The playback pane is pinned to its content height, so the saved
        # height is not restored; the playlist takes the remaining space.
        assert saved_right_sizes[0] > 0
        assert (
            restored_window.right_splitter.sizes()[0]
            == restored_window.right_splitter.widget(0).sizeHint().height()
        )
        assert abs(restored_window.height() - saved_window_size.height()) <= 6
        assert restored_window.width() >= 700
        assert (
            restored_window.file_tree.columnWidth(0),
            restored_window.file_tree.columnWidth(1),
        ) == saved_file_columns
    finally:
        settings = restored_window._settings
        restored_window.close()
        settings.clear()
        settings.sync()


def test_left_pane_toggle_hides_and_shows_file_panel(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.show()
        qt_application.processEvents()
        assert not window.file_panel.isHidden()

        window.left_pane_button.click()
        qt_application.processEvents()
        assert window.file_panel.isHidden()
        assert window.left_pane_button.art() == "left_pane_off"
        assert window._settings.value(window._LEFT_PANE_VISIBLE_KEY, type=bool) is False

        window.left_pane_button.click()
        qt_application.processEvents()
        assert not window.file_panel.isHidden()
        assert window.left_pane_button.art() == "left_pane_on"
        assert window.main_splitter.sizes()[0] > 0
    finally:
        window._settings.clear()
        window.close()


def test_left_pane_hidden_state_and_width_are_restored(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.resize(1209, 770)
        window.show()
        qt_application.processEvents()
        window.main_splitter.setSizes([300, 500])
        qt_application.processEvents()
        expected_width = window._current_left_pane_width()
        window.toggle_left_pane()
        qt_application.processEvents()
        window._save_left_pane_settings()
    finally:
        window.close()

    restored, _ = make_window(qt_application)
    try:
        restored.resize(1209, 770)
        restored.show()
        qt_application.processEvents()
        assert restored.file_panel.isHidden()
        assert restored.left_pane_button.art() == "left_pane_off"
        assert restored._left_pane_width == expected_width

        restored.toggle_left_pane()
        qt_application.processEvents()
        assert not restored.file_panel.isHidden()
        assert abs(restored.main_splitter.sizes()[0] - expected_width) <= 2
    finally:
        settings = restored._settings
        restored.close()
        settings.clear()
        settings.sync()


def test_practice_mode_shows_only_playback_controls_on_top(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.show()
        qt_application.processEvents()
        normal_width = window.width()
        normal_right_sizes = window.right_splitter.sizes()
        normal_button_width = window.previous_button.width()
        normal_slider_width = window.speed_slider.width()

        window.practice_mode_button.click()
        qt_application.processEvents()
        assert window._practice_mode
        assert bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        assert window.file_panel.isHidden()
        assert window.playlist_view.isHidden()
        assert not window.track_label.isHidden()
        assert window.left_pane_button.isHidden()
        assert window.menuBar().isHidden()
        assert not window.practice_mode_button.isHidden()
        assert not window.position_slider.isHidden()
        assert not window.speed_slider.isHidden()
        assert not window.volume_slider.isHidden()
        assert window.practice_mode_button.art() == "practice_mode_on"
        assert window.width() < normal_width
        assert 0 < window.previous_button.width() < normal_button_width
        assert 0 < window.speed_slider.width() < window.width()
        assert abs(window.speed_slider.width() - window.volume_slider.width()) <= 2
        assert window.size() == window.minimumSizeHint()

        window.practice_mode_button.click()
        qt_application.processEvents()
        assert not window._practice_mode
        assert not bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        assert not window.file_panel.isHidden()
        assert not window.playlist_view.isHidden()
        assert not window.track_label.isHidden()
        assert not window.menuBar().isHidden()
        assert window.practice_mode_button.art() == "practice_mode"
        assert window.width() == normal_width
        assert abs(window.previous_button.width() - normal_button_width) <= 6
        assert abs(window.speed_slider.width() - normal_slider_width) <= 6
        assert window.right_splitter.sizes() == pytest.approx(
            normal_right_sizes,
            abs=2,
        )
    finally:
        window._settings.clear()
        window.close()


def test_playback_controls_scale_with_normal_window_size(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window.show()
        window.resize(1000, 700)
        qt_application.processEvents()

        assert window.previous_button.width() < 96
        assert window.speed_slider.width() == window.volume_slider.width()
    finally:
        window.close()


def test_practice_mode_does_not_overwrite_saved_layout(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.show()
        qt_application.processEvents()
        window.main_splitter.setSizes([300, 500])
        window._save_left_pane_settings()
        saved_splitter = window._settings.value(window._SPLITTER_STATE_KEY)
        saved_right_splitter = window._settings.value(window._RIGHT_SPLITTER_STATE_KEY)
        saved_geometry = window._settings.value(window._WINDOW_GEOMETRY_KEY)

        window.set_practice_mode(True)
        qt_application.processEvents()
        window._save_left_pane_settings()

        assert window._settings.value(window._SPLITTER_STATE_KEY) == saved_splitter
        assert (
            window._settings.value(window._RIGHT_SPLITTER_STATE_KEY)
            == saved_right_splitter
        )
        assert window._settings.value(window._WINDOW_GEOMETRY_KEY) == saved_geometry
        assert window._settings.value(window._LEFT_PANE_VISIBLE_KEY, type=bool) is True
        window.set_practice_mode(False)
    finally:
        window._settings.clear()
        window.close()


def test_saved_left_pane_layout_is_migrated_by_75_pixels(
    qt_application: QApplication,
) -> None:
    settings = QSettings(str(TEST_SETTINGS_PATH), QSettings.Format.IniFormat)
    settings.clear()
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()
    window.main_splitter.setSizes([245, 715])
    splitter_state = window.main_splitter.saveState()
    window.close()
    settings.setValue(window._SPLITTER_STATE_KEY, splitter_state)
    settings.setValue(window._SPLITTER_LAYOUT_VERSION_KEY, 16)
    settings.remove(window._WINDOW_GEOMETRY_KEY)
    settings.sync()

    migrated_window, _ = make_window(qt_application)
    try:
        migrated_window.show()
        migrated_window.resize(1400, migrated_window.height())
        qt_application.processEvents()
        before_width = migrated_window.main_splitter.sizes()[0]
        migrated_window._move_splitter_right()

        assert migrated_window.main_splitter.sizes()[0] == before_width + 100
        assert (
            settings.value(
                migrated_window._SPLITTER_LAYOUT_VERSION_KEY,
                0,
                type=int,
            )
            == 17
        )
    finally:
        migrated_window.close()
        settings.clear()
        settings.sync()


def test_registered_tracks_are_restored_after_root_changes(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    first_folder = tmp_path / "first-drive"
    second_folder = tmp_path / "second-drive"
    first_folder.mkdir()
    second_folder.mkdir()
    first_path = first_folder / "first.wav"
    second_path = second_folder / "second.wav"
    first_path.write_bytes(b"audio")
    second_path.write_bytes(b"audio")

    window._set_file_tree_root(first_folder)
    window._append_tracks(window._tracks_from_paths((first_path,)))
    window._set_file_tree_root(second_folder)
    window._append_tracks(window._tracks_from_paths((second_path,)))
    window.close()

    restored_window, _ = make_window(qt_application)
    try:
        QTest.qWait(250)
        assert restored_window._registered_paths == {
            first_path.resolve(),
            second_path.resolve(),
        }
        assert {
            Path(track.path).resolve() for track in restored_window._queue
        } == restored_window._registered_paths
        for path in (first_path, second_path):
            index = restored_window.file_system_model.index(str(path))
            assert index.isValid()
            assert not restored_window.file_tree.isRowHidden(
                index.row(),
                index.parent(),
            )
    finally:
        settings = restored_window._settings
        restored_window.close()
        settings.clear()
        settings.sync()


def test_playlist_tracks_are_registered_for_left_pane_on_restore(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "playlist-track.wav"
    audio_path.write_bytes(b"audio")
    playlist_service = window.playlist_view.playlist_service
    playlist_service.create("playlist-001", "Practice")
    playlist_service.add_track(
        "playlist-001",
        Track("playlist-track-001", str(audio_path), "Playlist Track"),
    )
    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()
    window._restore_registered_tracks()

    try:
        QTest.qWait(250)
        assert audio_path.resolve() in window._registered_paths
        index = window.file_system_model.index(str(audio_path))
        assert index.isValid()
        assert not window.file_tree.isRowHidden(index.row(), index.parent())
    finally:
        settings = window._settings
        window.close()
        settings.clear()
        settings.sync()


def test_tracks_from_paths_reads_audio_duration(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "tone.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(100)
        audio.writeframes(b"\0\0" * 100)

    track = window._tracks_from_paths((audio_path,))[0]

    assert track.duration_seconds == pytest.approx(1.0)
    window.close()


def test_registering_unknown_duration_does_not_clear_file_tree_duration(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    audio_path = tmp_path / "known-duration.wav"
    audio_path.write_bytes(b"audio")
    known_duration = Track(
        "known-duration",
        str(audio_path),
        "Known duration",
        duration_seconds=12.5,
    )
    unknown_duration = Track(
        "unknown-duration",
        str(audio_path),
        "Unknown duration",
    )

    try:
        window._register_tracks((known_duration,))
        window._register_tracks((unknown_duration,))

        index = window.file_system_model.index(str(audio_path))
        assert window.file_system_model.data(index.siblingAtColumn(1)) == "0:12"
    finally:
        window.close()


def test_playback_selection_clears_other_selected_file_rows(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    paths = tuple(tmp_path / f"track-{index}.wav" for index in range(3))
    for path in paths:
        path.write_bytes(b"audio")
    tracks = tuple(
        Track(f"track-{index}", str(path), path.stem, duration_seconds=1.0)
        for index, path in enumerate(paths)
    )

    try:
        window.load_tracks(tracks, index=2)
        selection_model = window.file_tree.selectionModel()
        for path in paths[:2]:
            index = window.file_system_model.index(str(path))
            selection_model.select(
                index,
                QItemSelectionModel.SelectionFlag.Select
                | QItemSelectionModel.SelectionFlag.Rows,
            )

        window._update_file_tree_selection()

        selected_paths = {
            Path(window.file_system_model.filePath(index)).resolve()
            for index in selection_model.selectedRows()
        }
        assert selected_paths == {paths[2].resolve()}
    finally:
        window.close()


def test_open_folder_loads_all_audio_files(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._queue = ()
    music_folder = tmp_path / "music"
    music_folder.mkdir()
    nested_folder = music_folder / "practice"
    nested_folder.mkdir()
    for path in (
        music_folder / "first.wav",
        nested_folder / "second.wav",
        nested_folder / "third.wav",
    ):
        with wave.open(str(path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(100)
            audio.writeframes(b"\0\0" * 100)
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(music_folder),
    )

    window.open_folder()

    assert [Path(track.path).name for track in window._queue] == [
        "first.wav",
        "second.wav",
        "third.wav",
    ]
    qt_application.processEvents()
    nested_index = window.file_system_model.index(str(nested_folder))
    assert not window.file_tree.isExpanded(nested_index)
    assert not window.file_tree.isRowHidden(
        window.file_system_model.index(str(music_folder / "first.wav")).row(),
        window.file_system_model.index(str(music_folder / "first.wav")).parent(),
    )
    window.close()


def test_file_tree_hides_unregistered_audio_files(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    music_folder = tmp_path / "music"
    music_folder.mkdir()
    registered_path = music_folder / "registered.wav"
    unregistered_path = music_folder / "unregistered.wav"
    for path in (registered_path, unregistered_path):
        path.write_bytes(b"audio")

    window._set_file_tree_root(music_folder)
    window.load_tracks(window._tracks_from_paths((registered_path,)))
    QTest.qWait(100)

    registered_index = window.file_system_model.index(str(registered_path))
    unregistered_index = window.file_system_model.index(str(unregistered_path))
    assert not window.file_tree.isRowHidden(
        registered_index.row(), registered_index.parent()
    )
    assert window.file_tree.isRowHidden(
        unregistered_index.row(), unregistered_index.parent()
    )
    window.close()


def test_registered_audio_remains_visible_after_loading_another_track(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")
    window._set_file_tree_root(tmp_path)

    window.load_tracks(window._tracks_from_paths((first_path,)))
    window.load_tracks(window._tracks_from_paths((second_path,)))
    QTest.qWait(100)

    first_index = window.file_system_model.index(str(first_path))
    second_index = window.file_system_model.index(str(second_path))
    assert not window.file_tree.isRowHidden(first_index.row(), first_index.parent())
    assert not window.file_tree.isRowHidden(second_index.row(), second_index.parent())
    window.close()


def test_drive_selector_is_available_for_multiple_registered_drives(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window._registered_paths = {
        Path("C:/Music/song.wav"),
        Path("D:/Practice/song.wav"),
    }
    window._refresh_drive_selector()

    assert not window.drive_selector.isHidden()
    assert {
        window.drive_selector.itemText(index)
        for index in range(window.drive_selector.count())
    } == {str(Path("C:/")), str(Path("D:/"))}
    window.drive_selector.setCurrentText(str(Path("D:/")))
    assert window._drive_root_path(str(Path("D:/"))) == Path(
        "D:/Practice"
    )
    window.close()


def test_open_folder_appends_to_existing_queue(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_folder = tmp_path / "second"
    second_folder.mkdir()
    second_path = second_folder / "second.wav"
    for path in (first_path, second_path):
        with wave.open(str(path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(100)
            audio.writeframes(b"\0\0" * 100)

    window.load_tracks(window._tracks_from_paths((first_path,)))
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(second_folder),
    )

    window.open_folder()

    assert [Path(track.path).name for track in window._queue] == [
        "first.wav",
        "second.wav",
    ]
    window.close()


def test_open_folder_does_not_duplicate_existing_tracks(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    music_folder = tmp_path / "music"
    music_folder.mkdir()
    audio_path = music_folder / "song.wav"
    with wave.open(str(audio_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(100)
        audio.writeframes(b"\0\0" * 100)

    window.load_tracks(window._tracks_from_paths((audio_path,)))
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(music_folder),
    )

    window.open_folder()

    assert [Path(track.path).name for track in window._queue] == ["song.wav"]
    window.close()


def test_play_pause_uses_one_toggle_button(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))

    playback_buttons = [
        button
        for button in window.findChildren(IconButton)
        if button.label() in {"再生", "一時停止"}
    ]
    assert playback_buttons == [window.play_pause_button]
    assert backend.play_calls == 1
    assert window.status_label.text() == "再生中"
    assert window.play_pause_button.label() == "一時停止"

    window.play_pause_button.click()
    assert backend.pause_calls == 1
    assert window.status_label.text() == "一時停止"
    assert window.play_pause_button.label() == "再生"

    window.play()
    window.stop()
    assert backend.stop_calls == 1
    assert window.status_label.text() == "停止中"
    assert window.play_pause_button.label() == "再生"

    window.play_pause_button.click()
    assert backend.play_calls == 3
    assert window.status_label.text() == "再生中"
    assert window.play_pause_button.label() == "一時停止"

    window.close()


def test_selecting_file_then_pressing_play_starts_that_file(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, backend = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")

    window._set_file_tree_root(tmp_path)
    window.load_tracks((Track("track-001", str(first_path), "First"),))
    second_index = window.file_system_model.index(str(second_path))
    window.file_tree.setCurrentIndex(second_index)
    window.stop()

    window.play_pause_button.click()

    assert window._current_track is not None
    assert Path(window._current_track.path) == second_path
    assert backend.play_calls == 2
    window.close()


def test_double_clicking_existing_queued_file_starts_it(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, backend = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")

    window._set_file_tree_root(tmp_path)
    window.load_tracks(
        (
            Track("track-001", str(first_path), "First"),
            Track("track-002", str(second_path), "Second"),
        )
    )
    second_index = window.file_system_model.index(str(second_path))
    window._load_file_from_tree(second_index)

    assert window._queue_index == 1
    assert window._current_track is not None
    assert Path(window._current_track.path) == second_path
    assert backend.play_calls == 2
    window.close()


def test_repeated_double_clicks_follow_each_clicked_file(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, backend = make_window(qt_application)
    paths = tuple(tmp_path / f"track-{index}.wav" for index in range(1, 8))
    for path in paths:
        path.write_bytes(path.name.encode())

    window._set_file_tree_root(tmp_path)
    window.load_tracks(
        tuple(
            Track(f"track-{index}", str(path), path.stem)
            for index, path in enumerate(paths, start=1)
        )
    )

    try:
        for path in (paths[3], paths[4], paths[2]):
            index = window.file_system_model.index(str(path))
            window._load_file_from_tree(index)
            assert window._current_track is not None
            assert Path(window._current_track.path) == path

        assert backend.play_calls == 4
    finally:
        window.close()


def test_double_click_uses_clicked_index_even_with_stale_pending_path(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, backend = make_window(qt_application)
    first_path = tmp_path / "first.wav"
    second_path = tmp_path / "second.wav"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")

    window._set_file_tree_root(tmp_path)
    window.load_tracks(
        (
            Track("track-001", str(first_path), "First"),
            Track("track-002", str(second_path), "Second"),
        )
    )
    second_index = window.file_system_model.index(str(second_path))
    window._load_file_from_tree(second_index)

    assert window._current_track is not None
    assert Path(window._current_track.path) == second_path
    assert backend.play_calls == 2
    window.close()


def test_selecting_playlist_track_then_pressing_play_starts_that_track(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    track = Track("playlist-track-001", "playlist-song.mp3", "Playlist Song")
    playlist_service = window.playlist_view.playlist_service
    playlist_service.create("playlist-001", "Practice")
    playlist_service.add_track("playlist-001", track)
    window.playlist_view.refresh()
    window.playlist_view.track_list.selectRow(0)
    window.stop()

    window.play_pause_button.click()

    assert window._current_track == track
    assert backend.play_calls == 1
    window.close()


def test_double_clicking_playlist_track_starts_that_track(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    track = Track("playlist-track-001", "playlist-song.mp3", "Playlist Song")
    playlist_service = window.playlist_view.playlist_service
    playlist_service.create("playlist-001", "Practice")
    playlist_service.add_track("playlist-001", track)
    window.playlist_view.refresh()
    item = window.playlist_view.track_list.item(0, 0)
    assert item is not None

    window.playlist_view.track_list.itemDoubleClicked.emit(item)

    assert window._current_track == track
    assert backend.play_calls == 1
    playlist_item = window.playlist_view.playlist_list.item(0)
    assert playlist_item is not None
    assert playlist_item.background().color().name() == "#b8d8e8"
    assert item.background().color().name() == "#b8d8e8"

    window.load_tracks((Track("catalog-track-001", "catalog-song.mp3", "Catalog"),))
    assert playlist_item.background().style() == Qt.BrushStyle.NoBrush
    assert item.background().style() == Qt.BrushStyle.NoBrush
    window.close()


def test_transport_and_ab_buttons_share_one_row(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    control_buttons = (
        window.previous_button,
        window.play_pause_button,
        window.stop_button,
        window.next_button,
        window.set_a_button,
        window.set_b_button,
        window.loop_button,
        window.playback_mode_button,
    )
    assert len({button.width() for button in control_buttons}) == 1
    assert all(0 < button.height() <= 96 for button in control_buttons)
    assert len({button.geometry().top() for button in control_buttons}) == 1
    window.close()


def test_transport_buttons_spread_across_pane_width(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    control_buttons = (
        window.left_pane_button,
        window.previous_button,
        window.play_pause_button,
        window.stop_button,
        window.next_button,
        window.set_a_button,
        window.set_b_button,
        window.loop_button,
        window.playback_mode_button,
        window.practice_mode_button,
    )
    player = window.playback_mode_button.parentWidget()
    widths_by_window = {}
    for width in (1400, 1800):
        window.resize(width, window.height())
        qt_application.processEvents()
        content = player.rect()
        assert control_buttons[0].geometry().left() == content.left()
        assert control_buttons[-1].geometry().right() == content.right()
        assert len({button.width() for button in control_buttons}) == 1
        widths_by_window[width] = control_buttons[1].width()
    assert widths_by_window[1800] > widths_by_window[1400]
    window.close()


def test_open_external_paths_queues_audio_files_and_plays_first(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    window, _ = make_window(qt_application)
    first_path = tmp_path / "first.mp3"
    second_path = tmp_path / "second.wav"
    ignored_path = tmp_path / "notes.txt"
    for path in (first_path, second_path, ignored_path):
        path.write_bytes(b"")

    window.open_external_paths(
        [
            str(first_path),
            str(ignored_path),
            str(tmp_path / "missing.mp3"),
            str(second_path),
        ]
    )

    assert {Path(track.path).resolve() for track in window._queue} == {
        first_path.resolve(),
        second_path.resolve(),
    }
    assert window._current_track is not None
    assert Path(window._current_track.path).resolve() == first_path.resolve()
    window.close()


def test_open_external_paths_ignores_unsupported_and_missing_files(
    qt_application: QApplication,
    tmp_path: Path,
) -> None:
    window, _ = make_window(qt_application)

    window.open_external_paths(
        [str(tmp_path / "notes.txt"), str(tmp_path / "missing.mp3")]
    )

    assert window._queue == ()
    assert window._current_track is None
    window.close()


def test_playback_mode_button_cycles_through_three_modes(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)

    assert window._playback_mode is PlaybackMode.REPEAT_ALL
    assert "全曲ループ" in window.playback_mode_button.label()

    window.playback_mode_button.click()
    assert window._playback_mode is PlaybackMode.SHUFFLE
    assert "ランダム" in window.playback_mode_button.label()

    window.playback_mode_button.click()
    assert window._playback_mode is PlaybackMode.REPEAT_ONE
    assert "1曲ループ" in window.playback_mode_button.label()

    window.playback_mode_button.click()
    assert window._playback_mode is PlaybackMode.REPEAT_ALL
    window.close()


def test_repeat_one_restarts_current_track_at_end(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._playback_mode = PlaybackMode.REPEAT_ONE
    window._set_duration(120.0)
    backend.position_seconds = 120.0

    window._update_position()

    assert window._queue_index == 0
    assert backend.seek_calls == []
    assert backend.play_calls == 2
    window.close()


def test_repeat_one_reloads_track_when_end_seek_fails(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._playback_mode = PlaybackMode.REPEAT_ONE
    window._set_duration(120.0)
    backend.position_seconds = 120.0
    backend.fail_seek = True

    window._update_position()

    assert window._queue_index == 0
    assert backend.seek_calls == []
    assert backend.play_calls == 2
    window.close()


def test_repeat_all_wraps_to_first_track_at_end(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    tracks = (
        Track("track-001", "first.mp3", "First"),
        Track("track-002", "second.mp3", "Second"),
    )
    window.load_tracks(tracks, index=1)
    window._playback_mode = PlaybackMode.REPEAT_ALL
    window._set_duration(120.0)
    backend.position_seconds = 120.0

    window._update_position()

    assert window._queue_index == 0
    assert window._current_track == tracks[0]
    window.close()


def test_shuffle_advances_to_a_different_track(
    qt_application: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, _ = make_window(qt_application)
    tracks = (
        Track("track-001", "first.mp3", "First"),
        Track("track-002", "second.mp3", "Second"),
    )
    window.load_tracks(tracks)
    window._playback_mode = PlaybackMode.SHUFFLE
    monkeypatch.setattr(
        "ore_music_player.ui.main_window.random.choice",
        lambda choices: choices[0],
    )

    window._advance_track(automatic=True)

    assert window._queue_index == 1
    window.close()


def test_loaded_tracks_keep_current_index_when_navigating(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    tracks = (
        Track("track-001", "first.mp3", "First song"),
        Track("track-002", "second.mp3", "Second song"),
    )

    window.load_tracks(tracks, index=1)

    assert window._queue_index == 1

    window.previous_track()
    assert window._queue_index == 0
    window.next_track()
    assert window._queue_index == 1

    window.close()


def test_previous_button_restarts_track_after_two_seconds(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    tracks = (
        Track("track-001", "first.mp3", "First song"),
        Track("track-002", "second.mp3", "Second song"),
    )
    window.load_tracks(tracks, index=1)
    backend.position_seconds = 5.0

    window.previous_track()

    assert window._queue_index == 1
    assert backend.position_seconds == 0.0
    window.close()


def test_previous_button_goes_to_previous_track_within_two_seconds(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    tracks = (
        Track("track-001", "first.mp3", "First song"),
        Track("track-002", "second.mp3", "Second song"),
    )
    window.load_tracks(tracks, index=1)
    backend.position_seconds = 1.5

    window.previous_track()

    assert window._queue_index == 0
    window.close()


def test_ab_buttons_show_positions_and_toggle_loop_button(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._set_duration(120.0)

    assert window.set_a_button.label() == "A設定"
    assert window.set_b_button.label() == "B設定"
    assert window.loop_button.label() == "A/Bループ開始"
    assert not window.loop_button.isEnabled()

    backend.position_seconds = 12.4
    window.set_a()
    assert window.set_a_button.label() == "A設定 0:12"
    assert window.set_a_button.caption() == "0:12"
    assert window.position_slider._a_marker_seconds == 12.4
    assert window.position_slider._b_marker_seconds is None
    assert not window.loop_button.isEnabled()

    backend.position_seconds = 65.9
    window.set_b()
    assert window.set_b_button.label() == "B設定 1:05"
    assert window.set_b_button.caption() == "1:05"
    assert window.position_slider._b_marker_seconds == 65.9
    assert window.loop_button.isEnabled()

    window.loop_button.click()
    assert window.playback_service.state.loop_enabled
    assert window.loop_button.label() == "A/B解除"
    assert backend.loop_calls[-1] == (12.4, 65.9)

    window.loop_button.click()
    assert not window.playback_service.state.loop_enabled
    assert window.loop_button.label() == "A/Bループ開始"
    assert window.set_a_button.label() == "A設定"
    assert window.set_a_button.caption() == ""
    assert window.set_b_button.label() == "B設定"
    assert window.set_b_button.caption() == ""
    assert not window.loop_button.isEnabled()
    assert window.position_slider._a_marker_seconds is None
    assert window.position_slider._b_marker_seconds is None
    assert backend.loop_calls[-1] == (None, None)

    window.close()


def test_ab_shortcuts_set_points_and_toggle_loop(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._set_duration(120.0)
    shortcuts = {
        shortcut.key().toString(): shortcut
        for shortcut in window._shortcuts
    }

    backend.position_seconds = 12.0
    shortcuts["A"].activated.emit()
    backend.position_seconds = 60.0
    shortcuts["B"].activated.emit()
    shortcuts["S"].activated.emit()

    state = window.playback_service.state
    assert state.a_point_seconds == 12.0
    assert state.b_point_seconds == 60.0
    assert state.loop_enabled
    assert backend.loop_calls[-1] == (12.0, 60.0)

    window.close()


def test_speed_slider_starts_at_default_speed(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)

    assert window.speed_slider.minimum() == 0
    assert window.speed_slider.maximum() == 20
    assert window.speed_slider.value() == 10
    assert window.speed_current_label.text() == "1.00x"

    window.close()


def test_speed_slider_updates_current_speed_and_backend(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)

    window.speed_slider.setValue(0)
    assert window.speed_current_label.text() == "0.50x"
    assert backend.speed_calls[-1] == 0.5

    window.speed_slider.setValue(20)
    assert window.speed_current_label.text() == "1.50x"
    assert backend.speed_calls[-1] == 1.5

    window.close()


def _icon_button_by_tip(window: MainWindow, tip: str) -> IconButton:
    return next(
        button
        for button in window.findChildren(IconButton)
        if button.toolTip() == tip
    )


def test_step_buttons_adjust_speed_and_volume(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)

    _icon_button_by_tip(window, "再生速度を上げる").click()
    assert window.speed_slider.value() == 11
    assert window.speed_current_label.text() == "1.05x"
    assert backend.speed_calls[-1] == pytest.approx(1.05)

    _icon_button_by_tip(window, "再生速度を下げる").click()
    _icon_button_by_tip(window, "再生速度を下げる").click()
    assert window.speed_slider.value() == 9
    assert backend.speed_calls[-1] == pytest.approx(0.95)

    window.volume_slider.setValue(98)
    _icon_button_by_tip(window, "音量を上げる").click()
    assert window.volume_slider.value() == 100
    assert backend.volume_calls[-1] == 100.0

    _icon_button_by_tip(window, "音量を下げる").click()
    assert window.volume_slider.value() == 95
    assert window.volume_value_label.text() == "95"
    assert backend.volume_calls[-1] == 95.0

    window.close()


def test_speed_reset_button_returns_to_default_speed(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.speed_slider.setValue(16)
    assert window.speed_current_label.text() == "1.30x"

    _icon_button_by_tip(window, "再生速度を1.00xに戻す").click()

    assert window.speed_slider.value() == 10
    assert window.speed_current_label.text() == "1.00x"
    assert backend.speed_calls[-1] == pytest.approx(1.0)
    window.close()


def test_mute_button_silences_backend_and_keeps_slider_value(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.volume_slider.setValue(70)
    mute_button = _icon_button_by_tip(window, "ミュート")

    mute_button.click()

    assert backend.volume_calls[-1] == 0.0
    assert window.volume_slider.value() == 70
    assert window.volume_value_label.text() == "70"
    assert _icon_button_by_tip(window, "ミュート解除") is mute_button

    mute_button.click()

    assert backend.volume_calls[-1] == 70.0
    assert _icon_button_by_tip(window, "ミュート") is mute_button
    window.close()


def test_moving_volume_slider_while_muted_unmutes(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.volume_slider.setValue(70)
    mute_button = _icon_button_by_tip(window, "ミュート")
    mute_button.click()
    assert backend.volume_calls[-1] == 0.0

    window.volume_slider.setValue(50)

    assert backend.volume_calls[-1] == 50.0
    assert _icon_button_by_tip(window, "ミュート") is mute_button
    window.close()


def test_step_buttons_scale_in_practice_mode(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()
    control_tips = [
        "再生速度を下げる",
        "再生速度を上げる",
        "再生速度を1.00xに戻す",
        "ミュート",
        "音量を下げる",
        "音量を上げる",
    ]
    normal_size = _icon_button_by_tip(window, control_tips[0]).width()

    window.set_practice_mode(True)
    qt_application.processEvents()
    for tip in control_tips:
        assert _icon_button_by_tip(window, tip).width() == PRACTICE_STEP_BUTTON_SIZE

    window.set_practice_mode(False)
    qt_application.processEvents()
    for tip in control_tips:
        assert _icon_button_by_tip(window, tip).width() == normal_size

    window.close()


def test_practice_mode_controls_scale_with_window_size(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()
    window.set_practice_mode(True)
    qt_application.processEvents()
    entry_size = window.size()
    entry_button_width = window.previous_button.width()
    assert window.minimumSize().width() == entry_size.width()

    window.resize(entry_size.width() * 2, entry_size.height())
    qt_application.processEvents()
    assert window.previous_button.width() > entry_button_width

    window.resize(entry_size.width(), entry_size.height() + 200)
    qt_application.processEvents()
    assert window.height() == window.minimumSizeHint().height()
    assert window.minimumHeight() == window.maximumHeight()

    window.set_practice_mode(False)
    qt_application.processEvents()
    assert window.minimumSize() == QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
    assert window.maximumHeight() > window.height()

    window.close()


def test_normal_window_has_minimum_size_floor(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()
    assert window.minimumSize() == QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

    window.resize(MIN_WINDOW_WIDTH // 2, MIN_WINDOW_HEIGHT // 2)
    qt_application.processEvents()
    assert window.size() == QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

    window.set_practice_mode(True)
    qt_application.processEvents()
    assert window.minimumSize().width() < MIN_WINDOW_WIDTH

    window.set_practice_mode(False)
    qt_application.processEvents()
    assert window.minimumSize() == QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
    assert window.width() >= MIN_WINDOW_WIDTH
    assert window.height() >= MIN_WINDOW_HEIGHT

    window.close()


def test_volume_slider_is_small_and_updates_backend(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    assert window.volume_slider.value() == 100
    assert window.volume_slider.width() > 0
    assert window.volume_value_label.text() == "100"
    assert window.volume_slider.height() == window.speed_slider.height()
    assert window.volume_slider.minimumHeight() == window.speed_slider.minimumHeight()
    assert window.volume_slider.styleSheet() == window.speed_slider.styleSheet()
    window.volume_slider.setValue(42)

    assert backend.volume_calls[-1] == 42.0
    assert window.volume_value_label.text() == "42"
    window.close()


def test_volume_setting_is_saved_and_restored(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.volume_slider.setValue(42)
        window._save_left_pane_settings()
    finally:
        window.close()

    restored_window, _ = make_window(qt_application)
    try:
        assert restored_window.volume_slider.value() == 42
        assert restored_window.playback_service.state.volume == 42
    finally:
        settings = restored_window._settings
        restored_window.close()
        settings.clear()
        settings.sync()


def test_keyboard_seek_moves_by_five_seconds(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._duration_seconds = 60.0
    backend.position_seconds = 10.0

    window.seek_forward()
    window.seek_backward()

    assert backend.seek_calls[-2:] == [13.0, 10.0]
    window.close()


def test_seek_buttons_move_three_seconds(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window._duration_seconds = 60.0
    backend.position_seconds = 10.0

    buttons = {button.toolTip(): button for button in window.findChildren(IconButton)}
    buttons["3秒進む"].click()
    buttons["3秒戻る"].click()

    assert backend.seek_calls[-2:] == [13.0, 10.0]
    window.close()


def test_position_slider_seeks_only_when_released(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window.position_slider.setRange(0, 120_000)

    assert window.position_slider.hasTracking()

    window._start_seeking()
    window.position_slider.setSliderPosition(60_000)
    window._preview_seek(window.position_slider.sliderPosition())

    assert backend.seek_calls == []
    assert window.position_label.text() == "1:00"

    window._finish_seeking()

    assert backend.seek_calls == [60.0]
    assert backend.play_calls == 2
    assert window.position_label.text() == "1:00"

    window.close()


def test_position_slider_ignores_transient_backend_seek_error(
    qt_application: QApplication,
) -> None:
    window, backend = make_window(qt_application)
    window.load_tracks((Track("track-001", "song.mp3", "Song"),))
    window.position_slider.setRange(0, 120_000)
    window._start_seeking()
    window.position_slider.setSliderPosition(60_000)
    backend.fail_seek = True

    window._finish_seeking()

    assert window.playback_service.state.position_seconds == 0.0
    window.close()


def test_seek_and_speed_sliders_share_width_and_thickness(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    assert window.speed_slider.width() == window.volume_slider.width()
    assert window.right_splitter.sizes()[0] <= 350
    assert (
        window.position_slider.minimumHeight()
        == window.speed_slider.minimumHeight()
    )
    assert "height: 18px" in window.position_slider.styleSheet()
    assert "height: 18px" in window.speed_slider.styleSheet()

    window.close()


def test_speed_and_volume_boxes_align_to_playback_position_both_edges(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    pos_geometry = window.position_slider.parentWidget().geometry()
    assert window.speed_box.geometry().left() == pos_geometry.left()
    assert window.volume_box.geometry().right() == pos_geometry.right()

    window.close()


def test_speed_and_volume_boxes_meet_at_center_with_equal_sliders(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    speed_geometry = window.speed_box.geometry()
    volume_geometry = window.volume_box.geometry()
    assert 0 <= volume_geometry.left() - speed_geometry.right() <= 10
    assert abs(speed_geometry.width() - volume_geometry.width()) <= 2
    assert abs(window.speed_slider.width() - window.volume_slider.width()) <= 2

    window.close()


def test_transport_buttons_fit_inside_pane_when_window_is_narrow(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        window._settings.clear()
        window.show()
        window.resize(700, 700)
        qt_application.processEvents()

        pane = window.right_splitter.widget(0)
        transport_buttons = [
            button
            for button in window.findChildren(IconButton)
            if button.objectName() == "transportButton"
        ]
        assert transport_buttons
        assert sum(button.width() for button in transport_buttons) <= (
            pane.contentsRect().width()
        )
        for button in transport_buttons:
            left = button.mapTo(pane, button.rect().topLeft()).x()
            right = button.mapTo(pane, button.rect().topRight()).x()
            assert left >= 0
            assert right <= pane.width()
    finally:
        window._settings.clear()
        window.close()


def test_playlist_starts_immediately_below_speed_slider(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    window.show()
    qt_application.processEvents()

    playlist_view = window.right_splitter.widget(1)
    assert playlist_view is not None
    player_height = window.right_splitter.sizes()[0]
    assert playlist_view.geometry().top() <= player_height + 10

    window.close()


def test_slider_renders_a_thick_track(
    qt_application: QApplication,
) -> None:
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(25)
    MainWindow._configure_slider(slider)
    slider.resize(240, 44)
    slider.show()
    qt_application.processEvents()

    image = slider.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
    background = image.pixelColor(20, 0)
    painted_rows = [
        row
        for row in range(image.height())
        if image.pixelColor(20, row) != background
    ]

    assert painted_rows
    assert max(painted_rows) - min(painted_rows) + 1 >= SLIDER_GROOVE_HEIGHT

    slider.close()


def test_registered_folder_roots_keep_nested_folder_and_parent(
    qt_application: QApplication,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)
    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()

    parent_folder = tmp_path / "05_MUSIC"
    nested_folder = parent_folder / "band" / "OT"

    nested_folder.mkdir(parents=True)

    window._registered_folders.update(
        {
            parent_folder,
            nested_folder,
        }
    )

    window.file_system_model.set_root_paths(
        window._registered_folders
    )

    assert window.file_system_model._root_paths == (parent_folder,)

    assert parent_folder in window._registered_folders
    assert nested_folder in window._registered_folders

    window.close()

def test_open_parent_folder_keeps_child_folder_registration(
    qt_application: QApplication,
    monkeypatch,
    tmp_path,
) -> None:
    window, _ = make_window(qt_application)

    window._settings.clear()
    window._registered_paths.clear()
    window._registered_folders.clear()
    window._queue = ()

    parent_folder = tmp_path / "music"
    child_folder = parent_folder / "band"

    parent_folder.mkdir()
    child_folder.mkdir()

    child_audio = child_folder / "practice.wav"
    parent_audio = parent_folder / "other.wav"

    child_audio.write_bytes(b"child")
    parent_audio.write_bytes(b"parent")

    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(child_folder),
    )
    window.open_folder()

    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args: str(parent_folder),
    )
    window.open_folder()

    assert child_folder in window._registered_folders
    assert parent_folder in window._registered_folders

    assert child_audio in {
        Path(track.path)
        for track in window._queue
    }

    assert parent_audio in {
        Path(track.path)
        for track in window._queue
    }

    window.close()


def test_version_info_is_available_in_help_menu(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        help_menu_action = next(
            action for action in window.menuBar().actions() if action.text() == "ヘルプ"
        )
        help_menu = help_menu_action.menu()
        assert help_menu is not None
        assert [action.text() for action in help_menu.actions()] == ["バージョン情報"]

        with patch("ore_music_player.ui.main_window.QMessageBox.information") as information:
            window.show_version_info()

        information.assert_called_once()
        assert f"v{__version__}" in information.call_args.args[2]
    finally:
        window.close()


def test_tree_delete_and_stem_volume_use_icon_buttons(
    qt_application: QApplication,
) -> None:
    window, _ = make_window(qt_application)
    try:
        assert isinstance(window.delete_file_button, IconButton)
        assert window.delete_file_button.art() == "delete"
        assert window.delete_file_button.caption() == "削除"
        assert window.delete_file_button.isEnabled() is False

        assert isinstance(window._stem_volume_button, IconButton)
        assert window._stem_volume_button.art() == "stem_volume"
        assert window._stem_volume_button.caption() == ""
    finally:
        window.close()
