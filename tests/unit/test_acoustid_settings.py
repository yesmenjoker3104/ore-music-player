from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from ore_music_player.infrastructure.cdrip.acoustid import (
    ACOUSTID_APP_TARGET,
    ACOUSTID_USER_TARGET,
)
from ore_music_player.ui.acoustid_settings_dialog import AcoustIdSettingsDialog


@pytest.fixture(scope="module")
def qt_application() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    return application


def test_settings_saves_keys_in_windows_credential_manager(
    qt_application: QApplication,
) -> None:
    with (
        patch(
            "ore_music_player.ui.acoustid_settings_dialog.load_credential",
            return_value=None,
        ),
        patch(
            "ore_music_player.ui.acoustid_settings_dialog.save_credential"
        ) as save,
        patch.object(QMessageBox, "information"),
    ):
        dialog = AcoustIdSettingsDialog()
        dialog.app_key_edit.setText("app-key")
        dialog.user_key_edit.setText("user-key")
        dialog._save()

    assert save.call_args_list == [
        ((ACOUSTID_APP_TARGET, "app-key"),),
        ((ACOUSTID_USER_TARGET, "user-key"),),
    ]
    dialog.close()
    qt_application.processEvents()


def test_settings_deletes_saved_keys(qt_application: QApplication) -> None:
    with (
        patch(
            "ore_music_player.ui.acoustid_settings_dialog.load_credential",
            return_value="saved",
        ),
        patch(
            "ore_music_player.ui.acoustid_settings_dialog.delete_credential"
        ) as delete,
        patch.object(
            QMessageBox,
            "question",
            return_value=QMessageBox.StandardButton.Yes,
        ),
    ):
        dialog = AcoustIdSettingsDialog()
        dialog._clear_credentials()

    assert delete.call_args_list == [
        ((ACOUSTID_APP_TARGET,),),
        ((ACOUSTID_USER_TARGET,),),
    ]
    assert dialog.status_label.text() == "未設定"
    dialog.close()
    qt_application.processEvents()
