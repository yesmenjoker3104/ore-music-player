from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ore_music_player.infrastructure.cdrip.acoustid import (
    ACOUSTID_APP_TARGET,
    ACOUSTID_USER_TARGET,
)
from ore_music_player.infrastructure.windows_credentials import (
    WindowsCredentialError,
    delete_credential,
    load_credential,
    save_credential,
)


class AcoustIdSettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("AcoustID設定")
        self.setMinimumWidth(500)

        self.app_key_edit = QLineEdit(self)
        self.app_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_key_edit = QLineEdit(self)
        self.user_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        credential_error: str | None = None
        try:
            app_saved = load_credential(ACOUSTID_APP_TARGET) is not None
            user_saved = load_credential(ACOUSTID_USER_TARGET) is not None
        except WindowsCredentialError as exc:
            app_saved = False
            user_saved = False
            credential_error = str(exc)
        if app_saved:
            self.app_key_edit.setPlaceholderText("登録済み（変更時のみ入力）")
        if user_saved:
            self.user_key_edit.setPlaceholderText("登録済み（変更時のみ入力）")

        description = QLabel(
            "キーはWindows資格情報マネージャーに保存され、音響指紋検索時に"
            "AcoustIDへ送信されます。音声そのものは送信されません。\n"
            "アプリケーションキーとユーザーキーの両方が必要です。",
            self,
        )
        description.setWordWrap(True)

        links = QHBoxLayout()
        app_link = QPushButton("アプリケーションキーを取得", self)
        app_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://acoustid.org/new-application"))
        )
        user_link = QPushButton("ユーザーキーを確認", self)
        user_link.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://acoustid.org/api-key"))
        )
        links.addWidget(app_link)
        links.addWidget(user_link)

        form = QFormLayout()
        form.addRow("アプリケーションキー", self.app_key_edit)
        form.addRow("ユーザーキー", self.user_key_edit)

        clear_button = QPushButton("保存済みキーを削除", self)
        clear_button.clicked.connect(self._clear_credentials)
        self.status_label = QLabel(
            credential_error
            or ("利用可能" if app_saved and user_saved else "未設定"),
            self,
        )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(description)
        layout.addLayout(form)
        layout.addLayout(links)
        layout.addWidget(clear_button)
        layout.addWidget(self.status_label)
        layout.addWidget(buttons)

    def _save(self) -> None:
        app_key = self.app_key_edit.text().strip()
        user_key = self.user_key_edit.text().strip()
        try:
            existing_app = load_credential(ACOUSTID_APP_TARGET)
            existing_user = load_credential(ACOUSTID_USER_TARGET)
            final_app = app_key or existing_app
            final_user = user_key or existing_user
            if not final_app or not final_user:
                QMessageBox.warning(
                    self,
                    "AcoustID設定",
                    "アプリケーションキーとユーザーキーの両方を入力してください。",
                )
                return
            if app_key:
                save_credential(ACOUSTID_APP_TARGET, app_key)
            if user_key:
                save_credential(ACOUSTID_USER_TARGET, user_key)
        except WindowsCredentialError as exc:
            QMessageBox.critical(self, "AcoustID設定", str(exc))
            return
        QMessageBox.information(
            self,
            "AcoustID設定",
            "キーをWindows資格情報マネージャーに保存しました。",
        )
        self.accept()

    def _clear_credentials(self) -> None:
        answer = QMessageBox.question(
            self,
            "AcoustID設定",
            "保存済みのAcoustIDキーを削除しますか？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_credential(ACOUSTID_APP_TARGET)
            delete_credential(ACOUSTID_USER_TARGET)
        except WindowsCredentialError as exc:
            QMessageBox.critical(self, "AcoustID設定", str(exc))
            return
        self.app_key_edit.clear()
        self.user_key_edit.clear()
        self.app_key_edit.setPlaceholderText("")
        self.user_key_edit.setPlaceholderText("")
        self.status_label.setText("未設定")
