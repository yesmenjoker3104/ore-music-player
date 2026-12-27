"""
Probe ④: CD 取り込みの依存関係を確認する（使い捨て）。

事前準備:
    .venv の Python 3.13 に lameenc を入れる:
        pip install lameenc

実行:
    python probes/probe_cd_rip.py

確認項目:
    - lameenc で 44.1kHz ステレオ PCM を 192 kbps CBR / 320 kbps CBR / VBR(mtrh, q0) で MP3 化できるか
    - mutagen で ID3 の TIT2（曲名）と APIC（ジャケット）を書き込み、読み戻せるか
    - mutagen で生成 MP3 のビットレートと長さを読めるか
    - Windows で CD-ROM ドライブを検出できるか（実盤の生セクタ読み取りは別途、音楽CDが必要）

結果（実行時点）: CBR 192 / 320 kbps は正常。VBR は全モードで音声が途中で切れた（長さが 3s → 1.4s 前後）ため不採用。CD-ROM ドライブは未検出のため、生セクタ読み取りは未検証。
"""
from __future__ import annotations

import ctypes
import io
import sys
from ctypes import wintypes

import lameenc
import numpy as np
from mutagen.id3 import APIC, ID3, TIT2
from mutagen.mp3 import MP3
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage

SAMPLE_RATE = 44100
CHANNELS = 2
SECONDS = 3.0
VBR_MTRH = 4
DRIVE_CDROM = 5
GENERIC_READ = 0x80000000
FILE_SHARE_READ_WRITE = 0x3
OPEN_EXISTING = 3


def make_pcm(seconds: float) -> bytes:
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    stereo = np.stack(
        [0.3 * np.sin(2 * np.pi * 440 * t), 0.3 * np.sin(2 * np.pi * 660 * t)],
        axis=1,
    )
    return (stereo * 32767).astype("<i2").tobytes()


def encode(pcm: bytes, *, bitrate: int | None) -> bytes:
    encoder = lameenc.Encoder()
    encoder.set_in_sample_rate(SAMPLE_RATE)
    encoder.set_channels(CHANNELS)
    encoder.set_quality(2)
    if bitrate is None:
        encoder.set_vbr(VBR_MTRH)
        encoder.set_vbr_quality(0)
    else:
        encoder.set_vbr(0)
        encoder.set_bit_rate(bitrate)
    return encoder.encode(pcm) + encoder.flush()


def make_cover_png() -> bytes:
    image = QImage(64, 64, QImage.Format.Format_RGB32)
    image.fill(QColor(40, 110, 200))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def tag_mp3(mp3_bytes: bytes, title: str, cover_png: bytes) -> bytes:
    buffer = io.BytesIO(mp3_bytes)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover", data=cover_png))
    tags.save(buffer, v2_version=3)
    return buffer.getvalue()


def verify(mp3_bytes: bytes, expected_title: str) -> None:
    path = io.BytesIO(mp3_bytes)
    audio = MP3(path)
    tags = ID3(io.BytesIO(mp3_bytes))
    title = str(tags.get("TIT2"))
    has_cover = any(frame.FrameID == "APIC" for frame in tags.values())
    print(
        f"  read back: bitrate={audio.info.bitrate // 1000} kbps, "
        f"length={audio.info.length:.2f}s, title={title!r}, cover={has_cover}"
    )
    assert title == expected_title, title
    assert has_cover


def probe_encode_and_tag() -> None:
    pcm = make_pcm(SECONDS)
    cover = make_cover_png()
    print(f"cover PNG bytes: {len(cover)}")
    for label, bitrate in (("CBR 192", 192), ("CBR 320", 320), ("VBR mtrh q0", None)):
        mp3 = encode(pcm, bitrate=bitrate)
        tagged = tag_mp3(mp3, f"Track {label}", cover)
        print(f"[{label}] mp3 bytes={len(tagged)}")
        verify(tagged, f"Track {label}")


def list_cd_drives() -> list[str]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetLogicalDrives.restype = wintypes.DWORD
    kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    mask = kernel32.GetLogicalDrives()
    drives = []
    for index in range(26):
        if not mask & (1 << index):
            continue
        letter = chr(ord("A") + index)
        if kernel32.GetDriveTypeW(f"{letter}:\\") == DRIVE_CDROM:
            drives.append(letter)
    return drives


def probe_cd_drive() -> None:
    if sys.platform != "win32":
        print("CD drive check: Windows only")
        return
    drives = list_cd_drives()
    print(f"CD-ROM drives: {drives or 'none'}")
    if not drives:
        print("  音楽CDが入った光学ドライブがないため、生セクタ読み取りは未検証")
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    for letter in drives:
        handle = kernel32.CreateFileW(
            f"\\\\.\\{letter}:", GENERIC_READ, FILE_SHARE_READ_WRITE, None, OPEN_EXISTING, 0, None
        )
        if handle == wintypes.HANDLE(-1).value:
            print(f"  {letter}: open failed, error={ctypes.get_last_error()}")
        else:
            print(f"  {letter}: open ok")
            kernel32.CloseHandle(handle)


if __name__ == "__main__":
    probe_encode_and_tag()
    probe_cd_drive()
