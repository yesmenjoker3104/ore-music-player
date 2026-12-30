from __future__ import annotations

import json
import random
import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from enum import StrEnum
from math import isfinite
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import (
	QAbstractProxyModel,
	QByteArray,
	QCoreApplication,
	QDir,
	QEvent,
	QItemSelectionModel,
	QModelIndex,
	QPointF,
	QRectF,
	QSize,
	Qt,
	QThread,
	QTimer,
	Signal,
)
from PySide6.QtGui import (
	QAction,
	QColor,
	QIcon,
	QKeySequence,
	QPainter,
	QPen,
	QPixmap,
	QPolygonF,
	QShortcut,
)
from PySide6.QtWidgets import (
	QAbstractItemView,
	QComboBox,
	QDialog,
	QFileDialog,
	QFileSystemModel,
	QGroupBox,
	QHBoxLayout,
	QInputDialog,
	QLabel,
	QLineEdit,
	QMainWindow,
	QMenu,
	QMessageBox,
	QProgressDialog,
	QSizePolicy,
	QSlider,
	QSplitter,
	QStyle,
	QStyleOptionSlider,
	QTreeView,
	QVBoxLayout,
	QWidget,
)

from ore_music_player.application.cd_rip_service import (
	DEFAULT_BITRATE_KBPS,
	CdDisc,
	CdRipService,
	RipRequest,
)
from ore_music_player.application.playback_service import PlaybackService
from ore_music_player.application.playlist_service import PlaylistService
from ore_music_player.application.ports import PlaybackBackendError
from ore_music_player.application.separation_service import SeparationService
from ore_music_player.domain.models import (
	DEFAULT_PLAYBACK_SPEED,
	MAX_PLAYBACK_SPEED,
	MIN_PLAYBACK_SPEED,
	PLAYBACK_SPEED_STEP,
	Track,
)
from ore_music_player.infrastructure.audio.metadata import (
	read_cover_image,
	read_duration_seconds,
)
from ore_music_player.infrastructure.audio.stem_playback_backend import (
	StemPlaybackBackend,
)
from ore_music_player.infrastructure.settings import load_settings
from ore_music_player.infrastructure.update_service import (
	ReleaseInfo,
	download_release,
	fetch_latest_release,
	make_update_workspace,
	prepare_update,
	start_update_process,
	update_script_path,
)
from ore_music_player.ui.acoustid_settings_dialog import AcoustIdSettingsDialog
from ore_music_player.ui.cd_rip_dialog import CdRipDialog
from ore_music_player.ui.cd_rip_worker import (
	CdMetadataWorker,
	CdPresenceWorker,
	CdReadWorker,
	CdRipWorker,
)
from ore_music_player.ui.cover_art_label import CoverArtLabel
from ore_music_player.ui.icon_button import IconButton
from ore_music_player.ui.playlist_view import (
	PlaylistActionBar,
	PlaylistTrackSelection,
	PlaylistView,
)
from ore_music_player.ui.separation_worker import EnvSetupWorker, SeparationWorker
from ore_music_player.ui.track_details_dialog import TrackDetailsDialog
from ore_music_player.ui.utils import format_duration
from ore_music_player.version import __version__

PRACTICE_MODE_SCALE = 0.5
PRACTICE_STEP_BUTTON_SIZE = 36
STEM_VOLUME_BUTTON_SIZE = 72
PRACTICE_STEM_VOLUME_BUTTON_SIZE = 56
BASE_WINDOW_WIDTH = 1209
BASE_WINDOW_HEIGHT = 770
MIN_WINDOW_SCALE = 0.75
MIN_WINDOW_WIDTH = round(BASE_WINDOW_WIDTH * MIN_WINDOW_SCALE)
MIN_WINDOW_HEIGHT = round(BASE_WINDOW_HEIGHT * MIN_WINDOW_SCALE)
MAX_WINDOW_SCALE = 1.25
MIN_TRANSPORT_SCALE = 0.4
TILE_GRID_SPACING = 4
SLIDER_MINIMUM_WIDTH = 60
SUPPORTED_AUDIO_SUFFIXES = (".mp3", ".wav", ".flac", ".m4a", ".ogg")
SUPPORTED_AUDIO_NAME_FILTERS = [f"*{suffix}" for suffix in SUPPORTED_AUDIO_SUFFIXES]
SEEK_SCALE = 1000
SEEK_STEP_SECONDS = 3.0
PREVIOUS_TRACK_RESTART_SECONDS = 2.0
SLIDER_GROOVE_HEIGHT = 18
SLIDER_HANDLE_SIZE = 28
SLIDER_MINIMUM_HEIGHT = 44
STEP_BUTTON_SIZE = 44
VALUE_BADGE_WIDTH = 80
VOLUME_STEP = 5


def _value_badge_style(scale: float) -> str:
	radius = round(8 * scale)
	font_size = round(16 * scale)
	border_width = max(1, round(2 * scale))
	horizontal_padding = round(6 * scale)
	return f"""
	QLabel#valueBadge {{
		color: #ffb020;
		background: #201a14;
		border: {border_width}px solid #c86a1e;
		border-radius: {radius}px;
		font-size: {font_size}px;
		font-weight: bold;
		padding: {round(2 * scale)}px {horizontal_padding}px;
	}}
	"""


def _style_value_badge(label: QLabel, scale: float) -> None:
	label.setMinimumWidth(round(VALUE_BADGE_WIDTH * scale))
	label.setAlignment(Qt.AlignmentFlag.AlignCenter)
	label.setStyleSheet(_value_badge_style(scale))


def _slider_style(scale: float) -> str:
	def px(value: float) -> int:
		return round(value * scale)

	return f"""
QSlider {{
	min-height: {px(SLIDER_MINIMUM_HEIGHT)}px;
}}
QSlider::groove:horizontal {{
	height: {px(SLIDER_GROOVE_HEIGHT)}px;
	background: #d7dde5;
	border: 1px solid #9aa4b2;
	border-radius: {px(9)}px;
}}
QSlider::sub-page:horizontal {{
	background: #2f6fed;
	border-radius: {px(9)}px;
}}
QSlider::add-page:horizontal {{
	background: #d7dde5;
	border-radius: {px(9)}px;
}}
QSlider::handle:horizontal {{
	width: {px(SLIDER_HANDLE_SIZE)}px;
	height: {px(SLIDER_HANDLE_SIZE)}px;
	margin: {px(-5)}px 0;
	background: #ffffff;
	border: 2px solid #2f6fed;
	border-radius: {px(14)}px;
}}
QSlider::groove:horizontal:disabled {{
	background: #e5e7eb;
	border-color: #c5cad3;
}}
QSlider::sub-page:horizontal:disabled {{
	background: #c5cad3;
}}
QSlider::handle:horizontal:disabled {{
	background: #f3f4f6;
	border-color: #aeb5c0;
}}
"""


def _accent_slider_style(scale: float) -> str:
	def px(value: float) -> int:
		return round(value * scale)

	return f"""
QSlider {{
	min-height: {px(SLIDER_MINIMUM_HEIGHT)}px;
}}
QSlider::groove:horizontal {{
	height: {px(SLIDER_GROOVE_HEIGHT)}px;
	background: #201a14;
	border: 1px solid #c86a1e;
	border-radius: {px(9)}px;
}}
QSlider::sub-page:horizontal {{
	background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #c86a1e, stop:1 #ffb020);
	border-radius: {px(9)}px;
}}
QSlider::add-page:horizontal {{
	background: #201a14;
	border-radius: {px(9)}px;
}}
QSlider::handle:horizontal {{
	width: {px(SLIDER_HANDLE_SIZE)}px;
	height: {px(SLIDER_HANDLE_SIZE)}px;
	margin: {px(-5)}px 0;
	background: #ffb020;
	border: 2px solid #ffe9a0;
	border-radius: {px(14)}px;
}}
"""


class PlaybackMode(StrEnum):
	REPEAT_ALL = "repeat_all"
	SHUFFLE = "shuffle"
	REPEAT_ONE = "repeat_one"


class PositionSlider(QSlider):
	def __init__(self) -> None:
		super().__init__(Qt.Orientation.Horizontal)
		self._a_marker_seconds: float | None = None
		self._b_marker_seconds: float | None = None
		self._marker_duration_seconds = 0.0

	def set_markers(
		self,
		a_seconds: float | None,
		b_seconds: float | None,
		duration_seconds: float,
	) -> None:
		self._a_marker_seconds = a_seconds
		self._b_marker_seconds = b_seconds
		self._marker_duration_seconds = max(0.0, duration_seconds)
		self.update()

	def paintEvent(self, event) -> None:
		super().paintEvent(event)
		if self._marker_duration_seconds <= 0:
			return

		option = QStyleOptionSlider()
		self.initStyleOption(option)
		groove = self.style().subControlRect(
			QStyle.ComplexControl.CC_Slider,
			option,
			QStyle.SubControl.SC_SliderGroove,
			self,
		)
		painter = QPainter(self)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		markers = (
			("A", self._a_marker_seconds, QColor("#1f8a70")),
			("B", self._b_marker_seconds, QColor("#d1495b")),
		)

		for label, seconds, color in markers:
			if seconds is None or not 0 <= seconds <= self._marker_duration_seconds:
				continue
			x = groove.left() + groove.width() * (
				seconds / self._marker_duration_seconds
			)
			painter.setPen(QPen(color, 2))
			painter.drawLine(
				QPointF(x, groove.top() - 3),
				QPointF(x, groove.bottom() + 3),
			)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(color)
			painter.drawPolygon(
				QPolygonF(
					[
						QPointF(x - 5, groove.top() - 5),
						QPointF(x + 5, groove.top() - 5),
						QPointF(x, groove.top()),
					]
				)
			)
			painter.setPen(color)
			painter.drawText(
				QRectF(x - 10, 0, 20, groove.top() - 5),
				Qt.AlignmentFlag.AlignCenter,
				label,
			)

		painter.end()


class AudioFileSystemModel(QFileSystemModel):
	duration_loaded = Signal(str, object)

	def __init__(
		self,
		parent: QWidget | None = None,
		duration_cache: dict[str, float | None] | None = None,
	) -> None:
		super().__init__(parent)
		self._duration_cache = dict(duration_cache or {})

	def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
		return 2

	def headerData(
		self,
		section: int,
		orientation: Qt.Orientation,
		role: int = Qt.ItemDataRole.DisplayRole,
	):
		if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
			return ("ファイル名", "再生時間")[section]
		return super().headerData(section, orientation, role)

	def data(
		self,
		index: QModelIndex,
		role: int = Qt.ItemDataRole.DisplayRole,
	):
		if index.column() == 1 and role == Qt.ItemDataRole.DisplayRole:
			if self.isDir(index):
				return ""
			path = str(Path(self.filePath(index)).absolute())
			if path not in self._duration_cache:
				duration = read_duration_seconds(path)
				self._duration_cache[path] = duration
				self.duration_loaded.emit(path, duration)
			return format_duration(self._duration_cache.get(path))
		return super().data(index, role)

	def set_duration(self, path: str, duration: float | None) -> None:
		normalized_path = str(Path(path).absolute())
		self._duration_cache[normalized_path] = duration
		self.duration_loaded.emit(normalized_path, duration)
		index = self.index(path)
		if index.isValid():
			duration_index = index.siblingAtColumn(1)
			self.dataChanged.emit(
				duration_index,
				duration_index,
				[Qt.ItemDataRole.DisplayRole],
			)


class FileTreeView(QTreeView):
	paths_dropped = Signal(object)

	def __init__(self) -> None:
		super().__init__()
		self.setAcceptDrops(True)

	def dragEnterEvent(self, event) -> None:
		if _accept_local_file_drag(event):
			return
		super().dragEnterEvent(event)

	def dragMoveEvent(self, event) -> None:
		if _accept_local_file_drag(event):
			return
		super().dragMoveEvent(event)

	def dropEvent(self, event) -> None:
		paths = _local_file_drop_paths(event)
		if paths:
			self.paths_dropped.emit(paths)
			event.acceptProposedAction()
			return
		super().dropEvent(event)


def _accept_local_file_drag(event) -> bool:
	mime_data = event.mimeData()
	paths = _local_file_drop_paths(event)
	if not mime_data.hasUrls() or not paths:
		return False
	event.acceptProposedAction()
	return True


def _local_file_drop_paths(event) -> list[Path]:
	mime_data = event.mimeData()
	if not mime_data.hasUrls():
		return []
	return [
		Path(url.toLocalFile())
		for url in mime_data.urls()
		if url.isLocalFile()
	]


class RegisteredFoldersModel(QAbstractProxyModel):
	def __init__(self, source_model: AudioFileSystemModel, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setSourceModel(source_model)
		self._root_paths: tuple[Path, ...] = ()
		self._path_ids: dict[str, int] = {}
		self._id_paths: dict[int, str] = {}
		self._next_path_id = 1
		self._playing_path: str | None = None
		source_model.rowsInserted.connect(
			lambda *_args: self.layoutChanged.emit()
		)
		source_model.rowsRemoved.connect(
			lambda *_args: self.layoutChanged.emit()
		)
		source_model.layoutChanged.connect(
			lambda *_args: self.layoutChanged.emit()
		)

	def set_root_paths(self, paths: set[Path]) -> None:
		self.beginResetModel()

		normalized_paths = {Path(path).absolute() for path in paths}

		self._root_paths = tuple(
			sorted(
				(
					path
					for path in normalized_paths
					if not any(
						path != other and other in path.parents
						for other in normalized_paths
					)
				),
				key=lambda path: str(path).casefold(),
			)
		)
		self._path_ids.clear()
		self._id_paths.clear()
		self._next_path_id = 1
		self.endResetModel()

	def _create_path_index(
		self,
		row: int,
		column: int,
		path: str,
		source_index: QModelIndex,
	) -> QModelIndex:
		path = str(Path(path).absolute())
		path_id = self._path_ids.get(path)
		if path_id is None:
			path_id = self._next_path_id
			self._next_path_id += 1
			self._path_ids[path] = path_id
			self._id_paths[path_id] = path
		return self.createIndex(row, column, path_id)

	def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
		return self.sourceModel().columnCount()

	def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
		if not parent.isValid():
			return len(self._root_paths)
		return self.sourceModel().rowCount(self.mapToSource(parent))

	def index(self, row, column=None, parent=QModelIndex()) -> QModelIndex:
		if isinstance(row, (str, Path)) and column is None:
			return self.index_for_path(row)
		if column is None:
			return QModelIndex()
		if row < 0 or column < 0:
			return QModelIndex()
		if not parent.isValid():
			if row >= len(self._root_paths):
				return QModelIndex()
			source_index = self.sourceModel().index(str(self._root_paths[row]))
		else:
			source_parent = self.mapToSource(parent)
			source_index = self.sourceModel().index(row, column, source_parent)
		if not source_index.isValid():
			return QModelIndex()
		return self._create_path_index(
			row,
			column,
			self.sourceModel().filePath(source_index),
			source_index,
		)

	def parent(self, child: QModelIndex) -> QModelIndex:
		if not child.isValid():
			return QModelIndex()
		source_index = self.mapToSource(child)
		source_parent = self.sourceModel().parent(source_index)
		if not source_parent.isValid():
			return QModelIndex()
		return self.mapFromSource(source_parent)

	def mapToSource(self, proxy_index: QModelIndex) -> QModelIndex:
		if not proxy_index.isValid():
			return QModelIndex()
		path = self._id_paths.get(proxy_index.internalId())
		if path is None:
			return QModelIndex()
		source_index = self.sourceModel().index(path)
		return source_index.siblingAtColumn(proxy_index.column())

	def mapFromSource(self, source_index: QModelIndex) -> QModelIndex:
		if not source_index.isValid():
			return QModelIndex()
		item_path = Path(self.sourceModel().filePath(source_index)).absolute()
		root = next(
			(
				root_path
				for root_path in self._root_paths
				if root_path == item_path or root_path in item_path.parents
			),
			None,
		)
		if root is None:
			return QModelIndex()
		if item_path == root:
			return self._create_path_index(
				self._root_paths.index(root),
				source_index.column(),
				str(item_path),
				source_index,
			)
		return self._create_path_index(
			source_index.row(),
			source_index.column(),
			str(item_path),
			source_index,
		)

	def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
		if role == Qt.ItemDataRole.BackgroundRole:
			path = self.filePath(index)
			if self._playing_path and Path(path).absolute() == Path(
				self._playing_path
			).absolute():
				return QColor("#b8d8e8")
		if role == Qt.ItemDataRole.ForegroundRole:
			path = self.filePath(index)
			if self._playing_path and Path(path).absolute() == Path(
				self._playing_path
			).absolute():
				return QColor("#102a43")
		return self.sourceModel().data(self.mapToSource(index), role)

	def set_playing_path(self, path: str | Path | None) -> None:
		previous_path = self._playing_path
		self._playing_path = str(Path(path).absolute()) if path else None
		for changed_path in (previous_path, self._playing_path):
			if not changed_path:
				continue
			index = self.index_for_path(changed_path)
			if index.isValid():
				self.dataChanged.emit(
					index,
					index.siblingAtColumn(self.columnCount() - 1),
					[Qt.ItemDataRole.BackgroundRole],
				)

	def flags(self, index: QModelIndex):
		return self.sourceModel().flags(self.mapToSource(index))

	def headerData(
		self,
		section: int,
		orientation: Qt.Orientation,
		role: int = Qt.ItemDataRole.DisplayRole,
	):
		return self.sourceModel().headerData(section, orientation, role)

	def filePath(self, index: QModelIndex) -> str:
		return self.sourceModel().filePath(self.mapToSource(index))

	def fileName(self, index: QModelIndex) -> str:
		return self.sourceModel().fileName(self.mapToSource(index))

	def mimeData(self, indexes: list[QModelIndex]):
		source_indexes = [
			self.mapToSource(index)
			for index in indexes
			if index.isValid() and index.column() == 0
		]
		return self.sourceModel().mimeData(source_indexes)

	def isDir(self, index: QModelIndex) -> bool:
		return self.sourceModel().isDir(self.mapToSource(index))

	def index_for_path(self, path: str | Path) -> QModelIndex:
		return self.mapFromSource(self.sourceModel().index(str(path)))

	def set_duration(self, path: str, duration: float | None) -> None:
		self.sourceModel().set_duration(path, duration)

	def setRootPath(self, path: str) -> QModelIndex:
		return self.sourceModel().setRootPath(path)

	def rootPath(self) -> str:
		return self.sourceModel().rootPath()


class UpdateWorker(QThread):
	no_update = Signal()
	update_ready = Signal(object)
	failed = Signal(str)

	def run(self) -> None:
		workspace: Path | None = None
		try:
			release = fetch_latest_release()
			if release is None:
				self.no_update.emit()
				return
			workspace = make_update_workspace()
			archive_path = download_release(
				release,
				workspace / "update.zip",
			)
			staged_application = prepare_update(
				archive_path,
				workspace / "staged",
			)
			self.update_ready.emit((release, staged_application))
		except Exception as error:
			if workspace is not None:
				shutil.rmtree(workspace, ignore_errors=True)
			self.failed.emit(str(error))


class StemVolumeDialog(QDialog):
	_STEM_LABELS: dict[str, str] = {
		"vocals": "ボーカル",
		"drums": "ドラム",
		"bass": "ベース",
		"guitar": "ギター",
		"piano": "ピアノ",
		"other": "その他",
	}

	def __init__(self, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setWindowTitle("ステム音量")
		self.setWindowFlags(
			Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint
		)
		self._sliders: dict[str, QSlider] = {}
		layout = QHBoxLayout(self)
		layout.setSpacing(12)
		layout.setContentsMargins(12, 12, 12, 12)
		for stem, label_text in self._STEM_LABELS.items():
			col = QVBoxLayout()
			col.setSpacing(4)
			slider = QSlider(Qt.Orientation.Vertical)
			slider.setRange(0, 100)
			slider.setValue(100)
			slider.setFixedHeight(100)
			self._sliders[stem] = slider
			col.addWidget(slider, alignment=Qt.AlignmentFlag.AlignHCenter)
			col.addWidget(QLabel(label_text), alignment=Qt.AlignmentFlag.AlignHCenter)
			layout.addLayout(col)
		self.setMinimumWidth(300)

	def connect_volume_changed(self, fn: Callable[[str, int], None]) -> None:
		for stem, slider in self._sliders.items():
			slider.valueChanged.connect(lambda val, s=stem: fn(s, val))

	def reset_all(self) -> None:
		for slider in self._sliders.values():
			slider.blockSignals(True)
			slider.setValue(100)
			slider.blockSignals(False)

	def set_volumes(self, volumes: dict[str, float]) -> None:
		for stem, slider in self._sliders.items():
			value = round(max(0.0, min(1.0, volumes.get(stem, 1.0))) * 100)
			slider.blockSignals(True)
			slider.setValue(value)
			slider.blockSignals(False)


class MainWindow(QMainWindow):
	_SPLITTER_STATE_KEY = "leftPane/splitterState"
	_RIGHT_SPLITTER_STATE_KEY = "rightPane/splitterState"
	_SPLITTER_LAYOUT_VERSION_KEY = "leftPane/splitterLayoutVersion"
	_FILE_TREE_HEADER_STATE_KEY = "leftPane/fileTreeHeaderState"
	_WINDOW_GEOMETRY_KEY = "window/geometry"
	_FILE_TREE_ROOT_KEY = "leftPane/rootPath"
	_REGISTERED_PATHS_KEY = "leftPane/registeredPaths"
	_REGISTERED_FOLDERS_KEY = "leftPane/registeredFolders"
	_DURATION_CACHE_KEY = "metadata/durations"
	_DRIVE_ROOTS_GROUP = "leftPane/driveRoots"
	_VOLUME_KEY = "playback/volume"
	_CD_RIP_OUTPUT_KEY = "cdRip/outputDirectory"
	_CD_RIP_BITRATE_KEY = "cdRip/bitrateKbps"
	_RECENT_TRACKS_KEY = "playback/recentTracks"
	_PLAYBACK_SESSION_KEY = "playback/session"
	_PLAYBACK_SESSION_VERSION = 1
	_LEFT_PANE_VISIBLE_KEY = "leftPane/visible"
	_LEFT_PANE_WIDTH_KEY = "leftPane/width"
	_DEFAULT_LEFT_PANE_WIDTH = 345

	def __init__(
		self,
		playback_service: PlaybackService,
		playlist_service: PlaylistService,
		settings_path: str | Path | None = None,
		separation_service: SeparationService | None = None,
		stem_playback_backend: StemPlaybackBackend | None = None,
		cd_rip_service: CdRipService | None = None,
	) -> None:
		super().__init__()
		self.playback_service = playback_service
		self.playlist_service = playlist_service
		self._separation_service = separation_service
		self._cd_rip_service = cd_rip_service
		self._stem_backend = stem_playback_backend
		self._stem_volume_values: dict[str, float] = {}
		self._mpv_backend = playback_service.backend
		self._separation_worker: SeparationWorker | None = None
		self._env_setup_worker: EnvSetupWorker | None = None
		self._cd_read_worker: CdReadWorker | None = None
		self._cd_rip_worker: CdRipWorker | None = None
		self._cd_presence_worker: CdPresenceWorker | None = None
		self._cd_metadata_worker: CdMetadataWorker | None = None
		self._cd_present = False
		self._settings = load_settings(
			settings_path or Path.cwd() / "data" / "settings.ini"
		)
		self._current_track: Track | None = None
		self._cover_image_cache: dict[str, bytes | None] = {}
		self._playback_playlist_id: str | None = None
		self._selected_playlist_track: PlaylistTrackSelection | None = None
		self._playback_mode = PlaybackMode.REPEAT_ALL
		self._queue: tuple[Track, ...] = ()
		self._queue_index = -1
		self._is_seeking = False
		self._is_playing = False
		self._duration_seconds = 0.0
		self._pending_restore_position: float | None = None
		self._shortcuts: list[QShortcut] = []
		self._update_worker: UpdateWorker | None = None
		self._layout_restored_after_show = False
		self._settings_save_timer = QTimer(self)
		self._settings_save_timer.setSingleShot(True)
		self._settings_save_timer.timeout.connect(self._save_left_pane_settings)
		self._hidden_file_paths: set[Path] = set()
		self._registered_paths: set[Path] = set()
		self._registered_folders: set[Path] = self._load_registered_folders()
		self._pending_show_folder: Path | None = None
		self._pending_show_attempts = 0
		self._duration_cache_records = self._load_duration_cache_records()
		self._drive_roots = self._load_drive_roots()
		self._recent_paths = self._load_recent_paths()
		self._file_tree_filter = ""
		self._left_pane_visible = self._settings.value(
			self._LEFT_PANE_VISIBLE_KEY,
			True,
			type=bool,
		)
		self._left_pane_width = self._settings.value(
			self._LEFT_PANE_WIDTH_KEY,
			self._DEFAULT_LEFT_PANE_WIDTH,
			type=int,
		)
		self._practice_mode = False
		self._practice_saved_layout: dict | None = None
		# Window size at which practice mode is at scale 1.0.
		self._practice_base_size: QSize | None = None
		self._applied_control_scale: tuple[float, float] | None = None
		splitter_layout_version = self._settings.value(
			self._SPLITTER_LAYOUT_VERSION_KEY,
			0,
			type=int,
		)
		splitter_state = self._settings.value(
			self._SPLITTER_STATE_KEY,
			QByteArray(),
		)
		has_saved_splitter_state = (
			isinstance(splitter_state, QByteArray)
			and not splitter_state.isEmpty()
		)
		self._splitter_migration_pending = (
			has_saved_splitter_state and splitter_layout_version < 17
		)
		self._splitter_migration_delta = (
			100
			if splitter_layout_version >= 16
			else 75
			if splitter_layout_version >= 15
			else 50
			if splitter_layout_version >= 14
			else 100
			if splitter_layout_version >= 13
			else 170
		)

		self.setWindowTitle("Ore Music Player")
		icon_path = Path(__file__).resolve().parents[1] / "assets" / "app_icon.ico"
		self.setWindowIcon(QIcon(str(icon_path)))
		self.resize(BASE_WINDOW_WIDTH, BASE_WINDOW_HEIGHT)
		self._create_file_menu()

		central_widget = QWidget()
		layout = QVBoxLayout(central_widget)
		layout.setContentsMargins(0, 0, 0, 0)
		splitter = QSplitter(Qt.Orientation.Horizontal)
		self.main_splitter = splitter
		splitter.splitterMoved.connect(self._schedule_left_pane_settings_save)
		splitter.splitterMoved.connect(self._refresh_control_scale)
		layout.addWidget(splitter)

		file_panel = QWidget()
		self.file_panel = file_panel
		self.file_panel.setAcceptDrops(True)
		file_panel.setMinimumWidth(0)
		file_layout = QVBoxLayout(file_panel)
		file_layout.setContentsMargins(0, 0, 0, 0)
		self.file_root_label = QLabel()
		self.file_root_label.setSizePolicy(
			QSizePolicy.Policy.Ignored,
			QSizePolicy.Policy.Fixed,
		)
		self.file_root_label.setTextInteractionFlags(
			Qt.TextInteractionFlag.TextSelectableByMouse
		)
		self.drive_selector = QComboBox(self)
		self.drive_selector.setPlaceholderText("登録ドライブ")
		self.drive_selector.currentTextChanged.connect(self._switch_drive)
		self.drive_selector.setVisible(False)
		file_layout.addWidget(self.drive_selector)
		self.file_filter_edit = QLineEdit()
		self.file_filter_edit.setPlaceholderText("ファイルを検索")
		self.file_filter_edit.setClearButtonEnabled(True)
		self.file_filter_edit.textChanged.connect(self._filter_file_tree)
		file_layout.addWidget(self.file_filter_edit)
		self._source_file_system_model = AudioFileSystemModel(
			self,
			duration_cache=self._valid_duration_cache(),
		)
		self._source_file_system_model.duration_loaded.connect(
			self._remember_duration
		)
		# AllDirs keeps folders out of the name filters; without it, subfolders
		# whose names do not look like audio files disappear from the tree.
		self._source_file_system_model.setFilter(
			QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot | QDir.Filter.AllDirs
		)
		self._source_file_system_model.setNameFilters(SUPPORTED_AUDIO_NAME_FILTERS)
		self._source_file_system_model.setNameFilterDisables(False)
		self.file_system_model = RegisteredFoldersModel(
			self._source_file_system_model,
			self,
		)
		self._sync_file_tree_roots()
		default_root_path = Path(QDir.currentPath()).anchor or QDir.rootPath()
		root_path = self._settings.value(
			self._FILE_TREE_ROOT_KEY,
			default_root_path,
			type=str,
		)
		self._source_file_system_model.setRootPath(root_path)
		self.file_root_label.setText(root_path)
		self.file_tree = FileTreeView()
		self.file_tree.setSizePolicy(
			QSizePolicy.Policy.Ignored,
			QSizePolicy.Policy.Expanding,
		)
		self.file_tree.setMinimumSize(0, 0)
		self.file_tree.setModel(self.file_system_model)
		self.file_tree.setSelectionMode(
			QAbstractItemView.SelectionMode.ExtendedSelection
		)
		self.file_tree.setSelectionBehavior(
			QAbstractItemView.SelectionBehavior.SelectRows
		)
		self.file_tree.setDragEnabled(True)
		self.file_tree.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
		self.file_tree.paths_dropped.connect(self._add_dropped_paths)
		self.file_tree.setUniformRowHeights(True)
		self._install_file_drop_filter(self.file_panel)
		self._install_file_drop_filter(self.drive_selector)
		self._install_file_drop_filter(self.file_filter_edit)
		self._install_file_drop_filter(self.file_tree)
		self._install_file_drop_filter(self.file_tree.viewport())
		self.file_tree.setRootIndex(QModelIndex())
		self.file_tree.header().setStretchLastSection(False)
		self.file_tree.setColumnWidth(0, 250)
		self.file_tree.setColumnWidth(1, 65)
		self._restore_left_pane_settings()
		self.file_tree.doubleClicked.connect(self._load_file_from_tree)
		self.file_tree.selectionModel().selectionChanged.connect(
			self._update_delete_button_state
		)
		self.file_tree.selectionModel().currentChanged.connect(
			self._update_file_tree_path
		)
		self.file_tree.expanded.connect(self._update_expanded_file_tree_visibility)
		self._source_file_system_model.directoryLoaded.connect(
			self._on_file_tree_directory_loaded
		)
		file_layout.addWidget(self.file_tree)
		self._restore_registered_tracks()
		splitter.addWidget(file_panel)
		self.delete_file_button = self._create_control_button(
			"削除",
			"delete",
			self.delete_selected_files,
			72,
		)
		self.delete_file_button.set_caption("削除")
		self.delete_file_button.setEnabled(False)
		delete_file_row = QHBoxLayout()
		delete_file_row.setContentsMargins(0, 0, 0, 0)
		delete_file_row.addWidget(self.delete_file_button)
		self.cd_rip_button = self._create_control_button(
			"CD取り込み",
			"cd_rip",
			self.import_cd,
			72,
		)
		self.cd_rip_button.set_caption("CD取り込み")
		self.cd_rip_button.setEnabled(False)
		delete_file_row.addWidget(self.cd_rip_button)
		delete_file_row.addStretch(1)
		file_layout.addLayout(delete_file_row)

		right_splitter = QSplitter(Qt.Orientation.Vertical)
		self.right_splitter = right_splitter
		right_splitter.setMinimumHeight(0)
		right_splitter.splitterMoved.connect(self._schedule_left_pane_settings_save)
		right_splitter.splitterMoved.connect(self._refresh_control_scale)
		splitter.addWidget(right_splitter)
		splitter.setStretchFactor(0, 1)
		splitter.setStretchFactor(1, 2)
		splitter.setSizes([345, 615])

		player_widget = QWidget()
		player_widget.setSizePolicy(
			QSizePolicy.Policy.Ignored,
			QSizePolicy.Policy.Expanding,
		)
		player_widget.setMinimumHeight(0)
		player_layout = QVBoxLayout(player_widget)
		player_layout.setContentsMargins(0, 0, 0, 0)
		player_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

		track_header = QHBoxLayout()
		track_header.setContentsMargins(0, 0, 0, 0)
		track_header.setSpacing(8)

		self.cover_art_label = CoverArtLabel()
		self.cover_art_label.setFixedSize(0, 0)
		self.cover_art_label.setScaledContents(False)
		self.cover_art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
		self.cover_art_label.setStyleSheet(
			"QLabel {"
			" background: #17130f;"
			" color: #8b6d50;"
			" border: 1px solid #6f5137;"
			" border-radius: 7px;"
			" font-size: 26px;"
			" font-weight: bold;"
			"}"
		)
		self.cover_art_label.hide()
		self.cover_art_label.setCursor(Qt.CursorShape.PointingHandCursor)
		self.cover_art_label.clicked.connect(self._show_track_details)
		track_header.addWidget(self.cover_art_label)

		self.track_label = QLabel("曲が選択されていません")
		self.status_label = QLabel("停止中")
		label_size_policy = QSizePolicy(
			QSizePolicy.Policy.Ignored,
			QSizePolicy.Policy.Fixed,
		)
		self.track_label.setSizePolicy(label_size_policy)
		self.status_label.setSizePolicy(label_size_policy)
		self.track_label.setObjectName("trackLabel")
		self.track_label.setStyleSheet(
			"QLabel#trackLabel {"
			" color: #ffb020;"
			" font-weight: bold;"
			" font-size: 15px;"
			" background: #201a14;"
			" border: 2px solid #c86a1e;"
			" border-radius: 10px;"
			" padding: 6px 14px;"
			"}"
		)
		track_header.addWidget(self.track_label, 1)
		player_layout.addLayout(track_header)

		button_row = QHBoxLayout()
		button_row.setContentsMargins(0, 0, 0, 0)
		button_row.setSpacing(0)

		control_button_size = 96
		self.left_pane_button = self._create_control_button(
			"",
			"left_pane_on",
			self.toggle_left_pane,
			control_button_size,
		)
		self._update_left_pane_button()
		button_row.addWidget(self.left_pane_button)
		button_row.addStretch(1)
		self.previous_button = self._create_control_button(
			"前の曲",
			"prev",
			self.previous_track,
			control_button_size,
		)
		button_row.addWidget(self.previous_button)

		self.play_pause_button = self._create_control_button(
			"再生",
			"play",
			self.toggle_play_pause,
			control_button_size,
		)

		button_row.addStretch(1)
		button_row.addWidget(self.play_pause_button)

		self.stop_button = self._create_control_button(
			"停止",
			"stop",
			self.stop,
			control_button_size,
		)
		button_row.addStretch(1)
		button_row.addWidget(self.stop_button)

		self.next_button = self._create_control_button(
			"次の曲",
			"next",
			self.next_track,
			control_button_size,
		)
		button_row.addStretch(1)
		button_row.addWidget(self.next_button)

		self.set_a_button = self._create_control_button(
			"A設定",
			"ab_a",
			self.set_a,
			control_button_size,
		)
		button_row.addStretch(1)
		button_row.addWidget(self.set_a_button)
		self.set_b_button = self._create_control_button(
			"B設定",
			"ab_b",
			self.set_b,
			control_button_size,
		)
		button_row.addStretch(1)
		button_row.addWidget(self.set_b_button)
		self.loop_button = self._create_control_button(
			"A/Bループ開始",
			"ab_loop",
			self.toggle_loop,
			control_button_size,
		)
		self.loop_button.setEnabled(False)
		button_row.addStretch(1)
		button_row.addWidget(self.loop_button)
		self.playback_mode_button = self._create_control_button(
			"",
			"repeat_all",
			self.toggle_playback_mode,
			control_button_size,
		)
		self._update_playback_mode_button()
		button_row.addStretch(1)
		button_row.addWidget(self.playback_mode_button)
		self.practice_mode_button = self._create_control_button(
			"",
			"practice_mode",
			self.toggle_practice_mode,
			control_button_size,
		)
		self._update_practice_mode_button()
		button_row.addStretch(1)
		button_row.addWidget(self.practice_mode_button)
		for button in (
			self.left_pane_button,
			self.previous_button,
			self.play_pause_button,
			self.stop_button,
			self.next_button,
			self.set_a_button,
			self.set_b_button,
			self.loop_button,
			self.playback_mode_button,
			self.practice_mode_button,
		):
			button.setObjectName("transportButton")
		player_layout.addLayout(button_row)
		self._transport_button_row = button_row

		self.position_label = QLabel("0:00")
		self.duration_label = QLabel("--:--")
		for time_badge in (self.position_label, self.duration_label):
			time_badge.setObjectName("valueBadge")
			_style_value_badge(time_badge, 1.0)
		self.position_slider = PositionSlider()
		self._configure_slider(self.position_slider, accent=True)
		self.position_slider.setRange(0, 0)
		self.position_slider.setEnabled(False)
		self.position_slider.setTracking(True)
		self.position_slider.sliderPressed.connect(self._start_seeking)
		self.position_slider.sliderMoved.connect(self._preview_seek)
		self.position_slider.sliderReleased.connect(self._finish_seeking)

		seek_back_button = self._create_control_button(
			f"{SEEK_STEP_SECONDS:g}秒戻る",
			"step_minus",
			self.seek_backward,
			STEP_BUTTON_SIZE,
		)
		seek_forward_button = self._create_control_button(
			f"{SEEK_STEP_SECONDS:g}秒進む",
			"step_plus",
			self.seek_forward,
			STEP_BUTTON_SIZE,
		)
		seek_back_button.setObjectName("stepButton")
		seek_forward_button.setObjectName("stepButton")

		pos_box = QGroupBox("再生位置")
		pos_inner = QHBoxLayout(pos_box)
		pos_inner.setContentsMargins(8, 4, 8, 4)
		pos_inner.setSpacing(0)
		pos_inner.addWidget(seek_back_button)
		pos_inner.addWidget(self.position_slider, 1)
		pos_inner.addWidget(seek_forward_button)
		pos_inner.addWidget(self.position_label)
		pos_inner.addWidget(QLabel("/"))
		pos_inner.addWidget(self.duration_label)

		self.speed_slider = QSlider()
		self._configure_slider(self.speed_slider, accent=True)
		self.speed_slider.setSizePolicy(
			QSizePolicy.Policy.Expanding,
			QSizePolicy.Policy.Fixed,
		)
		self.speed_slider.setMinimumWidth(SLIDER_MINIMUM_WIDTH)
		speed_steps = int(
			(MAX_PLAYBACK_SPEED - MIN_PLAYBACK_SPEED)
			/ PLAYBACK_SPEED_STEP
		)
		self.speed_slider.setRange(0, speed_steps)
		self.speed_slider.setValue(
			int(
				(DEFAULT_PLAYBACK_SPEED - MIN_PLAYBACK_SPEED)
				/ PLAYBACK_SPEED_STEP
			)
		)
		self.speed_slider.valueChanged.connect(self.change_speed)
		self.speed_current_label = QLabel()
		self.speed_current_label.setObjectName("valueBadge")
		_style_value_badge(self.speed_current_label, 1.0)
		speed_down_button = self._create_control_button(
			"再生速度を下げる",
			"step_minus",
			lambda: self._step_slider(self.speed_slider, -1),
			STEP_BUTTON_SIZE,
		)
		speed_up_button = self._create_control_button(
			"再生速度を上げる",
			"step_plus",
			lambda: self._step_slider(self.speed_slider, 1),
			STEP_BUTTON_SIZE,
		)
		speed_reset_button = self._create_control_button(
			"再生速度を1.00xに戻す",
			"speed_reset",
			lambda: self.speed_slider.setValue(
				int((DEFAULT_PLAYBACK_SPEED - MIN_PLAYBACK_SPEED) / PLAYBACK_SPEED_STEP)
			),
			STEP_BUTTON_SIZE,
		)

		speed_box = QGroupBox("再生速度")
		self.speed_box = speed_box
		speed_inner = QHBoxLayout(speed_box)
		speed_inner.setContentsMargins(8, 4, 8, 4)
		speed_inner.setSpacing(0)
		speed_inner.addWidget(speed_down_button)
		speed_inner.addWidget(self.speed_slider)
		speed_inner.addWidget(speed_up_button)
		speed_inner.addWidget(self.speed_current_label)
		speed_inner.addWidget(speed_reset_button)

		self.volume_value_label = QLabel()
		self.volume_value_label.setObjectName("valueBadge")
		_style_value_badge(self.volume_value_label, 1.0)
		self.volume_slider = QSlider(Qt.Orientation.Horizontal)
		self._configure_slider(self.volume_slider, accent=True)
		self.volume_slider.setRange(0, 100)
		saved_volume = self._settings.value(self._VOLUME_KEY, 100, type=int)
		self.volume_slider.setValue(max(0, min(100, saved_volume)))
		self.volume_slider.setSizePolicy(
			QSizePolicy.Policy.Expanding,
			QSizePolicy.Policy.Fixed,
		)
		self.volume_slider.setMinimumWidth(SLIDER_MINIMUM_WIDTH)
		self.volume_slider.setToolTip("音量")
		self._muted = False
		self.volume_slider.valueChanged.connect(self.change_volume)
		self.change_volume(self.volume_slider.value())

		self.volume_mute_button = self._create_control_button(
			"ミュート",
			"volume_mute",
			self._toggle_mute,
			STEP_BUTTON_SIZE,
		)
		volume_down_button = self._create_control_button(
			"音量を下げる",
			"step_minus",
			lambda: self._step_slider(self.volume_slider, -VOLUME_STEP),
			STEP_BUTTON_SIZE,
		)
		volume_up_button = self._create_control_button(
			"音量を上げる",
			"step_plus",
			lambda: self._step_slider(self.volume_slider, VOLUME_STEP),
			STEP_BUTTON_SIZE,
		)

		for step_button in (
			speed_down_button,
			speed_up_button,
			speed_reset_button,
			self.volume_mute_button,
			volume_down_button,
			volume_up_button,
		):
			step_button.setObjectName("stepButton")

		volume_box = QGroupBox("音量")
		self.volume_box = volume_box
		volume_inner = QHBoxLayout(volume_box)
		volume_inner.setContentsMargins(8, 4, 8, 4)
		volume_inner.setSpacing(0)
		volume_inner.addWidget(self.volume_mute_button)
		volume_inner.addWidget(volume_down_button)
		volume_inner.addWidget(self.volume_slider)
		volume_inner.addWidget(volume_up_button)
		volume_inner.addWidget(self.volume_value_label)

		self._stem_volume_button = self._create_control_button(
			"ステム音量",
			"stem_volume",
			self._open_stem_volume_dialog,
			STEM_VOLUME_BUTTON_SIZE,
		)
		self._stem_volume_button.setVisible(False)
		volume_inner.addWidget(self._stem_volume_button)
		self._lower_row_layouts = (pos_inner, speed_inner, volume_inner)

		controls_row = QHBoxLayout()
		controls_row.setContentsMargins(0, 0, 0, 0)
		controls_row.setSpacing(8)
		controls_row.addWidget(speed_box, 1)
		controls_row.addWidget(volume_box, 1)

		player_layout.addWidget(pos_box)
		player_layout.addLayout(controls_row)
		self._update_speed_label(self.speed_slider.value())

		self._position_timer = QTimer(self)
		self._position_timer.setInterval(250)
		self._position_timer.timeout.connect(self._update_position)
		self._position_timer.start()

		has_stems_fn = (
			self._separation_service.has_stems
			if self._separation_service is not None
			else None
		)
		playlist_view = PlaylistView(playlist_service, has_stems_fn=has_stems_fn)
		self.playlist_view = playlist_view
		playlist_view.play_requested.connect(self.load_playlist_track_selection)
		playlist_view.track_selected.connect(self._set_selected_playlist_track)
		playlist_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
		playlist_view.customContextMenuRequested.connect(self._show_playlist_context_menu)
		right_splitter.addWidget(player_widget)
		right_splitter.addWidget(playlist_view)
		right_splitter.setStretchFactor(0, 0)
		right_splitter.setStretchFactor(1, 1)
		right_splitter.setSizes([player_widget.sizeHint().height(), 430])
		self._restore_right_splitter_state()

		self.setCentralWidget(central_widget)
		self.setMinimumSize(QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT))
		self._restore_window_geometry()
		self._create_shortcuts()
		self._restore_splitter_state()
		self._refresh_pane_visibility()
		self._restore_playback_session()
		self._apply_practice_scale(False)
		self._cd_presence_timer = QTimer(self)
		self._cd_presence_timer.setInterval(5000)
		self._cd_presence_timer.timeout.connect(self._check_cd_presence)
		if self._cd_rip_service is not None:
			self._cd_presence_timer.start()
			QTimer.singleShot(0, self._check_cd_presence)

	def showEvent(self, event) -> None:
		super().showEvent(event)
		if not self._layout_restored_after_show:
			self._layout_restored_after_show = True
			self._restore_splitter_state()
			self._restore_right_splitter_state()
			QTimer.singleShot(0, self._restore_right_splitter_state)
			QTimer.singleShot(0, self._refresh_control_scale)
			self._refresh_pane_visibility()
		if self._splitter_migration_pending:
			self._splitter_migration_pending = False
			QTimer.singleShot(100, self._move_splitter_right)

	def _move_splitter_right(self) -> None:
		sizes = self.main_splitter.sizes()
		delta = self._splitter_migration_delta
		if len(sizes) == 2 and sizes[1] > delta:
			self.main_splitter.setSizes([sizes[0] + delta, sizes[1] - delta])
			self._settings.setValue(self._SPLITTER_LAYOUT_VERSION_KEY, 17)

	def _restore_left_pane_settings(self) -> None:
		header_state = self._settings.value(
			self._FILE_TREE_HEADER_STATE_KEY,
			QByteArray(),
		)
		if isinstance(header_state, QByteArray) and not header_state.isEmpty():
			self.file_tree.header().restoreState(header_state)

	def _restore_right_splitter_state(self) -> bool:
		splitter_state = self._settings.value(
			self._RIGHT_SPLITTER_STATE_KEY,
			QByteArray(),
		)
		return (
			isinstance(splitter_state, QByteArray)
			and not splitter_state.isEmpty()
			and self.right_splitter.restoreState(splitter_state)
		)

	def _restore_window_geometry(self) -> bool:
		geometry = self._settings.value(
			self._WINDOW_GEOMETRY_KEY,
			QByteArray(),
		)
		return (
			isinstance(geometry, QByteArray)
			and not geometry.isEmpty()
			and self.restoreGeometry(geometry)
		)

	def _restore_splitter_state(self) -> bool:
		splitter_state = self._settings.value(
			self._SPLITTER_STATE_KEY,
			QByteArray(),
		)
		restored = (
			isinstance(splitter_state, QByteArray)
			and not splitter_state.isEmpty()
			and self.main_splitter.restoreState(splitter_state)
		)
		if restored and self._settings.value(
			self._SPLITTER_LAYOUT_VERSION_KEY,
			0,
			type=int,
		) < 2:
			sizes = self.main_splitter.sizes()
			if len(sizes) == 2:
				self.main_splitter.setSizes([170, max(1, sum(sizes) - 170)])
			self._settings.setValue(self._SPLITTER_LAYOUT_VERSION_KEY, 2)
		return restored

	def toggle_left_pane(self) -> None:
		if self._left_pane_visible:
			self._left_pane_width = self._current_left_pane_width()
		self._left_pane_visible = not self._left_pane_visible
		self._refresh_pane_visibility()
		self._update_left_pane_button()
		self._schedule_left_pane_settings_save()

	def _current_left_pane_width(self) -> int:
		if not self.file_panel.isHidden():
			sizes = self.main_splitter.sizes()
			if sizes and sizes[0] > 0:
				return sizes[0]
		return self._left_pane_width

	def _refresh_pane_visibility(self) -> None:
		show_left = self._left_pane_visible and not self._practice_mode
		is_shown = not self.file_panel.isHidden()
		if show_left == is_shown:
			return
		if show_left:
			self.file_panel.show()
			total = sum(self.main_splitter.sizes()) or self.width()
			width = min(self._left_pane_width, max(0, total - 1))
			self.main_splitter.setSizes([width, max(1, total - width)])
		else:
			self.file_panel.hide()

	def _update_left_pane_button(self) -> None:
		if self._left_pane_visible:
			self.left_pane_button.set_art("left_pane_on")
			self.left_pane_button.set_label("左ペインを隠す")
		else:
			self.left_pane_button.set_art("left_pane_off")
			self.left_pane_button.set_label("左ペインを表示")

	def toggle_practice_mode(self) -> None:
		self.set_practice_mode(not self._practice_mode)

	def set_practice_mode(self, enabled: bool) -> None:
		if enabled == self._practice_mode:
			return
		if enabled:
			self._left_pane_width = self._current_left_pane_width()
			self._practice_saved_layout = {
				"geometry": self.normalGeometry(),
				"maximized": self.isMaximized(),
				"right_sizes": self.right_splitter.sizes(),
				"main_sizes": self.main_splitter.sizes(),
			}
		self._practice_mode = enabled
		self.menuBar().setVisible(not enabled)
		self.track_label.setVisible(True)
		self.cover_art_label.setVisible(
			not enabled and self._current_track is not None
		)
		self.left_pane_button.setVisible(not enabled)
		self.playlist_view.setVisible(not enabled)
		self._refresh_pane_visibility()
		self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
		self._update_practice_mode_button()
		self._apply_practice_scale(enabled)
		if enabled:
			self.showNormal()
			self._fit_window_to_minimum_size()
			return
		saved = self._practice_saved_layout
		self._practice_saved_layout = None
		self._practice_base_size = None
		self._lock_window_height(False)
		self.setMinimumSize(QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT))
		if saved is None:
			self.showNormal()
			return
		self.right_splitter.setSizes(saved["right_sizes"])
		if saved["maximized"]:
			self.showMaximized()
		else:
			self.setGeometry(saved["geometry"])
			self.showNormal()
		if self._left_pane_visible and saved["main_sizes"][0] > 0:
			# Restoring the geometry rescales the splitter, so reapply the
			# left pane width afterwards.
			self.main_splitter.setSizes(saved["main_sizes"])
		QTimer.singleShot(0, self._refresh_control_scale)

	def resizeEvent(self, event) -> None:
		super().resizeEvent(event)
		self._refresh_control_scale()

	def _refresh_control_scale(self, *_splitter_args) -> None:
		if not hasattr(self, "position_slider"):
			return
		self.layout().activate()
		self.right_splitter.widget(0).layout().activate()
		self._apply_practice_scale(self._practice_mode)
		self.layout().activate()
		playback_widget = self.right_splitter.widget(0)
		playback_layout = playback_widget.layout()
		playback_layout.activate()
		playback_layout.setGeometry(playback_widget.rect())
		self._pin_playback_height()
		# Scaled button sizes settle one event-loop pass later, so pin again then.
		QTimer.singleShot(0, self._pin_playback_height)

	def _pin_playback_height(self) -> None:
		# The playlist takes the space left below the playback controls, so the
		# controls keep their content height and no gap opens above the playlist.
		playback_widget = self.right_splitter.widget(0)
		# The cached layout hint can be stale after scaled buttons or stylesheets
		# change, so recompute it from a fresh layout pass.
		playback_widget.ensurePolished()
		playback_layout = playback_widget.layout()
		playback_layout.invalidate()
		playback_layout.activate()
		height = playback_widget.sizeHint().height()
		playback_widget.setMinimumHeight(height)
		playback_widget.setMaximumHeight(height)
		# The splitter only re-lays out after this pass, so set the sizes
		# explicitly to avoid a stale gap.
		playlist_height = max(
			self.right_splitter.height() - self.right_splitter.handleWidth() - height,
			0,
		)
		self.right_splitter.setSizes([height, playlist_height])

	def _fit_window_to_minimum_size(self) -> None:
		# before reading the minimum; otherwise resize() is clamped to the
		# normal-layout size.
		self._lock_window_height(False)
		self.setMinimumSize(QSize(0, 0))
		QCoreApplication.sendPostedEvents()
		self.layout().activate()
		pane = self.right_splitter.widget(0)
		pane.layout().activate()
		pane.setMinimumWidth(pane.layout().totalMinimumSize().width())
		# The splitters cache child minimums, so propagate the change up to the
		# window before reading its minimum size.
		self.right_splitter.updateGeometry()
		self.main_splitter.updateGeometry()
		self.centralWidget().updateGeometry()
		QCoreApplication.processEvents()
		self.layout().activate()
		minimum = self.minimumSizeHint()
		self._practice_base_size = minimum
		self.resize(minimum)
		self._applied_control_scale = None
		self._apply_practice_scale(True)

	def _lock_window_height(self, locked: bool) -> None:
		# Practice mode follows the window width, so the height is pinned to the
		# content height. Otherwise extra height would only show empty space.
		if not locked:
			self.setMinimumHeight(0)
			# 16777215 is Qt's QWIDGETSIZE_MAX, which PySide6 does not expose.
			self.setMaximumHeight(16777215)
			return
		self._pin_window_height()
		# Scaled minimums settle one event-loop pass later, so pin again then.
		QTimer.singleShot(0, self._pin_window_height)

	def _pin_window_height(self) -> None:
		if not self._practice_mode:
			return
		self.layout().activate()
		height = self.minimumSizeHint().height()
		self.setMinimumHeight(height)
		self.setMaximumHeight(height)

	def _current_window_scale(self, enabled: bool) -> float:
		if enabled:
			base = self._practice_base_size
			if base is None or base.width() <= 0:
				return 1.0
			# Width alone sets the practice scale and there is no upper cap,
			# so the content grows with the window instead of leaving gaps.
			return max(MIN_WINDOW_SCALE, self.width() / base.width())
		window_scale = min(
			self.width() / BASE_WINDOW_WIDTH,
			self.height() / BASE_WINDOW_HEIGHT,
		)
		return max(MIN_WINDOW_SCALE, min(MAX_WINDOW_SCALE, window_scale))

	def _apply_practice_scale(self, enabled: bool) -> None:
		window_scale = self._current_window_scale(enabled)
		mode_scale = PRACTICE_MODE_SCALE if enabled else 1.0
		scale = window_scale * mode_scale
		transport_scale = window_scale
		pane = self.right_splitter.widget(0) if hasattr(self, "right_splitter") else None
		if pane is not None and not enabled:
			pane_width = pane.contentsRect().width()
			if pane_width > 0:
				transport_scale = min(MAX_WINDOW_SCALE, pane_width / (96 * 10))
		transport_scale = max(MIN_TRANSPORT_SCALE, transport_scale)
		if self._applied_control_scale == (scale, transport_scale):
			return
		step_scale = (
			PRACTICE_STEP_BUTTON_SIZE / STEP_BUTTON_SIZE * window_scale
			if enabled
			else transport_scale
		)
		stem_scale = (
			PRACTICE_STEM_VOLUME_BUTTON_SIZE / STEM_VOLUME_BUTTON_SIZE * window_scale
			if enabled
			else transport_scale
		)
		for button in self.findChildren(IconButton):
			if isinstance(button.parentWidget(), PlaylistActionBar):
				# The playlist action bar sizes its own buttons to its width.
				continue
			is_transport = button.objectName() == "transportButton"
			is_step = button.objectName() == "stepButton"
			is_stem = button is self._stem_volume_button
			if is_transport:
				button.set_scale(transport_scale * mode_scale)
			elif is_step:
				button.set_scale(step_scale)
			elif is_stem:
				button.set_scale(stem_scale)
			else:
				button.set_scale(scale)
			if is_transport or is_step or is_stem:
				button.setSizePolicy(
					QSizePolicy.Policy.Preferred,
					QSizePolicy.Policy.Fixed,
				)
				if enabled:
					# Practice mode fits the window to its content, so the
					# buttons must contribute their size to the minimum.
					side = button.sizeHint().width()
					button.setMinimumSize(side, side)
				else:
					# A fixed minimum would lock the row to its current width,
					# so the window could never be narrowed.
					button.setMinimumSize(0, 0)
		self._configure_slider(self.position_slider, scale, accent=True)
		# Button artwork has a 4/128 transparent inset on each side, so the
		# visible gap is spacing + side/16. Matching the transport row's visible
		# gap means spacing = (transport side - lower side) / 16.
		top_side = self.previous_button.sizeHint().width()
		lower_side = self.volume_mute_button.sizeHint().width()
		lower_spacing = max(0, round((top_side - lower_side) / 16))
		for layout in self._lower_row_layouts:
			layout.setSpacing(lower_spacing)
		self._configure_slider(self.speed_slider, scale, accent=True)
		self._configure_slider(self.volume_slider, scale, accent=True)
		self.speed_slider.setMinimumWidth(round(SLIDER_MINIMUM_WIDTH * scale))
		self.volume_slider.setMinimumWidth(round(SLIDER_MINIMUM_WIDTH * scale))
		for badge in self.findChildren(QLabel, "valueBadge"):
			_style_value_badge(badge, scale)
		for badge in (self.speed_current_label, self.volume_value_label):
			badge.setFixedWidth(round(VALUE_BADGE_WIDTH * scale))
		# Style sheets take effect on polish; without this the minimum width
		# below would be measured with the previous scale's sizes.
		for widget in (
			self.speed_slider,
			self.volume_slider,
			*self.findChildren(QLabel, "valueBadge"),
		):
			widget.ensurePolished()
		if pane is not None:
			# The player is Ignored horizontally so normal mode can shrink.
			# Practice mode needs an explicit minimum to keep the window from
			# going below its entry width.
			pane.setMinimumWidth(self._practice_min_width() if enabled else 0)
		if enabled:
			self.setMinimumWidth(self._practice_min_width())
			self._lock_window_height(True)
		self._applied_control_scale = (scale, transport_scale)

	def _practice_min_width(self) -> int:
		# At the entry width the scale is 1.0 and the content exactly fills the
		# window. Below it, fixed-size parts would overflow, so the window stops there.
		base = self._practice_base_size
		return base.width() if base is not None else 0


	def _step_slider(self, slider: QSlider, delta: int) -> None:
		slider.setValue(slider.value() + delta)

	def _update_practice_mode_button(self) -> None:
		if self._practice_mode:
			self.practice_mode_button.set_art("practice_mode_on")
			self.practice_mode_button.set_label("練習モードを終了")
		else:
			self.practice_mode_button.set_art("practice_mode")
			self.practice_mode_button.set_label("練習モード")

	def _schedule_left_pane_settings_save(self, *_args) -> None:
		self._settings_save_timer.start(150)

	def _save_left_pane_settings(self, *_args) -> None:
		self._settings_save_timer.stop()
		self._settings.setValue(self._LEFT_PANE_VISIBLE_KEY, self._left_pane_visible)
		self._settings.setValue(
			self._LEFT_PANE_WIDTH_KEY,
			self._current_left_pane_width(),
		)
		if not self._practice_mode:
			self._settings.setValue(
				self._SPLITTER_STATE_KEY,
				self.main_splitter.saveState(),
			)
			self._settings.setValue(
				self._RIGHT_SPLITTER_STATE_KEY,
				self.right_splitter.saveState(),
			)
			self._settings.setValue(
				self._WINDOW_GEOMETRY_KEY,
				self.saveGeometry(),
			)
			self._settings.setValue(self._SPLITTER_LAYOUT_VERSION_KEY, 17)
		self._settings.setValue(
			self._FILE_TREE_HEADER_STATE_KEY,
			self.file_tree.header().saveState(),
		)
		self._settings.setValue(
			self._FILE_TREE_ROOT_KEY,
			self.file_root_label.text(),
		)
		self._settings.setValue(self._VOLUME_KEY, self.volume_slider.value())
		self._save_registered_paths()
		self._save_playback_session()
		self._settings.sync()

	def _save_playback_session(self) -> None:
		if (
			self._current_track is None
			or not self._queue
			or not 0 <= self._queue_index < len(self._queue)
		):
			self._settings.remove(self._PLAYBACK_SESSION_KEY)
			return

		try:
			position = float(self.playback_service.position_seconds)
		except (AttributeError, RuntimeError, SystemError, TypeError, ValueError):
			position = self.playback_service.state.position_seconds
		if not isfinite(position) or position < 0:
			position = 0.0

		stem_volumes = dict(self._stem_volume_values)
		if self._stem_backend is not None:
			stem_volumes.update(self._stem_backend.stem_volumes)

		current_track = self._current_track or self._queue[self._queue_index]
		session = {
			"version": self._PLAYBACK_SESSION_VERSION,
			"queue": [
				{
					"track_id": track.track_id,
					"path": str(self._normalize_path(track.path)),
					"title": track.title,
					"duration_seconds": track.duration_seconds,
				}
				for track in self._queue
			],
			"queue_index": self._queue_index,
			"current_track_id": current_track.track_id,
			"position_seconds": position,
			"speed": str(self.playback_service.state.speed),
			"a_point_seconds": self.playback_service.state.a_point_seconds,
			"b_point_seconds": self.playback_service.state.b_point_seconds,
			"loop_enabled": self.playback_service.state.loop_enabled,
			"playback_mode": self._playback_mode.value,
			"playlist_id": self._playback_playlist_id,
			"stem_volumes": stem_volumes,
		}
		self._settings.setValue(
			self._PLAYBACK_SESSION_KEY,
			json.dumps(session, ensure_ascii=False),
		)

	@staticmethod
	def _session_nonnegative_float(value: object) -> float | None:
		if value is None or isinstance(value, bool):
			return None
		try:
			number = float(value)
		except (TypeError, ValueError):
			return None
		if not isfinite(number) or number < 0:
			return None
		return number

	def _load_playback_session(self) -> dict[str, object] | None:
		raw_value = self._settings.value(
			self._PLAYBACK_SESSION_KEY,
			"",
			type=str,
		)
		if not raw_value:
			return None
		try:
			session = json.loads(raw_value)
		except (TypeError, ValueError):
			return None
		if (
			not isinstance(session, dict)
			or session.get("version") != self._PLAYBACK_SESSION_VERSION
		):
			return None
		return session

	def _tracks_from_playback_session(
		self,
		session: dict[str, object],
	) -> tuple[Track, ...]:
		raw_queue = session.get("queue")
		if not isinstance(raw_queue, list):
			return ()

		tracks: list[Track] = []
		for raw_track in raw_queue:
			if not isinstance(raw_track, dict):
				continue
			track_id = raw_track.get("track_id")
			path_value = raw_track.get("path")
			if not isinstance(track_id, str) or not track_id.strip():
				continue
			if not isinstance(path_value, str) or not path_value.strip():
				continue
			path = self._normalize_path(path_value)
			if not path.is_file() or path.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES:
				continue
			title = raw_track.get("title")
			if not isinstance(title, str) or not title.strip():
				title = path.stem
			duration = self._session_nonnegative_float(
				raw_track.get("duration_seconds")
			)
			try:
				tracks.append(
					Track(
						track_id=track_id,
						path=str(path),
						title=title,
						duration_seconds=duration,
					)
				)
			except ValueError:
				continue
		return tuple(tracks)

	def _restore_playback_session(self) -> None:
		session = self._load_playback_session()
		if session is None:
			return
		queue = self._tracks_from_playback_session(session)
		if not queue:
			return

		queue_index = session.get("queue_index")
		if not isinstance(queue_index, int) or isinstance(queue_index, bool):
			queue_index = 0
		current_track_id = session.get("current_track_id")
		if isinstance(current_track_id, str):
			queue_index = next(
				(
					index
					for index, track in enumerate(queue)
					if track.track_id == current_track_id
				),
				queue_index,
			)
		queue_index = max(0, min(queue_index, len(queue) - 1))

		self._queue = queue
		self._queue_index = queue_index
		self._register_tracks(queue)
		self._update_file_tree_visibility()

		playlist_id = session.get("playlist_id")
		if (
			isinstance(playlist_id, str)
			and playlist_id.strip()
			and self.playlist_view.select_playlist(playlist_id)
		):
			self._playback_playlist_id = playlist_id
		else:
			self._playback_playlist_id = None

		self._load_current_track(autoplay=False)
		self._restore_playback_settings(session)

	def _restore_playback_settings(self, session: dict[str, object]) -> None:
		mode = session.get("playback_mode")
		if isinstance(mode, str):
			try:
				self._playback_mode = PlaybackMode(mode)
			except ValueError:
				pass
		self._update_playback_mode_button()

		speed = self._session_nonnegative_float(session.get("speed"))
		if speed is not None:
			try:
				self.playback_service.set_speed(speed)
			except (ValueError, RuntimeError, SystemError):
				pass
			else:
				slider_value = round(
					(speed - float(MIN_PLAYBACK_SPEED))
					/ float(PLAYBACK_SPEED_STEP)
				)
				if 0 <= slider_value <= self.speed_slider.maximum():
					self.speed_slider.blockSignals(True)
					self.speed_slider.setValue(slider_value)
					self.speed_slider.blockSignals(False)
					self._update_speed_label(slider_value)

		self._restore_loop_settings(session)
		self._restore_position(session)
		self._restore_stem_volumes(session)

	def _restore_loop_settings(self, session: dict[str, object]) -> None:
		duration = self._current_track.duration_seconds if self._current_track else None
		try:
			backend_duration = self.playback_service.duration_seconds
		except (AttributeError, RuntimeError, SystemError):
			backend_duration = None
		if backend_duration is not None and backend_duration > 0:
			duration = backend_duration

		a_point = self._session_nonnegative_float(session.get("a_point_seconds"))
		b_point = self._session_nonnegative_float(session.get("b_point_seconds"))
		if duration is not None and duration > 0:
			if a_point is not None:
				a_point = min(a_point, duration)
			if b_point is not None:
				b_point = min(b_point, duration)

		if a_point is not None:
			try:
				self.playback_service.set_a(a_point)
			except ValueError:
				a_point = None
		if (
			b_point is not None
			and a_point is not None
			and a_point < b_point
		):
			try:
				self.playback_service.set_b(b_point)
			except ValueError:
				b_point = None
		else:
			b_point = None

		if (
			session.get("loop_enabled") is True
			and a_point is not None
			and b_point is not None
		):
			self.playback_service.enable_loop()
		self._update_ab_button_labels()
		self._update_loop_button()

	def _restore_position(self, session: dict[str, object]) -> None:
		position = self._session_nonnegative_float(session.get("position_seconds"))
		if position is None:
			position = 0.0
		duration = self._current_track.duration_seconds if self._current_track else None
		try:
			backend_duration = self.playback_service.duration_seconds
		except (AttributeError, RuntimeError, SystemError):
			backend_duration = None
		if backend_duration is not None and backend_duration > 0:
			duration = backend_duration
		if duration is not None and duration > 0:
			if self._current_track is not None:
				self._set_duration(duration)
			position = min(position, duration)
		try:
			self.playback_service.seek(position)
		except (PlaybackBackendError, ValueError, RuntimeError, SystemError):
			return
		self.position_slider.blockSignals(True)
		self.position_slider.setValue(round(position * SEEK_SCALE))
		self.position_slider.blockSignals(False)
		self.position_label.setText(self._format_time(position))

	def _restore_stem_volumes(self, session: dict[str, object]) -> None:
		raw_volumes = session.get("stem_volumes")
		if not isinstance(raw_volumes, dict):
			return
		for stem_name, raw_volume in raw_volumes.items():
			if not isinstance(stem_name, str):
				continue
			volume = self._session_nonnegative_float(raw_volume)
			if volume is None or volume > 1.0:
				continue
			self._stem_volume_values[stem_name] = volume
		self._apply_stem_volume_values()

	def _apply_stem_volume_values(self) -> None:
		if self._stem_backend is None:
			return
		for stem_name, volume in self._stem_volume_values.items():
			self._stem_backend.set_stem_volume(stem_name, volume)
		if hasattr(self, "_stem_volume_dialog") and self._stem_volume_dialog is not None:
			self._stem_volume_dialog.set_volumes(self._stem_volume_values)

	def closeEvent(self, event) -> None:
		self._position_timer.stop()
		self._cd_presence_timer.stop()
		self._save_left_pane_settings()
		super().closeEvent(event)

	@staticmethod
	def _create_control_button(
		label: str,
		art: str,
		handler,
		size: int,
	) -> IconButton:
		button = IconButton(size, label, art)
		button.clicked.connect(handler)
		return button

	def _create_file_menu(self) -> None:
		file_menu = self.menuBar().addMenu("ファイル")
		open_files_action = QAction("音声ファイルを開く", self)
		open_files_action.triggered.connect(self.open_files)
		file_menu.addAction(open_files_action)

		open_folder_action = QAction("フォルダを開く", self)
		open_folder_action.triggered.connect(self.open_folder)
		file_menu.addAction(open_folder_action)

		import_cd_action = QAction("CDから取り込み...", self)
		import_cd_action.triggered.connect(self.import_cd)
		file_menu.addAction(import_cd_action)

		acoustid_action = QAction("AcoustID設定...", self)
		acoustid_action.triggered.connect(self.open_acoustid_settings)
		file_menu.addAction(acoustid_action)

		self.check_update_action = QAction("更新を確認", self)
		self.check_update_action.triggered.connect(self.check_for_updates)
		file_menu.addAction(self.check_update_action)

		self.recent_menu = self.menuBar().addMenu("最近再生")
		self._refresh_recent_menu()

		help_menu = self.menuBar().addMenu("ヘルプ")
		version_action = QAction("バージョン情報", self)
		version_action.triggered.connect(self.show_version_info)
		help_menu.addAction(version_action)

	def open_acoustid_settings(self) -> None:
		AcoustIdSettingsDialog(self).exec()

	def show_version_info(self) -> None:
		QMessageBox.information(
			self,
			"バージョン情報",
			f"Ore Music Player\nバージョン: v{__version__}",
		)

	def check_for_updates(self) -> None:
		if not getattr(sys, "frozen", False):
			QMessageBox.information(
				self,
				"更新確認",
				"更新確認はExe版で起動したときに利用できます。",
			)
			return
		if self._update_worker is not None and self._update_worker.isRunning():
			return
		self.check_update_action.setEnabled(False)
		self._update_worker = UpdateWorker(self)
		self._update_worker.no_update.connect(self._show_no_update)
		self._update_worker.update_ready.connect(self._confirm_update)
		self._update_worker.failed.connect(self._show_update_error)
		self._update_worker.finished.connect(self._update_finished)
		self._update_worker.start()

	def _show_no_update(self) -> None:
		QMessageBox.information(
			self,
			"更新確認",
			f"現在のバージョン v{__version__} は最新版です。",
		)

	def _confirm_update(self, payload: object) -> None:
		release, staged_application = payload
		if not isinstance(release, ReleaseInfo) or not isinstance(staged_application, Path):
			self._show_update_error("更新データの形式が不正です")
			return
		answer = QMessageBox.question(
			self,
			"更新があります",
			f"バージョン {release.version} に更新します。アプリを再起動しますか？",
			QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			QMessageBox.StandardButton.Yes,
		)
		if answer != QMessageBox.StandardButton.Yes:
			return
		try:
			start_update_process(
				staged_application,
				Path(sys.executable).resolve().parent,
				update_script_path(),
			)
			self.close()
		except Exception as error:
			self._show_update_error(str(error))

	def _show_update_error(self, message: str) -> None:
		QMessageBox.critical(
			self,
			"更新失敗",
			f"更新を確認できませんでした。\n{message}",
		)

	def _update_finished(self) -> None:
		self.check_update_action.setEnabled(True)
		self._update_worker = None

	def _refresh_recent_menu(self) -> None:
		self.recent_menu.clear()
		if not self._recent_paths:
			empty_action = QAction("履歴なし", self)
			empty_action.setEnabled(False)
			self.recent_menu.addAction(empty_action)
			return

		for path in self._recent_paths:
			action = QAction(path.name, self)
			action.setToolTip(str(path))
			action.triggered.connect(
				lambda _checked=False, selected_path=path: self._play_recent_path(
					selected_path
				)
			)
			self.recent_menu.addAction(action)

	def _load_recent_paths(self) -> list[Path]:
		saved_paths = self._settings.value(self._RECENT_TRACKS_KEY, []) or []
		if isinstance(saved_paths, str):
			saved_paths = [saved_paths]
		return [
			Path(path)
			for path in saved_paths
			if str(path).strip() and Path(path).is_file()
		][:10]

	def _record_recent_path(self, path: str | Path) -> None:
		normalized_path = self._normalize_path(path)
		self._recent_paths = [
			normalized_path,
			*(recent_path for recent_path in self._recent_paths if recent_path != normalized_path),
		][:10]
		self._settings.setValue(
			self._RECENT_TRACKS_KEY,
			[str(recent_path) for recent_path in self._recent_paths],
		)
		self._settings.sync()
		self._refresh_recent_menu()

	def _play_recent_path(self, path: Path) -> None:
		if (
			not path.is_file()
			or path.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES
		):
			self._recent_paths = [
				recent_path
				for recent_path in self._recent_paths
				if recent_path != path
			]
			self._settings.setValue(
				self._RECENT_TRACKS_KEY,
				[str(recent_path) for recent_path in self._recent_paths],
			)
			self._refresh_recent_menu()
			return
		track = Track(
			track_id=str(uuid4()),
			path=str(path),
			title=path.stem,
			duration_seconds=read_duration_seconds(path),
		)
		self.load_tracks((track,))

	def _create_shortcuts(self) -> None:
		shortcut_handlers = (
			("Space", self.toggle_play_pause),
			("A", self.set_a),
			("B", self.set_b),
			("S", self.toggle_loop),
			("Left", self.seek_backward),
			("Right", self.seek_forward),
			("Ctrl+Left", self.previous_track),
			("Ctrl+Right", self.next_track),
		)
		for sequence, handler in shortcut_handlers:
			shortcut = QShortcut(QKeySequence(sequence), self)
			shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
			shortcut.activated.connect(handler)
			self._shortcuts.append(shortcut)

	@staticmethod
	def _configure_slider(
		slider: QSlider,
		scale: float = 1.0,
		accent: bool = False,
	) -> None:
		slider.setOrientation(Qt.Orientation.Horizontal)
		slider.setMinimumHeight(round(SLIDER_MINIMUM_HEIGHT * scale))
		style = _accent_slider_style if accent else _slider_style
		slider.setStyleSheet(style(scale))

	def open_files(self) -> None:
		file_paths, _ = QFileDialog.getOpenFileNames(
			self,
			"音声ファイルを選択",
			"",
			"Audio files (*.mp3 *.wav *.flac *.m4a *.ogg);;All files (*.*)",
		)
		if file_paths:
			self._registered_folders.add(Path(file_paths[0]).parent.resolve())
			self._reveal_file_tree_path(Path(file_paths[0]).parent, include_descendants=False)
			for file_path in file_paths:
				self._reveal_file_tree_path(file_path, include_descendants=False)
			self._save_registered_folders()
			self._sync_file_tree_roots()
			self._set_file_tree_root(Path(file_paths[0]).parent)
			self._append_tracks(self._tracks_from_paths(file_paths, read_durations=False))
			self._update_file_tree_visibility()
			self._show_folder_in_file_tree(Path(file_paths[0]).parent)

	def open_external_paths(self, paths: list[str]) -> None:
		audio_paths = [
			Path(path)
			for path in paths
			if Path(path).suffix.lower() in SUPPORTED_AUDIO_SUFFIXES
			and Path(path).is_file()
		]
		if not audio_paths:
			return
		self._append_tracks(self._tracks_from_paths(audio_paths, read_durations=False))
		self._select_file_path(audio_paths[0], autoplay=True)
		self.raise_()
		self.activateWindow()

	def open_folder(self) -> None:
		folder_path = QFileDialog.getExistingDirectory(self, "音声フォルダを選択")
		if not folder_path:
			return
		self._registered_folders.add(Path(folder_path).resolve())
		self._reveal_file_tree_path(folder_path, include_descendants=True)
		self._save_registered_folders()
		self._sync_file_tree_roots()
		self._set_file_tree_root(folder_path)
		paths = (
			path
			for path in Path(folder_path).rglob("*")
			if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO_SUFFIXES
		)
		self._append_tracks(self._tracks_from_paths(paths, read_durations=False))
		self._update_file_tree_visibility()
		self._show_folder_in_file_tree(folder_path)

	def _add_dropped_paths(self, paths: list[Path]) -> None:
		audio_paths: set[Path] = set()
		registered_folders: set[Path] = set()
		root_candidates: list[Path] = []
		for dropped_path in paths:
			path = dropped_path.resolve()
			if path.is_file():
				if path.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES:
					continue
				audio_paths.add(path)
				root_candidates.append(path.parent)
			elif path.is_dir():
				registered_folders.add(path)
				root_candidates.append(path)
				audio_paths.update(
					child
					for child in path.rglob("*")
					if child.is_file()
					and child.suffix.lower() in SUPPORTED_AUDIO_SUFFIXES
				)
		if not audio_paths:
			folder_paths = [path.resolve() for path in paths if path.is_dir()]
			for folder_path in folder_paths:
				self._registered_folders.add(folder_path)
				self._reveal_file_tree_path(folder_path, include_descendants=True)
			if folder_paths:
				self._save_registered_folders()
				self._sync_file_tree_roots()
				self._set_file_tree_root(folder_paths[0])
				self._update_file_tree_visibility()
				self._show_folder_in_file_tree(folder_paths[0])
			return
		self._registered_folders.update(registered_folders)
		self._save_registered_folders()
		tracks = self._tracks_from_paths(audio_paths, read_durations=False)
		for track in tracks:
			self._reveal_file_tree_path(track.path, include_descendants=False)
		self._append_tracks(tracks)
		self._sync_file_tree_roots()
		self._set_file_tree_root(root_candidates[0])
		self._update_file_tree_visibility()
		self._show_folder_in_file_tree(root_candidates[0])

	def _install_file_drop_filter(self, target: QWidget) -> None:
		target.setAcceptDrops(True)
		target.installEventFilter(self)

	def eventFilter(self, watched, event) -> bool:
		if watched in (
			self.file_panel,
			self.drive_selector,
			self.file_filter_edit,
			self.file_tree,
			self.file_tree.viewport(),
		):
			mime_data = getattr(event, "mimeData", lambda: None)()
			if mime_data is not None and mime_data.hasUrls():
				if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
					event.acceptProposedAction()
					return True
				if event.type() == QEvent.Type.Drop:
					paths = [
						Path(url.toLocalFile())
						for url in mime_data.urls()
						if url.isLocalFile()
					]
					if paths:
						self._add_dropped_paths(paths)
						event.acceptProposedAction()
						return True
		return super().eventFilter(watched, event)
	def import_cd(self) -> None:
		if self._cd_rip_service is None:
			QMessageBox.warning(self, "CDから取り込み", "CD取り込み機能が利用できません。")
			return
		if self._cd_read_worker is not None and self._cd_read_worker.isRunning():
			return
		try:
			drives = self._cd_rip_service.list_drives()
		except Exception as exc:
			QMessageBox.critical(self, "CDから取り込み", f"ドライブの検出に失敗しました:\n{exc}")
			return
		if not drives:
			QMessageBox.information(
				self, "CDから取り込み", "音楽CDが入ったドライブが見つかりません。"
			)
			return
		drive = drives[0]
		if len(drives) > 1:
			drive, accepted = QInputDialog.getItem(
				self, "CDから取り込み", "ドライブを選択", list(drives), 0, False
			)
			if not accepted:
				return

		dlg = QProgressDialog("CDを読み取り中...", None, 0, 1000, self)
		dlg.setWindowTitle("CDから取り込み")
		dlg.setWindowModality(Qt.WindowModality.NonModal)
		dlg.setCancelButton(None)
		dlg.show()

		worker = CdReadWorker(self._cd_rip_service, drive)
		self._cd_read_worker = worker

		def _on_finished(disc: CdDisc) -> None:
			dlg.close()
			self._show_cd_rip_dialog(disc)

		def _on_failed(msg: str) -> None:
			dlg.close()
			QMessageBox.critical(self, "CD読み取り失敗", f"CDの読み取りに失敗しました:\n{msg}")

		worker.finished.connect(_on_finished)
		worker.failed.connect(_on_failed)
		worker.progress.connect(
			lambda current, total, fraction, message: self._update_cd_metadata_progress(
				dlg, current, total, fraction, message
			)
		)
		worker.start()

	def _show_cd_rip_dialog(self, disc: CdDisc) -> None:
		if self._cd_rip_service is None:
			return
		saved_output = self._settings.value(self._CD_RIP_OUTPUT_KEY, "", type=str).strip()
		output_dir = Path(saved_output) if saved_output else Path.home() / "Music" / "CD取り込み"
		bitrate = self._settings.value(self._CD_RIP_BITRATE_KEY, DEFAULT_BITRATE_KBPS, type=int)
		playlists = tuple(
			(playlist.playlist_id, playlist.name)
			for playlist in self.playlist_service.list_all()
		)
		dlg = CdRipDialog(disc, playlists, output_dir, bitrate, self)
		dlg.metadata_refresh_requested.connect(lambda: self._refresh_cd_metadata(dlg))
		dlg.exec()
		request = dlg.rip_request()
		if request is None:
			return
		self._settings.setValue(self._CD_RIP_OUTPUT_KEY, str(request.output_dir))
		self._settings.setValue(self._CD_RIP_BITRATE_KEY, request.bitrate_kbps)
		self._run_cd_rip(dlg.disc(), request, dlg.selected_playlist_id())

	def _refresh_cd_metadata(self, dlg: CdRipDialog) -> None:
		if self._cd_rip_service is None:
			return
		if self._cd_metadata_worker is not None and self._cd_metadata_worker.isRunning():
			return
		dlg.set_metadata_refreshing(True)
		worker = CdMetadataWorker(self._cd_rip_service, dlg.disc())
		self._cd_metadata_worker = worker
		progress = QProgressDialog("メタ情報を再取得中...", None, 0, 1000, dlg)
		progress.setWindowTitle("メタ情報の再取得")
		progress.setWindowModality(Qt.WindowModality.NonModal)
		progress.setCancelButton(None)
		progress.show()

		def _on_finished(refreshed_disc: CdDisc) -> None:
			progress.close()
			dlg.update_disc(refreshed_disc)
			dlg.set_metadata_refreshing(False)

		def _on_failed(msg: str) -> None:
			progress.close()
			dlg.set_metadata_refreshing(False)
			QMessageBox.warning(
				dlg,
				"メタ情報の再取得",
				f"メタ情報の再取得に失敗しました:\n{msg}",
			)

		worker.finished.connect(_on_finished)
		worker.failed.connect(_on_failed)
		worker.progress.connect(
			lambda current, total, fraction, message: self._update_cd_metadata_progress(
				progress, current, total, fraction, message
			)
		)
		worker.start()

	@staticmethod
	def _update_cd_metadata_progress(
		dlg: QProgressDialog,
		current: int,
		total: int,
		fraction: float,
		message: str,
	) -> None:
		del current, total
		dlg.setValue(min(1000, int(fraction * 1000)))
		dlg.setLabelText(message)

	def _check_cd_presence(self) -> None:
		if (
			self._cd_rip_service is None
			or self._cd_presence_worker is not None
			and self._cd_presence_worker.isRunning()
		):
			return
		worker = CdPresenceWorker(self._cd_rip_service)
		self._cd_presence_worker = worker
		worker.finished.connect(self._update_cd_presence)
		worker.start()

	def _update_cd_presence(self, present: bool) -> None:
		self._cd_present = present
		self.cd_rip_button.setEnabled(present)
		self.cd_rip_button.setToolTip(
			"CDを取り込む" if present else "音楽CDが挿入されると利用できます"
		)

	def _run_cd_rip(self, disc: CdDisc, request: RipRequest, playlist_id: str | None) -> None:
		if self._cd_rip_service is None:
			return
		total = len(request.tracks)
		dlg = QProgressDialog("CDを取り込み中...", "キャンセル", 0, total * 100, self)
		dlg.setWindowTitle("CDから取り込み")
		dlg.setWindowModality(Qt.WindowModality.WindowModal)
		dlg.setAutoClose(False)
		dlg.setAutoReset(False)
		dlg.show()

		worker = CdRipWorker(self._cd_rip_service, disc, request)
		self._cd_rip_worker = worker

		def _on_progress(index: int, count: int, fraction: float) -> None:
			dlg.setLabelText(f"{index + 1}/{count} 曲目を取り込み中...")
			dlg.setValue(int(index * 100 + fraction * 100))

		def _on_finished(files: tuple[Path, ...]) -> None:
			dlg.close()
			self._finish_cd_rip(request, files, playlist_id)

		def _on_cancelled(completed: tuple[Path, ...]) -> None:
			dlg.close()
			self._finish_cd_rip(request, completed, playlist_id)
			QMessageBox.information(
				self,
				"キャンセル",
				f"取り込みをキャンセルしました。取り込み済み: {len(completed)}曲",
			)

		def _on_failed(msg: str) -> None:
			dlg.close()
			QMessageBox.critical(self, "取り込み失敗", f"CDの取り込みに失敗しました:\n{msg}")

		dlg.canceled.connect(worker.cancel)
		worker.progress.connect(_on_progress)
		worker.finished.connect(_on_finished)
		worker.cancelled.connect(_on_cancelled)
		worker.failed.connect(_on_failed)
		worker.start()

	def _finish_cd_rip(
		self,
		request: RipRequest,
		files: tuple[Path, ...],
		playlist_id: str | None,
	) -> None:
		if not files:
			return
		tracks = tuple(
			Track(
				track_id=str(uuid4()),
				path=str(path),
				title=track.title or path.stem,
				duration_seconds=read_duration_seconds(path),
			)
			for track, path in zip(request.tracks, files)
		)
		if playlist_id is not None:
			for track in tracks:
				self.playlist_service.add_track(playlist_id, track)
			self.playlist_view.refresh()

		album_dir = files[0].parent
		self._registered_folders.add(album_dir.resolve())
		self._reveal_file_tree_path(album_dir, include_descendants=True)
		self._save_registered_folders()
		self._sync_file_tree_roots()
		self._set_file_tree_root(album_dir)
		self._append_tracks(tracks)
		self._update_file_tree_visibility()
		self._show_folder_in_file_tree(album_dir)

	def _load_file_from_tree(self, index: QModelIndex) -> None:
		if not index.isValid() or self.file_system_model.isDir(index):
			return
		path = Path(self.file_system_model.filePath(index))
		if path.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES:
			return
		self._select_file_path(path, autoplay=True)

	def _selected_unregister_paths(self) -> tuple[Path, ...]:
		return tuple(
			Path(self.file_system_model.filePath(index))
			for index in self.file_tree.selectionModel().selectedRows(0)
			if index.isValid()
			and (
				self.file_system_model.isDir(index)
				or (
					Path(self.file_system_model.filePath(index)).is_file()
					and Path(self.file_system_model.filePath(index)).suffix.lower()
					in SUPPORTED_AUDIO_SUFFIXES
				)
			)
		)

	def _selected_audio_paths(self) -> tuple[Path, ...]:
		return tuple(
			path
			for path in self._selected_unregister_paths()
			if path.is_file()
		)

	def _update_delete_button_state(self, *_args) -> None:
		self.delete_file_button.setEnabled(bool(self._selected_unregister_paths()))

	def _filter_file_tree(self, text: str) -> None:
		self._file_tree_filter = text.strip().casefold()
		self._update_file_tree_visibility()
		self._update_expanded_file_tree_branches()

	def _update_expanded_file_tree_branches(self) -> None:
		def visit(parent_index: QModelIndex) -> None:
			self._update_file_tree_children(parent_index)
			for row in range(self.file_system_model.rowCount(parent_index)):
				index = self.file_system_model.index(row, 0, parent_index)
				if (
					self.file_system_model.isDir(index)
					and self.file_tree.isExpanded(index)
				):
					visit(index)

		root_index = self.file_tree.rootIndex()
		visit(root_index)

	def delete_selected_files(self) -> None:
		selected_paths = self._selected_unregister_paths()
		if not selected_paths:
			return

		file_list = "\n".join(f"・{path.name}" for path in selected_paths)
		answer = QMessageBox.warning(
			self,
			"左ペインから登録解除",
			f"選択した{len(selected_paths)}個の項目を左ペインから登録解除します。\n"
			f"{file_list}",
			QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			QMessageBox.StandardButton.No,
		)
		if answer != QMessageBox.StandardButton.Yes:
			return

		normalized_paths = tuple(self._normalize_path(path) for path in selected_paths)
		removed_audio_paths = tuple(
			path
			for path in self._registered_paths
			if any(path == selected or selected in path.parents for selected in normalized_paths)
		)
		self._hidden_file_paths.update(normalized_paths)
		self._registered_paths.difference_update(removed_audio_paths)
		self._registered_folders = {
			folder
			for folder in self._registered_folders
			if not any(
				folder == selected or selected in folder.parents
				for selected in normalized_paths
			)
		}
		self._sync_file_tree_roots()
		self._remove_unregistered_tracks(removed_audio_paths)
		self._save_registered_paths()
		self._save_registered_folders()
		self._update_file_tree_visibility()
		self._hide_paths_from_file_tree(selected_paths)
		self.file_tree.clearSelection()
		self._update_delete_button_state()

	def _update_file_tree_visibility(
		self,
		loaded_path: str | None = None,
		parent_index: QModelIndex | None = None,
	) -> None:
		registered_paths = set(self._registered_paths)
		registered_folders = set(self._registered_folders)
		filter_text = self._file_tree_filter
		if parent_index is None:
			parent_index = self.file_tree.rootIndex()
			if loaded_path:
				loaded_index = self.file_system_model.index(loaded_path)
				if loaded_index.isValid():
					parent_index = loaded_index

		for row in range(self.file_system_model.rowCount(parent_index)):
			index = self.file_system_model.index(row, 0, parent_index)
			path = self._normalize_path(self.file_system_model.filePath(index))
			if path in self._hidden_file_paths:
				is_visible = False
			elif self.file_system_model.isDir(index):
				is_visible = any(
					registered_path == path or path in registered_path.parents
					for registered_path in registered_paths | registered_folders
				)
			else:
				is_visible = path in registered_paths
			if is_visible and filter_text:
				if self.file_system_model.isDir(index):
					is_visible = any(
						filter_text in registered_path.name.casefold()
						and (
							registered_path == path
							or path in registered_path.parents
						)
						for registered_path in registered_paths
					)
				else:
					is_visible = filter_text in path.name.casefold()
			if self.file_tree.isRowHidden(row, parent_index) != (not is_visible):
				self.file_tree.setRowHidden(row, parent_index, not is_visible)

	def _update_expanded_file_tree_visibility(self, index: QModelIndex) -> None:
		if not index.isValid():
			return
		self._update_file_tree_children(index)

	def _update_file_tree_children(self, parent_index: QModelIndex) -> None:
		registered_paths = set(self._registered_paths)
		registered_folders = set(self._registered_folders)
		filter_text = self._file_tree_filter
		for row in range(self.file_system_model.rowCount(parent_index)):
			index = self.file_system_model.index(row, 0, parent_index)
			path = self._normalize_path(self.file_system_model.filePath(index))
			if path in self._hidden_file_paths:
				is_visible = False
			elif self.file_system_model.isDir(index):
				is_visible = any(
					registered_path == path or path in registered_path.parents
					for registered_path in registered_paths | registered_folders
				)
			else:
				is_visible = path in registered_paths
			if is_visible and filter_text:
				is_visible = (
					filter_text in path.name.casefold()
					if not self.file_system_model.isDir(index)
					else any(
						filter_text in registered_path.name.casefold()
						and (registered_path == path or path in registered_path.parents)
						for registered_path in registered_paths
					)
				)
			if self.file_tree.isRowHidden(row, parent_index) != (not is_visible):
				self.file_tree.setRowHidden(row, parent_index, not is_visible)

	def _reveal_file_tree_path(self, path: str | Path, *, include_descendants: bool) -> None:
		normalized = self._normalize_path(path)
		self._hidden_file_paths = {
			hidden
			for hidden in self._hidden_file_paths
			if not (
				hidden == normalized
				or hidden in normalized.parents
				or (include_descendants and normalized in hidden.parents)
			)
		}

	def _show_folder_in_file_tree(self, folder_path: str | Path) -> None:
		# A folder inside an already registered one is nested under it, so without
		# opening its ancestors the addition is invisible.
		self._pending_show_folder = Path(folder_path).resolve()
		self._pending_show_attempts = 4
		self._try_show_pending_folder(finalize=False)
		for delay in (100, 300, 700, 1500):
			QTimer.singleShot(delay, self._try_show_pending_folder)

	def _try_show_pending_folder(self, finalize: bool = True) -> None:
		if self._pending_show_folder is None:
			return
		index = self.file_system_model.index(str(self._pending_show_folder))
		if not index.isValid():
			return
		ancestor = index
		while ancestor.isValid():
			self.file_tree.expand(ancestor)
			ancestor = ancestor.parent()
		self.file_tree.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
		if finalize:
			self._pending_show_attempts -= 1
			if self._pending_show_attempts <= 0:
				self._pending_show_folder = None

	def _on_file_tree_directory_loaded(self, loaded_path: str) -> None:
		self._update_file_tree_visibility(loaded_path)
		if (
			self._pending_show_folder is not None
			and (
				self._pending_show_folder == Path(loaded_path).resolve()
				or self._pending_show_folder in Path(loaded_path).resolve().parents
			)
		):
			self._try_show_pending_folder(finalize=False)

	def _hide_paths_from_file_tree(self, paths: list[Path] | tuple[Path, ...]) -> None:
		for path in paths:
			index = self.file_system_model.index(str(path))
			if index.isValid():
				self.file_tree.setRowHidden(index.row(), index.parent(), True)

	@staticmethod
	def _normalize_path(path: str | Path) -> Path:
		return Path(path).absolute()

	def _remove_unregistered_tracks(self, unregistered_paths: list[Path]) -> None:
		unregistered_path_set = set(unregistered_paths)
		remaining_tracks = tuple(
			track
			for track in self._queue
			if Path(track.path) not in unregistered_path_set
		)
		if len(remaining_tracks) == len(self._queue):
			return

		current_path = (
			Path(self._current_track.path)
			if self._current_track is not None
			else None
		)
		current_was_deleted = (
			current_path is not None and current_path in unregistered_path_set
		)
		deleted_before_current = sum(
			1
			for index, track in enumerate(self._queue)
			if index < self._queue_index
			and Path(track.path) in unregistered_path_set
		)
		self._queue = remaining_tracks
		if not self._queue:
			self.playback_service.stop()
			self.playback_service.clear_loop()
			self._current_track = None
			self._playback_playlist_id = None
			self.file_system_model.set_playing_path(None)
			self.playlist_view.set_playing_track(None, None)
			self._queue_index = -1
			self._duration_seconds = 0.0
			self.track_label.setText("曲が選択されていません")
			self._update_cover_art()
			self._set_playback_status("停止中", is_playing=False)
			self.position_slider.setRange(0, 0)
			self.position_slider.setValue(0)
			self.position_slider.setEnabled(False)
			self.position_label.setText("0:00")
			self.duration_label.setText("--:--")
			self._update_ab_button_labels()
			self._update_loop_button()
			return

		if current_was_deleted:
			self.playback_service.stop()
			self._queue_index = min(self._queue_index, len(self._queue) - 1)
			self._load_current_track(autoplay=False)
		else:
			self._queue_index = min(
				self._queue_index - deleted_before_current,
				len(self._queue) - 1,
			)

	def _set_file_tree_root(self, root_path: str | Path) -> None:
		path_object = Path(root_path).resolve()
		path = str(path_object)
		source_root = path_object.anchor or path
		self._source_file_system_model.setRootPath(source_root)
		self._sync_file_tree_roots()
		self.file_tree.setRootIndex(QModelIndex())
		self.file_root_label.setText(path)
		if path_object.anchor:
			self._drive_roots[path_object.anchor] = path_object
			self._save_drive_roots()
		self._select_drive_for_path(path)
		self._settings.setValue(self._FILE_TREE_ROOT_KEY, path)
		self._settings.sync()

	def _switch_drive(self, drive_root: str) -> None:
		if drive_root:
			root_path = self._drive_root_path(drive_root)
			self._set_file_tree_root(root_path)

	def _drive_root_path(self, drive_root: str) -> Path:
		for folder in sorted(
			self._registered_folders,
			key=lambda value: str(value).casefold(),
		):
			if folder.anchor.casefold() == drive_root.casefold():
				return folder
		for anchor, path in self._drive_roots.items():
			if anchor.casefold() == drive_root.casefold() and path.is_dir():
				return path
		for path in sorted(
			self._registered_paths,
			key=lambda value: str(value).casefold(),
		):
			if path.anchor.casefold() == drive_root.casefold():
				return path.parent
		return Path(drive_root)

	def _load_registered_folders(self) -> set[Path]:
		saved_paths = self._settings.value(self._REGISTERED_FOLDERS_KEY, []) or []
		if isinstance(saved_paths, str):
			saved_paths = [saved_paths]
		return {Path(path).resolve() for path in saved_paths if str(path).strip()}

	def _save_registered_folders(self) -> None:
		self._settings.setValue(
			self._REGISTERED_FOLDERS_KEY,
			[
				str(path)
				for path in sorted(
					self._registered_folders,
					key=lambda value: str(value).casefold(),
				)
			],
		)
		self._settings.sync()

	@staticmethod
	def _common_root(first_path: str | Path, second_path: str | Path) -> Path:
		common_root = Path(first_path).resolve()
		other_path = Path(second_path).resolve()
		while (
			common_root != other_path
			and common_root not in other_path.parents
			and common_root != common_root.parent
		):
			common_root = common_root.parent
		return common_root

	def _load_drive_roots(self) -> dict[str, Path]:
		self._settings.beginGroup(self._DRIVE_ROOTS_GROUP)
		roots = {
			key: Path(value)
			for key in self._settings.childKeys()
			if (value := self._settings.value(key, "", type=str)).strip()
		}
		self._settings.endGroup()
		return roots

	def _save_drive_roots(self) -> None:
		self._settings.beginGroup(self._DRIVE_ROOTS_GROUP)
		self._settings.remove("")
		for anchor, path in self._drive_roots.items():
			self._settings.setValue(anchor, str(path))
		self._settings.endGroup()
		self._settings.sync()

	def _refresh_drive_selector(self) -> None:
		drive_roots = sorted(
			{
				path.anchor
				for path in self._registered_paths
				if path.anchor
			},
			key=str.casefold,
		)
		current_root = self.drive_selector.currentText()
		self.drive_selector.blockSignals(True)
		self.drive_selector.clear()
		self.drive_selector.addItems(drive_roots)
		self.drive_selector.blockSignals(False)
		self.drive_selector.setVisible(len(drive_roots) > 1)
		if current_root in drive_roots:
			self.drive_selector.setCurrentText(current_root)
		elif drive_roots:
			self._select_drive_for_path(self.file_root_label.text())

	def _select_drive_for_path(self, path: str | Path) -> None:
		drive_root = Path(path).anchor
		if drive_root and self.drive_selector.findText(drive_root) >= 0:
			self.drive_selector.blockSignals(True)
			self.drive_selector.setCurrentText(drive_root)
			self.drive_selector.blockSignals(False)

	def _load_duration_cache_records(self) -> dict[str, tuple[int, float | None]]:
		raw_value = self._settings.value(self._DURATION_CACHE_KEY, "", type=str)
		if not raw_value:
			return {}
		try:
			raw_records = json.loads(raw_value)
		except (TypeError, ValueError):
			return {}
		if not isinstance(raw_records, dict):
			return {}

		records: dict[str, tuple[int, float | None]] = {}
		for path, record in raw_records.items():
			if not isinstance(path, str) or not isinstance(record, list):
				continue
			if len(record) != 2 or not isinstance(record[0], int):
				continue
			duration = record[1]
			if duration is not None and not isinstance(duration, (int, float)):
				continue
			records[path] = (record[0], duration)
		return records

	def _valid_duration_cache(self) -> dict[str, float | None]:
		cache: dict[str, float | None] = {}
		for path, (modified_ns, duration) in self._duration_cache_records.items():
			try:
				if Path(path).stat().st_mtime_ns == modified_ns:
					cache[path] = duration
			except OSError:
				continue
		return cache

	def _remember_duration(self, path: str, duration: object) -> None:
		try:
			modified_ns = Path(path).stat().st_mtime_ns
		except OSError:
			return
		if duration is not None and not isinstance(duration, (int, float)):
			return
		self._duration_cache_records[path] = (modified_ns, duration)
		serialized = {
			cached_path: [record[0], record[1]]
			for cached_path, record in self._duration_cache_records.items()
		}
		self._settings.setValue(
			self._DURATION_CACHE_KEY,
			json.dumps(serialized),
		)

	def _save_registered_paths(self) -> None:
		self._settings.setValue(
			self._REGISTERED_PATHS_KEY,
			[
				str(path)
				for path in sorted(
					self._registered_paths,
					key=lambda value: str(value).casefold(),
				)
			],
		)

	def _restore_registered_tracks(self) -> None:
		saved_paths = self._settings.value(self._REGISTERED_PATHS_KEY, []) or []
		if isinstance(saved_paths, str):
			saved_paths = [saved_paths]
		playlist_paths = [
			track.path
			for playlist in self.playlist_service.list_all()
			for track in playlist.tracks
		]
		self._registered_paths = {
			self._normalize_path(path) for path in saved_paths if str(path).strip()
		}
		self._registered_paths.update(
			self._normalize_path(path)
			for path in playlist_paths
			if str(path).strip()
		)
		existing_paths = {
			path
			for path in self._registered_paths
			if path.is_file() and path.suffix.lower() in SUPPORTED_AUDIO_SUFFIXES
		}
		self._registered_paths = existing_paths
		self._registered_folders = {
			folder
			for folder in self._registered_folders
			if any(folder == path or folder in path.parents for path in existing_paths)
		}
		self._sync_file_tree_roots()
		self._save_registered_paths()
		self._save_registered_folders()
		self._settings.remove(self._FILE_TREE_ROOT_KEY)
		if self._registered_folders:
			self._set_file_tree_root(next(iter(self._registered_folders)))
		self._refresh_drive_selector()
		existing_paths = tuple(existing_paths)
		if not existing_paths:
			return

		self._queue = self._tracks_from_paths(existing_paths, read_durations=False)
		self._queue_index = 0
		self._update_file_tree_visibility()

	def _register_tracks(self, tracks: tuple[Track, ...]) -> None:
		self._registered_paths.update(self._normalize_path(track.path) for track in tracks)
		for track in tracks:
			if track.duration_seconds is not None:
				self.file_system_model.set_duration(
					track.path,
					track.duration_seconds,
				)
		self._sync_file_tree_roots()
		self._refresh_drive_selector()
		self._save_registered_paths()

	def _sync_file_tree_roots(self) -> None:
		expanded_paths = self._expanded_file_tree_paths()
		file_roots = {
			path.parent
			for path in self._registered_paths
			if path.is_file()
		}
		self.file_system_model.set_root_paths(self._registered_folders | file_roots)
		if expanded_paths and hasattr(self, "file_tree"):
			QTimer.singleShot(
				0,
				lambda: self._restore_expanded_file_tree_paths(expanded_paths),
			)

	def _expanded_file_tree_paths(self) -> set[Path]:
		if not hasattr(self, "file_tree"):
			return set()

		expanded_paths: set[Path] = set()

		def collect(parent: QModelIndex = QModelIndex()) -> None:
			for row in range(self.file_system_model.rowCount(parent)):
				index = self.file_system_model.index(row, 0, parent)
				if not index.isValid() or not self.file_system_model.isDir(index):
					continue
				if self.file_tree.isExpanded(index):
					expanded_paths.add(
						Path(self.file_system_model.filePath(index)).resolve()
					)
					collect(index)

		collect()
		return expanded_paths

	def _restore_expanded_file_tree_paths(self, paths: set[Path]) -> None:
		for path in paths:
			index = self.file_system_model.index(str(path))
			if index.isValid():
				self.file_tree.expand(index)

	def _tracks_from_paths(
		self,
		paths: tuple[str | Path, ...] | list[str] | set[Path],
		read_durations: bool = True,
	) -> tuple[Track, ...]:
		sorted_paths = sorted(paths, key=lambda path: str(path).casefold())
		return tuple(
			Track(
				track_id=str(uuid4()),
				path=str(path),
				title=Path(path).stem,
				duration_seconds=read_duration_seconds(path)
				if read_durations
				else None,
			)
			for path in sorted_paths
		)

	def load_tracks(
		self,
		tracks: tuple[Track, ...],
		index: int = 0,
		playlist_id: str | None = None,
	) -> None:
		if not tracks or not 0 <= index < len(tracks):
			return
		self._playback_playlist_id = playlist_id
		self._queue = tracks
		self._queue_index = index
		self._register_tracks(tracks)
		self._update_file_tree_visibility()
		self._load_current_track(autoplay=True)

	def _append_tracks(self, tracks: tuple[Track, ...]) -> None:
		if not tracks:
			return

		existing_paths = {Path(track.path) for track in self._queue}
		new_tracks = tuple(
			track for track in tracks if Path(track.path) not in existing_paths
		)
		if not new_tracks:
			return

		if not self._queue:
			self.load_tracks(new_tracks)
			return

		self._queue = self._queue + new_tracks
		self._register_tracks(new_tracks)
		self._update_file_tree_visibility()

	def _expand_file_tree_for_tracks(self) -> None:
		for track in self._queue:
			parent_index = self.file_system_model.index(str(Path(track.path).parent))
			if parent_index.isValid():
				self.file_tree.expand(parent_index)

	def _update_file_tree_selection(self) -> None:
		if self._current_track is None:
			return
		index = self.file_system_model.index(self._current_track.path)
		if index.isValid():
			selection_model = self.file_tree.selectionModel()
			selection_model.clearSelection()
			selection_model.select(
				index,
				QItemSelectionModel.SelectionFlag.ClearAndSelect
				| QItemSelectionModel.SelectionFlag.Rows,
			)
			selection_model.setCurrentIndex(
				index,
				QItemSelectionModel.SelectionFlag.NoUpdate,
			)
			self.file_tree.scrollTo(index)

	def _update_file_tree_path(
		self,
		current: QModelIndex,
		_previous: QModelIndex,
	) -> None:
		if not current.isValid():
			return
		selected_path = Path(self.file_system_model.filePath(current))
		folder_path = (
			selected_path if self.file_system_model.isDir(current) else selected_path.parent
		)
		self.file_root_label.setText(str(folder_path))
		if (
			self.file_system_model.isDir(current)
			or selected_path.suffix.lower() not in SUPPORTED_AUDIO_SUFFIXES
		):
			return

	def _select_file_from_tree(self, index: QModelIndex, autoplay: bool) -> None:
		path = self._normalize_path(self.file_system_model.filePath(index))
		self._select_file_path(path, autoplay)

	def _select_file_path(self, path: str | Path, autoplay: bool) -> None:
		path = self._normalize_path(path)
		if (
			autoplay
			and self._is_playing
			and self._current_track is not None
			and self._normalize_path(self._current_track.path) == path
		):
			return
		track_index = next(
			(
				queue_index
				for queue_index, track in enumerate(self._queue)
				if self._normalize_path(track.path) == path
			),
			None,
		)
		if track_index is None:
			track = Track(
				track_id=str(uuid4()),
				path=str(path),
				title=path.stem,
			)
			self._queue = self._queue + (track,)
			self._register_tracks((track,))
			track_index = len(self._queue) - 1
		else:
			track = self._queue[track_index]
			if track.duration_seconds is None:
				track = replace(
					track,
					duration_seconds=read_duration_seconds(track.path),
				)
				self._queue = (
					*self._queue[:track_index],
					track,
					*self._queue[track_index + 1 :],
				)
				self.file_system_model.set_duration(
					track.path,
					track.duration_seconds,
				)
		if (
			self._current_track is not None
			and self._normalize_path(self._current_track.path) == path
			and not autoplay
		):
			return

		self._playback_playlist_id = None
		self._queue_index = track_index
		self._load_current_track(autoplay=autoplay)

	def _load_current_track(self, autoplay: bool) -> None:
		self._current_track = self._queue[self._queue_index]
		self._record_recent_path(self._current_track.path)
		self.file_system_model.set_playing_path(self._current_track.path)
		self.playlist_view.set_playing_track(
			self._playback_playlist_id,
			self._current_track.track_id,
		)
		self._update_file_tree_selection()
		self._switch_playback_backend(self._current_track)
		self.playback_service.load(self._current_track)
		self.track_label.setText(self._current_track.title)
		self._update_cover_art()
		self._update_ab_button_labels()
		self._update_loop_button()
		self._set_playback_status("読み込み済み", is_playing=False)
		self._is_seeking = False
		self._duration_seconds = 0.0
		self.position_slider.setRange(0, 0)
		self.position_slider.setValue(0)
		self.position_slider.setEnabled(False)
		self.position_label.setText("0:00")
		self.duration_label.setText("--:--")
		if autoplay:
			self.play()

	def _update_cover_art(self) -> None:
		self.cover_art_label.clear()
		self.cover_art_label.setToolTip("")
		self.cover_art_label.hide()
		if self._current_track is None:
			self.cover_art_label.setFixedSize(0, 0)
			return

		path = self._normalize_path(self._current_track.path)
		cache_key = str(path)
		if cache_key not in self._cover_image_cache:
			self._cover_image_cache[cache_key] = read_cover_image(path)
		cover = self._cover_image_cache[cache_key]
		if cover is None:
			self._show_missing_cover_art()
			return

		pixmap = QPixmap()
		if not pixmap.loadFromData(cover):
			self._show_missing_cover_art()
			return
		cover_size = 52
		inner_size = cover_size - 8
		self.cover_art_label.setFixedSize(cover_size, cover_size)
		self.cover_art_label.setPixmap(
			pixmap.scaled(
				inner_size,
				inner_size,
				Qt.AspectRatioMode.KeepAspectRatio,
				Qt.TransformationMode.SmoothTransformation,
			)
		)
		self.cover_art_label.setToolTip("ジャケット画像")
		self.cover_art_label.setVisible(not self._practice_mode)

	def _show_track_details(self) -> None:
		if self._current_track is None:
			return
		TrackDetailsDialog(self._current_track, self).exec()

	def _show_missing_cover_art(self) -> None:
		self.cover_art_label.setFixedSize(52, 52)
		self.cover_art_label.setText("♪")
		self.cover_art_label.setToolTip("ジャケット画像なし")
		self.cover_art_label.setVisible(not self._practice_mode)

	def load_and_play(self, tracks: tuple[Track, ...]) -> None:
		self._selected_playlist_track = None
		self.load_tracks(tuple(tracks), index=0)

	def load_playlist_track_selection(
		self,
		selection: PlaylistTrackSelection,
	) -> None:
		self._selected_playlist_track = None
		self.load_tracks(
			selection.tracks,
			index=selection.index,
			playlist_id=selection.playlist_id,
		)

	def _set_selected_playlist_track(
		self,
		selection: PlaylistTrackSelection | None,
	) -> None:
		self._selected_playlist_track = selection

	@staticmethod
	def _playback_mode_text(mode: PlaybackMode) -> str:
		labels = {
			PlaybackMode.REPEAT_ALL: "再生方法\n全曲ループ",
			PlaybackMode.SHUFFLE: "再生方法\nランダム",
			PlaybackMode.REPEAT_ONE: "再生方法\n1曲ループ",
		}
		return labels[mode]

	def toggle_playback_mode(self) -> None:
		modes = tuple(PlaybackMode)
		mode_index = modes.index(self._playback_mode)
		self._playback_mode = modes[(mode_index + 1) % len(modes)]
		self._update_playback_mode_button()

	def _update_playback_mode_button(self) -> None:
		arts = {
			PlaybackMode.REPEAT_ALL: "repeat_all",
			PlaybackMode.SHUFFLE: "shuffle",
			PlaybackMode.REPEAT_ONE: "repeat_one",
		}
		self.playback_mode_button.set_label(
			self._playback_mode_text(self._playback_mode)
		)
		self.playback_mode_button.set_art(arts[self._playback_mode])

	def _set_playback_status(self, label: str, is_playing: bool) -> None:
		self._is_playing = is_playing
		self.status_label.setText(label)
		self.play_pause_button.set_label("一時停止" if is_playing else "再生")
		self.play_pause_button.set_art("pause" if is_playing else "play")

	def toggle_play_pause(self) -> None:
		if self._selected_playlist_track is not None:
			selected_track = self._selected_playlist_track
			self._selected_playlist_track = None
			self.load_playlist_track_selection(selected_track)
			return
		if self._is_playing:
			self.pause()
		else:
			self.play()

	def play(self) -> None:
		selected_rows = self.file_tree.selectionModel().selectedRows(0)
		if selected_rows:
			selected_path = Path(self.file_system_model.filePath(selected_rows[0]))
			if (
				selected_path.suffix.lower() in SUPPORTED_AUDIO_SUFFIXES
				and (
					self._current_track is None
					or self._normalize_path(self._current_track.path)
					!= self._normalize_path(selected_path)
				)
			):
				self._select_file_path(selected_path, autoplay=False)
		if self._current_track is None:
			return
		backend_track = getattr(self.playback_service.backend, "current_track", None)
		if (
			backend_track is None
			or self._normalize_path(backend_track.path)
			!= self._normalize_path(self._current_track.path)
		):
			restore_position = self._pending_restore_position
			self._load_current_track(autoplay=False)
			if restore_position is not None:
				self.playback_service.seek(restore_position)
			self._pending_restore_position = None
		self.playback_service.play()
		self._set_playback_status("再生中", is_playing=True)

	def pause(self) -> None:
		if self._current_track is None:
			return
		self.playback_service.pause()
		self._set_playback_status("一時停止", is_playing=False)

	def stop(self) -> None:
		self.playback_service.stop()
		self._set_playback_status("停止中", is_playing=False)

	def seek_backward(self) -> None:
		self._seek_relative(-SEEK_STEP_SECONDS)

	def seek_forward(self) -> None:
		self._seek_relative(SEEK_STEP_SECONDS)

	def _seek_relative(self, offset_seconds: float) -> None:
		self._seek_to(self.playback_service.position_seconds + offset_seconds)

	def _seek_to(self, position_seconds: float) -> None:
		if self._current_track is None:
			return
		position = max(0.0, position_seconds)
		if self._duration_seconds > 0:
			position = min(position, self._duration_seconds)
		if self._try_seek(position):
			self.position_slider.setValue(round(position * SEEK_SCALE))
			self.position_label.setText(self._format_time(position))

	def _try_seek(self, position: float) -> bool:
		was_playing = self._is_playing
		try:
			self.playback_service.seek(position)
		except PlaybackBackendError:
			return False
		if was_playing:
			self.play()
		return True

	def previous_track(self) -> None:
		if (
			self._queue_index == 0
			or self._current_position_for_action() >= PREVIOUS_TRACK_RESTART_SECONDS
		):
			self._seek_to(0.0)
			return
		self._queue_index -= 1
		self._load_current_track(autoplay=True)

	def next_track(self) -> None:
		self._advance_track(automatic=False)

	def _advance_track(self, automatic: bool) -> None:
		if not self._queue:
			return

		if automatic and self._playback_mode is PlaybackMode.REPEAT_ONE:
			self._restart_current_track()
			return

		if self._playback_mode is PlaybackMode.SHUFFLE:
			if len(self._queue) == 1:
				next_index = self._queue_index
			else:
				candidate_indices = [
					index
					for index in range(len(self._queue))
					if index != self._queue_index
				]
				next_index = random.choice(candidate_indices)
		elif self._queue_index + 1 < len(self._queue):
			next_index = self._queue_index + 1
		elif self._playback_mode is PlaybackMode.REPEAT_ALL:
			next_index = 0
		else:
			return

		self._queue_index = next_index
		self._load_current_track(autoplay=True)

	def _restart_current_track(self) -> None:
		if self._current_track is None:
			return
		self._load_current_track(autoplay=True)

	def _start_seeking(self) -> None:
		self._is_seeking = True

	def _preview_seek(self, slider_value: int) -> None:
		position = slider_value / SEEK_SCALE
		self.position_label.setText(self._format_time(position))

	def _finish_seeking(self) -> None:
		self._is_seeking = False
		if self._current_track is None:
			return

		position = self.position_slider.sliderPosition() / SEEK_SCALE
		if self._try_seek(position):
			self.position_label.setText(self._format_time(position))

	def _current_position_for_action(self) -> float:
		if self._is_seeking:
			return self.position_slider.value() / SEEK_SCALE

		return self.playback_service.position_seconds

	@staticmethod
	def _set_ab_button(
		button: IconButton,
		label: str,
		position: float | None,
	) -> None:
		if position is None:
			button.set_label(label)
			button.set_caption("")
			return
		time_text = MainWindow._format_time(position)
		button.set_label(f"{label} {time_text}")
		button.set_caption(time_text)

	def _update_position_markers(self) -> None:
		state = self.playback_service.state
		self.position_slider.set_markers(
			state.a_point_seconds,
			state.b_point_seconds,
			self._duration_seconds,
		)

	def _update_ab_button_labels(self) -> None:
		state = self.playback_service.state
		self._set_ab_button(self.set_a_button, "A設定", state.a_point_seconds)
		self._set_ab_button(self.set_b_button, "B設定", state.b_point_seconds)
		self._update_position_markers()

	def _update_loop_button(self) -> None:
		state = self.playback_service.state
		has_loop_points = (
			state.a_point_seconds is not None
			and state.b_point_seconds is not None
		)
		self.loop_button.setEnabled(has_loop_points)
		if state.loop_enabled:
			self.loop_button.set_label("A/B解除")
		else:
			self.loop_button.set_label("A/Bループ開始")

	def set_a(self) -> None:
		if self._current_track is not None:
			self.playback_service.set_a(self._current_position_for_action())
			self._update_ab_button_labels()
			self._update_loop_button()

	def set_b(self) -> None:
		if self._current_track is not None:
			self.playback_service.set_b(self._current_position_for_action())
			self._update_ab_button_labels()
			self._update_loop_button()

	def _update_position(self) -> None:
		if self._current_track is None:
			return

		duration = self.playback_service.duration_seconds
		if duration is not None and duration > 0:
			self._set_duration(duration)

		if self._is_seeking:
			return

		position = self.playback_service.position_seconds
		if (
			self._is_playing
			and not self.playback_service.state.loop_enabled
			and self._duration_seconds > 0
			and position >= max(0.0, self._duration_seconds - 0.05)
		):
			self._advance_track(automatic=True)
			return
		if self._duration_seconds > 0:
			position = min(position, self._duration_seconds)

		self.position_slider.blockSignals(True)
		self.position_slider.setValue(round(position * SEEK_SCALE))
		self.position_slider.blockSignals(False)
		self.position_label.setText(self._format_time(position))

	def _set_duration(self, duration_seconds: float) -> None:
		self._duration_seconds = max(0.0, duration_seconds)
		self._update_current_track_duration(self._duration_seconds)
		maximum = round(self._duration_seconds * SEEK_SCALE)

		if self.position_slider.maximum() != maximum:
			self.position_slider.setRange(0, maximum)

		self.position_slider.setEnabled(maximum > 0)
		self.duration_label.setText(self._format_time(self._duration_seconds))
		self._update_position_markers()

	def _update_current_track_duration(self, duration_seconds: float) -> None:
		if self._current_track is None or self._current_track.duration_seconds == duration_seconds:
			return

		self._current_track = replace(
			self._current_track,
			duration_seconds=duration_seconds,
		)
		tracks = list(self._queue)
		if 0 <= self._queue_index < len(tracks):
			tracks[self._queue_index] = self._current_track
			self._queue = tuple(tracks)
		self.file_system_model.set_duration(
			self._current_track.path,
			duration_seconds,
		)

	@staticmethod
	def _format_time(seconds: float | None) -> str:
		return format_duration(seconds)

	def toggle_loop(self) -> None:
		if self._current_track is None:
			return
		if self.playback_service.state.loop_enabled:
			self.clear_loop()
		else:
			self.playback_service.enable_loop()
			self._update_loop_button()

	def clear_loop(self) -> None:
		if self._current_track is not None:
			self.playback_service.clear_loop()
			self._update_ab_button_labels()
			self._update_loop_button()

	def _speed_from_slider(self, slider_value: int):
		return MIN_PLAYBACK_SPEED + PLAYBACK_SPEED_STEP * slider_value

	def _update_speed_label(self, slider_value: int) -> None:
		speed = self._speed_from_slider(slider_value)
		self.speed_current_label.setText(f"{speed:.2f}x")

	def change_speed(self, slider_value: int) -> None:
		speed = self._speed_from_slider(slider_value)
		self._update_speed_label(slider_value)
		self.playback_service.set_speed(speed)

	def change_volume(self, slider_value: int) -> None:
		self.volume_value_label.setText(str(slider_value))
		if self._muted:
			self._muted = False
			self._update_mute_button()
		self._apply_volume()

	def _apply_volume(self) -> None:
		volume = 0.0 if self._muted else float(self.volume_slider.value())
		self.playback_service.set_volume(volume)

	def _toggle_mute(self) -> None:
		self._muted = not self._muted
		self._update_mute_button()
		self._apply_volume()

	def _update_mute_button(self) -> None:
		if self._muted:
			self.volume_mute_button.set_art("volume_mute_on")
			self.volume_mute_button.set_label("ミュート解除")
		else:
			self.volume_mute_button.set_art("volume_mute")
			self.volume_mute_button.set_label("ミュート")

	# ------------------------------------------------------------------
	# 音源分離
	# ------------------------------------------------------------------

	def _show_playlist_context_menu(self, pos) -> None:
		if self._separation_service is None:
			return
		selection = self.playlist_view.selected_track_selection()
		if selection is None:
			return
		track = selection.tracks[selection.index]

		has_stems = self._separation_service.has_stems(track.track_id)
		menu = QMenu(self)
		separate_action = menu.addAction("音源を分離")
		separate_action.setEnabled(not has_stems)
		delete_action = menu.addAction("分離キャッシュを削除")
		delete_action.setEnabled(has_stems)

		action = menu.exec(self.playlist_view.mapToGlobal(pos))
		if action == separate_action:
			self._request_separation(track)
		elif action == delete_action:
			self._separation_service.delete_stems(track.track_id)
			QMessageBox.information(
				self, "削除完了", f"{track.title} の分離キャッシュを削除しました。"
			)

	def _request_separation(self, track) -> None:
		if self._separation_service is None:
			return
		if not self._separation_service.is_env_ready():
			reply = QMessageBox.question(
				self,
				"Demucs 環境のセットアップ",
				"音源分離には Demucs 環境が必要です（約600MBのダウンロード）。\n"
				"セットアップしますか？",
				QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
			)
			if reply != QMessageBox.StandardButton.Yes:
				return
			self._start_env_setup(lambda: self._start_separation(track))
		else:
			self._start_separation(track)

	def _start_env_setup(self, on_done) -> None:
		if self._separation_service is None:
			return
		dlg = QProgressDialog("Demucs 環境を構築中...", None, 0, 0, self)
		dlg.setWindowTitle("セットアップ中")
		dlg.setWindowModality(Qt.WindowModality.WindowModal)
		dlg.setCancelButton(None)
		dlg.show()

		worker = EnvSetupWorker(self._separation_service)
		self._env_setup_worker = worker

		def _on_finished():
			dlg.close()
			on_done()

		def _on_failed(msg: str):
			dlg.close()
			QMessageBox.critical(
				self, "セットアップ失敗", f"Demucs 環境の構築に失敗しました:\n{msg}"
			)

		worker.progress.connect(dlg.setLabelText)
		worker.finished.connect(_on_finished)
		worker.failed.connect(_on_failed)
		worker.start()

	def _start_separation(self, track) -> None:
		if self._separation_service is None:
			return
		dlg = QProgressDialog(f"{track.title} を分離中...", None, 0, 0, self)
		dlg.setWindowTitle("音源分離中")
		dlg.setWindowModality(Qt.WindowModality.WindowModal)
		dlg.setCancelButton(None)
		dlg.show()

		worker = SeparationWorker(self._separation_service, track)
		self._separation_worker = worker

		def _on_finished(track_id: str):
			dlg.close()
			self.playlist_view.update_stem_status(track_id, True)
			QMessageBox.information(self, "分離完了", f"{track.title} の音源分離が完了しました。")

		def _on_failed(track_id: str, msg: str):
			dlg.close()
			QMessageBox.critical(self, "分離失敗", f"音源分離に失敗しました:\n{msg}")

		worker.progress.connect(dlg.setLabelText)
		worker.finished.connect(_on_finished)
		worker.failed.connect(_on_failed)
		worker.start()

	# ------------------------------------------------------------------
	# ステム再生
	# ------------------------------------------------------------------

	def _on_stem_volume_changed(self, stem_name: str, value: int) -> None:
		self._stem_volume_values[stem_name] = value / 100.0
		if self._stem_backend is not None:
			self._stem_backend.set_stem_volume(stem_name, value / 100.0)

	def _open_stem_volume_dialog(self) -> None:
		if not hasattr(self, "_stem_volume_dialog") or self._stem_volume_dialog is None:
			self._stem_volume_dialog = StemVolumeDialog(self)
			self._stem_volume_dialog.connect_volume_changed(self._on_stem_volume_changed)
		if self._stem_backend is not None:
			self._stem_volume_dialog.set_volumes(
				self._stem_backend.stem_volumes or self._stem_volume_values
			)
		self._stem_volume_dialog.show()
		self._stem_volume_dialog.raise_()
		self._stem_volume_dialog.activateWindow()

	def _switch_playback_backend(self, track: Track) -> None:
		from ore_music_player.infrastructure.audio.playback_backend import (
			LibMpvPlaybackBackend,
		)

		use_stem = (
			self._separation_service is not None
			and self._stem_backend is not None
			and self._separation_service.has_stems(track.track_id)
		)
		if use_stem:
			if self.playback_service.backend is not self._stem_backend:
				self.playback_service.backend.stop()
			self.playback_service.backend = self._stem_backend
			self._apply_stem_volume_values()
			self._stem_volume_button.setVisible(True)
			if hasattr(self, "_stem_volume_dialog") and self._stem_volume_dialog is not None:
				self._stem_volume_dialog.set_volumes(self._stem_volume_values)
		else:
			if self.playback_service.backend is not self._mpv_backend:
				self.playback_service.backend.stop()
			if not isinstance(self.playback_service.backend, LibMpvPlaybackBackend):
				self.playback_service.backend = self._mpv_backend
			self._stem_volume_button.setVisible(False)
