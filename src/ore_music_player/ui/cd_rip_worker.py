from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ore_music_player.application.cd_rip_service import (
    CdDisc,
    CdRipCancelled,
    CdRipService,
    RipRequest,
)


class CdReadWorker(QThread):
    progress = Signal(int, int, float, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, service: CdRipService, drive: str) -> None:
        super().__init__()
        self._service = service
        self._drive = drive

    def run(self) -> None:
        try:
            self.finished.emit(
                self._service.read_disc(
                    self._drive,
                    on_progress=self.progress.emit,
                )
            )
        except Exception as exc:
            self.failed.emit(str(exc))


class CdMetadataWorker(QThread):
    progress = Signal(int, int, float, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, service: CdRipService, disc: CdDisc) -> None:
        super().__init__()
        self._service = service
        self._disc = disc

    def run(self) -> None:
        try:
            self.finished.emit(
                self._service.refresh_metadata(
                    self._disc,
                    on_progress=self.progress.emit,
                )
            )
        except Exception as exc:
            self.failed.emit(str(exc))


class CdRipWorker(QThread):
    progress = Signal(int, int, float)
    finished = Signal(object)
    cancelled = Signal(object)
    failed = Signal(str)

    def __init__(self, service: CdRipService, disc: CdDisc, request: RipRequest) -> None:
        super().__init__()
        self._service = service
        self._disc = disc
        self._request = request
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            files: tuple[Path, ...] = self._service.rip(
                self._disc,
                self._request,
                cancel_event=self._cancel,
                on_progress=self.progress.emit,
            )
            self.finished.emit(files)
        except CdRipCancelled as exc:
            self.cancelled.emit(exc.completed)
        except Exception as exc:
            self.failed.emit(str(exc))


class CdPresenceWorker(QThread):
	finished = Signal(bool)

	def __init__(self, service: CdRipService) -> None:
		super().__init__()
		self._service = service

	def run(self) -> None:
		try:
			present = self._service.has_readable_disc()
		except Exception:
			present = False
		self.finished.emit(present)
