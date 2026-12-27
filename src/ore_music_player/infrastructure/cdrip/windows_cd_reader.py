from __future__ import annotations

import ctypes
import functools
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes

from ore_music_player.application.ports import CdReadError, CdTextMetadata
from ore_music_player.domain.cd_toc import CdToc, CdTrack

_DRIVE_CDROM = 5
_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x1
_FILE_SHARE_WRITE = 0x2
_OPEN_EXISTING = 3

_IOCTL_CDROM_READ_TOC = 0x00024000
_IOCTL_CDROM_READ_TOC_EX = 0x00024054
_IOCTL_CDROM_RAW_READ = 0x0002403E
_CD_TEXT_FORMAT = 0x05
_TRACK_MODE_CDDA = 2
_RAW_SECTOR_BYTES = 2352
_SECTOR_BYTES_2048 = 2048
_LEADOUT_TRACK_NUMBER = 0xAA
_DATA_TRACK_CONTROL_BIT = 0x04
_MAX_TRACK_ENTRIES = 100
_MAX_CD_TEXT_BYTES = 65536


class _TrackData(ctypes.Structure):
    _fields_ = [
        ("Reserved", ctypes.c_ubyte),
        ("ControlAdr", ctypes.c_ubyte),
        ("TrackNumber", ctypes.c_ubyte),
        ("Reserved1", ctypes.c_ubyte),
        ("Address", ctypes.c_ubyte * 4),
    ]


class _CdromToc(ctypes.Structure):
    _fields_ = [
        ("Length", ctypes.c_ushort),
        ("FirstTrack", ctypes.c_ubyte),
        ("LastTrack", ctypes.c_ubyte),
        ("TrackData", _TrackData * _MAX_TRACK_ENTRIES),
    ]


class _RawReadInfo(ctypes.Structure):
    _fields_ = [
        ("DiskOffset", ctypes.c_longlong),
        ("SectorCount", ctypes.c_ulong),
        ("TrackMode", ctypes.c_int),
    ]


class _ReadTocEx(ctypes.Structure):
    _fields_ = [
        ("Format", ctypes.c_ubyte),
        ("SessionTrack", ctypes.c_ubyte),
        ("Reserved2", ctypes.c_ubyte),
        ("Reserved3", ctypes.c_ubyte),
    ]


@functools.cache
def _kernel32() -> ctypes.WinDLL:
    # Loaded lazily so that importing this module on other platforms stays safe.
    _require_windows()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.GetLogicalDrives.restype = wintypes.DWORD
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    return kernel32


def _require_windows() -> None:
    if sys.platform != "win32":
        raise CdReadError("CDの読み取りは Windows でのみ対応しています")


def _msf_to_lba(address: ctypes.Array[ctypes.c_ubyte]) -> int:
    minutes, seconds, frames = address[1], address[2], address[3]
    return (minutes * 60 + seconds) * 75 + frames - 150


class _DriveHandle:
    def __init__(self, drive: str) -> None:
        self._path = f"\\\\.\\{drive}"
        self._handle: int | None = None

    def __enter__(self) -> ctypes.c_void_p:
        handle = _kernel32().CreateFileW(
            self._path,
            ctypes.c_ulong(_GENERIC_READ),
            _FILE_SHARE_READ | _FILE_SHARE_WRITE,
            None,
            _OPEN_EXISTING,
            0,
            None,
        )
        if handle is None or handle == ctypes.c_void_p(-1).value:
            raise CdReadError(f"ドライブを開けませんでした ({self._path}): {ctypes.WinError()}")
        self._handle = handle
        return ctypes.c_void_p(handle)

    def __exit__(self, *exc_info: object) -> None:
        if self._handle is not None:
            _kernel32().CloseHandle(ctypes.c_void_p(self._handle))


class _WindowsCdReadSession:
    def __init__(self, drive: str, handle: ctypes.c_void_p) -> None:
        self._drive = drive
        self._handle = handle

    def read_sectors(self, start_lba: int, sector_count: int) -> bytes:
        request = _RawReadInfo(
            DiskOffset=start_lba * _SECTOR_BYTES_2048,
            SectorCount=sector_count,
            TrackMode=_TRACK_MODE_CDDA,
        )
        output = ctypes.create_string_buffer(sector_count * _RAW_SECTOR_BYTES)
        returned = wintypes.DWORD(0)
        ok = _kernel32().DeviceIoControl(
            self._handle,
            _IOCTL_CDROM_RAW_READ,
            ctypes.byref(request),
            ctypes.sizeof(request),
            output,
            len(output),
            ctypes.byref(returned),
            None,
        )
        if not ok:
            raise CdReadError(
                f"セクタを読み取れませんでした "
                f"({self._drive}, LBA {start_lba}): {ctypes.WinError()}"
            )
        if returned.value != len(output):
            raise CdReadError(
                f"読み取りサイズが不足しています ({self._drive}, LBA {start_lba}): "
                f"{returned.value} / {len(output)} バイト"
            )
        return output.raw[: returned.value]


class WindowsCdDriveReader:
    """Reads audio CDs through raw sector reads on Windows (no external tools)."""

    def list_drives(self) -> tuple[str, ...]:
        kernel32 = _kernel32()
        mask = kernel32.GetLogicalDrives()
        drives: list[str] = []
        for bit in range(26):
            if not mask & (1 << bit):
                continue
            letter = f"{chr(ord('A') + bit)}:"
            if kernel32.GetDriveTypeW(f"{letter}\\") == _DRIVE_CDROM:
                drives.append(letter)
        return tuple(drives)

    def read_toc(self, drive: str) -> CdToc:
        toc_buffer = _CdromToc()
        returned = wintypes.DWORD(0)
        with _DriveHandle(drive) as handle:
            ok = _kernel32().DeviceIoControl(
                handle,
                _IOCTL_CDROM_READ_TOC,
                None,
                0,
                ctypes.byref(toc_buffer),
                ctypes.sizeof(toc_buffer),
                ctypes.byref(returned),
                None,
            )
        if not ok:
            raise CdReadError(f"TOCを読み取れませんでした ({drive}): {ctypes.WinError()}")
        return _parse_toc(toc_buffer, returned.value)

    def read_cd_text(self, drive: str) -> CdTextMetadata | None:
        request = _ReadTocEx(_CD_TEXT_FORMAT)
        output = ctypes.create_string_buffer(_MAX_CD_TEXT_BYTES)
        returned = wintypes.DWORD(0)
        with _DriveHandle(drive) as handle:
            ok = _kernel32().DeviceIoControl(
                handle,
                _IOCTL_CDROM_READ_TOC_EX,
                ctypes.byref(request),
                ctypes.sizeof(request),
                output,
                len(output),
                ctypes.byref(returned),
                None,
            )
        if not ok or returned.value < 4:
            return None
        return _parse_cd_text(output.raw[: returned.value])

    @contextmanager
    def open_session(self, drive: str) -> Iterator[_WindowsCdReadSession]:
        with _DriveHandle(drive) as handle:
            yield _WindowsCdReadSession(drive, handle)

    def read_sectors(self, drive: str, start_lba: int, sector_count: int) -> bytes:
        with self.open_session(drive) as session:
            return session.read_sectors(start_lba, sector_count)


def _parse_toc(toc: _CdromToc, returned_bytes: int) -> CdToc:
    entry_count = max(0, (returned_bytes - 2) // ctypes.sizeof(_TrackData))
    entries = toc.TrackData[: min(entry_count, _MAX_TRACK_ENTRIES)]

    tracks: list[CdTrack] = []
    leadout_lba: int | None = None
    for entry in entries:
        lba = _msf_to_lba(entry.Address)
        if entry.TrackNumber == _LEADOUT_TRACK_NUMBER:
            leadout_lba = lba
            break
        if entry.ControlAdr & _DATA_TRACK_CONTROL_BIT:
            # Data tracks (e.g. CD-Extra sessions) end the audio portion.
            leadout_lba = lba
            break
        tracks.append(CdTrack(number=entry.TrackNumber, start_lba=lba))

    if not tracks or leadout_lba is None:
        raise CdReadError("音楽CDのトラックが見つかりませんでした")
    return CdToc(tracks=tuple(tracks), leadout_lba=leadout_lba)


def _parse_cd_text(data: bytes) -> CdTextMetadata | None:
    descriptors = data[4:]
    packs: list[tuple[int, int, int, int, bytes]] = []
    for offset in range(0, len(descriptors) - 17, 18):
        descriptor = descriptors[offset : offset + 18]
        pack_type = descriptor[0]
        track = descriptor[1] & 0x7F
        sequence = descriptor[2]
        block = (descriptor[3] >> 4) & 0x07
        packs.append((pack_type, block, sequence, track, descriptor[4:16]))

    values: dict[tuple[int, int], str] = {}
    for pack_type in (0x80, 0x81):
        selected = sorted(
            (pack for pack in packs if pack[0] == pack_type and pack[1] == 0),
            key=lambda pack: pack[2],
        )
        for _, _, _, track, text in selected:
            for value in text.split(b"\0"):
                if not value:
                    continue
                decoded = _decode_cd_text(value).strip()
                if not decoded:
                    continue
                values[(pack_type, track)] = decoded
                track += 1

    album = values.get((0x80, 0), "")
    artist = values.get((0x81, 0), "")
    track_numbers = {
        number
        for pack_type, number in values
        if pack_type == 0x80 and number > 0
    }
    if not track_numbers:
        return None
    last_track = max(track_numbers)
    titles = tuple(values.get((0x80, number), "") for number in range(1, last_track + 1))
    track_artists = tuple(
        values.get((0x81, number), artist) for number in range(1, last_track + 1)
    )
    return CdTextMetadata(album, artist, titles, track_artists)


def _decode_cd_text(value: bytes) -> str:
    try:
        return value.decode("latin-1")
    except UnicodeDecodeError:
        return value.decode("utf-8", errors="replace")
