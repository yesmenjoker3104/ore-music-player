from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ore_music_player.application.cd_rip_service import (
    SUPPORTED_BITRATES_KBPS,
    CdDisc,
    RipRequest,
    RipTrack,
)

NO_PLAYLIST_LABEL = "追加しない"
_THUMBNAIL_SIZE = 160


class CdRipDialog(QDialog):
    metadata_refresh_requested = Signal()

    def __init__(
        self,
        disc: CdDisc,
        playlists: tuple[tuple[str, str], ...],
        default_output_dir: Path,
        default_bitrate_kbps: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("CDから取り込み")
        self.setMinimumWidth(560)
        self._disc = disc

        self.album_edit = QLineEdit(disc.album, self)
        self.artist_edit = QLineEdit(disc.artist, self)

        self.output_edit = QLineEdit(str(default_output_dir), self)
        browse_button = QPushButton("参照...", self)
        browse_button.clicked.connect(self._browse_output_dir)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output_edit)
        output_row.addWidget(browse_button)

        self.bitrate_combo = QComboBox(self)
        for bitrate in SUPPORTED_BITRATES_KBPS:
            self.bitrate_combo.addItem(f"{bitrate} kbps", bitrate)
        self.bitrate_combo.setCurrentIndex(
            max(0, self.bitrate_combo.findData(default_bitrate_kbps))
        )

        self.playlist_combo = QComboBox(self)
        self.playlist_combo.addItem(NO_PLAYLIST_LABEL, None)
        for playlist_id, name in playlists:
            self.playlist_combo.addItem(name, playlist_id)

        form = QFormLayout()
        form.addRow("アルバム", self.album_edit)
        form.addRow("アーティスト", self.artist_edit)
        form.addRow("保存先", output_row)
        form.addRow("ビットレート", self.bitrate_combo)
        form.addRow("プレイリストに追加", self.playlist_combo)

        self.track_table = self._build_track_table(disc)

        self.cover_label = self._build_cover_label(disc.cover)
        top = QHBoxLayout()
        top.addWidget(self.cover_label)
        top.addLayout(form, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.import_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.import_button.setText("取り込み")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        self.refresh_button = buttons.addButton(
            "メタ情報を再取得",
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.refresh_button.clicked.connect(self.metadata_refresh_requested.emit)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        self.metadata_message = QLabel(self)
        self.metadata_message.setWordWrap(True)
        self._set_metadata_message(disc.metadata_error)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.metadata_message)
        layout.addWidget(self.track_table)
        layout.addWidget(buttons)

        self._rip_request: RipRequest | None = None

    def _build_cover_label(self, cover: bytes | None) -> QLabel:
        label = QLabel(self)
        label.setFixedSize(_THUMBNAIL_SIZE, _THUMBNAIL_SIZE)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = QPixmap()
        if cover and pixmap.loadFromData(cover):
            label.setPixmap(
                pixmap.scaled(
                    _THUMBNAIL_SIZE,
                    _THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            label.setText("ジャケット\nなし")
        return label

    def _build_track_table(self, disc: CdDisc) -> QTableWidget:
        table = QTableWidget(len(disc.toc.tracks), 5, self)
        table.setHorizontalHeaderLabels(["取り込む", "#", "タイトル", "アーティスト", "アルバム"])
        table.verticalHeader().setVisible(False)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for row, (track, title) in enumerate(zip(disc.toc.tracks, disc.track_titles)):
            check = QCheckBox(self)
            check.setChecked(True)
            table.setCellWidget(row, 0, check)
            number_item = QTableWidgetItem(str(track.number))
            number_item.setFlags(number_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 1, number_item)
            table.setItem(row, 2, QTableWidgetItem(title))
            table.setItem(
                row,
                3,
                QTableWidgetItem(
                    _track_override(
                        disc.track_artists[row] if row < len(disc.track_artists) else "",
                        disc.artist,
                    )
                ),
            )
            table.setItem(
                row,
                4,
                QTableWidgetItem(
                    _track_override(
                        disc.track_albums[row] if row < len(disc.track_albums) else "",
                        disc.album,
                    )
                ),
            )
        return table

    def update_disc(self, disc: CdDisc) -> None:
        self._disc = disc
        self.album_edit.setText(disc.album)
        self.artist_edit.setText(disc.artist)
        self._update_cover(disc.cover)
        for row, title in enumerate(disc.track_titles):
            self.track_table.setItem(row, 2, QTableWidgetItem(title))
            self.track_table.setItem(
                row,
                3,
                QTableWidgetItem(
                    _track_override(
                        disc.track_artists[row] if row < len(disc.track_artists) else "",
                        disc.artist,
                    )
                ),
            )
            self.track_table.setItem(
                row,
                4,
                QTableWidgetItem(
                    _track_override(
                        disc.track_albums[row] if row < len(disc.track_albums) else "",
                        disc.album,
                    )
                ),
            )
        self._set_metadata_message(disc.metadata_error)

    def set_metadata_refreshing(self, refreshing: bool) -> None:
        self.refresh_button.setEnabled(not refreshing)
        self.refresh_button.setText("再取得中..." if refreshing else "メタ情報を再取得")
        self.import_button.setEnabled(not refreshing)

    def disc(self) -> CdDisc:
        return self._disc

    def _set_metadata_message(self, error: str | None) -> None:
        self.metadata_message.setText(
            f"メタデータを取得できませんでした。既定の名前を使用します:\n{error}"
            if error
            else ""
        )
        self.metadata_message.setVisible(bool(error))

    def _update_cover(self, cover: bytes | None) -> None:
        pixmap = QPixmap()
        if cover and pixmap.loadFromData(cover):
            self.cover_label.setPixmap(
                pixmap.scaled(
                    _THUMBNAIL_SIZE,
                    _THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            self.cover_label.clear()
            self.cover_label.setText("ジャケット\nなし")

    def _browse_output_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "保存先フォルダを選択", self.output_edit.text()
        )
        if directory:
            self.output_edit.setText(directory)

    def _on_accept(self) -> None:
        tracks: list[RipTrack] = []
        for row, track in enumerate(self._disc.toc.tracks):
            check = self.track_table.cellWidget(row, 0)
            if not isinstance(check, QCheckBox) or not check.isChecked():
                continue
            title_item = self.track_table.item(row, 2)
            title = title_item.text().strip() if title_item is not None else ""
            artist_item = self.track_table.item(row, 3)
            album_item = self.track_table.item(row, 4)
            tracks.append(
                RipTrack(
                    number=track.number,
                    title=title,
                    artist=artist_item.text().strip() if artist_item is not None else "",
                    album=album_item.text().strip() if album_item is not None else "",
                )
            )

        if not tracks:
            QMessageBox.warning(self, "CDから取り込み", "取り込むトラックを選択してください。")
            return
        output_dir = self.output_edit.text().strip()
        if not output_dir:
            QMessageBox.warning(self, "CDから取り込み", "保存先フォルダを指定してください。")
            return

        self._rip_request = RipRequest(
            tracks=tuple(tracks),
            album=self.album_edit.text().strip(),
            artist=self.artist_edit.text().strip(),
            output_dir=Path(output_dir),
            bitrate_kbps=self.bitrate_combo.currentData(),
        )
        self.accept()

    def rip_request(self) -> RipRequest | None:
        return self._rip_request

    def selected_playlist_id(self) -> str | None:
        return self.playlist_combo.currentData()


def _track_override(value: str, default: str) -> str:
    return value if value.strip() and value.strip() != default.strip() else ""
