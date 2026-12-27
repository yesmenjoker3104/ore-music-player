from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
	QDialog,
	QDialogButtonBox,
	QFormLayout,
	QHBoxLayout,
	QLabel,
	QLineEdit,
	QVBoxLayout,
	QWidget,
)

from ore_music_player.domain.models import Track
from ore_music_player.infrastructure.audio.metadata import (
	read_cover_image,
	read_duration_seconds,
	read_track_metadata,
)
from ore_music_player.ui.utils import format_duration


class TrackDetailsDialog(QDialog):
	def __init__(self, track: Track, parent: QWidget | None = None) -> None:
		super().__init__(parent)
		self.setWindowTitle("曲の詳細")
		self.setMinimumWidth(520)

		cover = read_cover_image(track.path)
		metadata = read_track_metadata(track.path)
		duration = track.duration_seconds
		if duration is None:
			duration = read_duration_seconds(track.path)

		cover_label = QLabel(self)
		cover_label.setFixedSize(220, 220)
		cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
		cover_label.setStyleSheet(
			"QLabel {"
			" background: #17130f;"
			" color: #8b6d50;"
			" border: 1px solid #6f5137;"
			" border-radius: 14px;"
			" font-size: 76px;"
			"}"
		)
		pixmap = QPixmap()
		if cover and pixmap.loadFromData(cover):
			cover_label.setPixmap(
				pixmap.scaled(
					208,
					208,
					Qt.AspectRatioMode.KeepAspectRatio,
					Qt.TransformationMode.SmoothTransformation,
				)
			)
		else:
			cover_label.setText("♪")

		form = QFormLayout()
		form.addRow("曲名", self._field(metadata.title))
		form.addRow("アーティスト", self._field(metadata.artist or "不明"))
		form.addRow("アルバム", self._field(metadata.album or "不明"))
		form.addRow("再生時間", self._field(format_duration(duration)))
		form.addRow("形式", self._field(metadata.format_name))
		form.addRow(
			"ビットレート",
			self._field(
				f"{metadata.bitrate_kbps} kbps"
				if metadata.bitrate_kbps is not None
				else "不明"
			),
		)
		form.addRow(
			"サンプリングレート",
			self._field(
				f"{metadata.sample_rate_hz} Hz"
				if metadata.sample_rate_hz is not None
				else "不明"
			),
		)

		path_field = self._field(str(Path(track.path).resolve()))
		form.addRow("ファイル", path_field)

		content = QHBoxLayout()
		content.addWidget(cover_label)
		content.addLayout(form, 1)

		buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
		buttons.rejected.connect(self.reject)

		layout = QVBoxLayout(self)
		layout.addLayout(content)
		layout.addWidget(buttons)

	@staticmethod
	def _field(value: str) -> QLineEdit:
		field = QLineEdit(value)
		field.setReadOnly(True)
		field.setCursorPosition(0)
		return field
