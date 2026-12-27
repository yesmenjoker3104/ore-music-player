from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass

# MusicBrainz の Disc ID 計算では、先頭オフセット 150 フレーム（2 秒）を加える。
_LEAD_IN_FRAMES = 150
_MAX_OFFSET_SLOTS = 100


@dataclass(frozen=True)
class CdTrack:
    number: int
    start_lba: int

    def __post_init__(self) -> None:
        if not 1 <= self.number <= 99:
            raise ValueError(f"トラック番号が範囲外です: {self.number}")
        if self.start_lba < 0:
            raise ValueError("トラック開始位置は 0 以上である必要があります")


@dataclass(frozen=True)
class CdToc:
    tracks: tuple[CdTrack, ...]
    leadout_lba: int

    def __post_init__(self) -> None:
        if not self.tracks:
            raise ValueError("トラックが 1 つもありません")
        numbers = [track.number for track in self.tracks]
        starts = [track.start_lba for track in self.tracks]
        if numbers != sorted(set(numbers)):
            raise ValueError("トラック番号は昇順かつ重複なしである必要があります")
        if starts != sorted(set(starts)):
            raise ValueError("トラック開始位置は昇順かつ重複なしである必要があります")
        if self.leadout_lba <= starts[-1]:
            raise ValueError("リードアウトは最後のトラックより後である必要があります")

    @property
    def first_track_number(self) -> int:
        return self.tracks[0].number

    @property
    def last_track_number(self) -> int:
        return self.tracks[-1].number

    def sector_range(self, index: int) -> tuple[int, int]:
        """Return (start_lba, sector_count) for the track at ``index`` in ``tracks``."""
        track = self.tracks[index]
        end = self.tracks[index + 1].start_lba if index + 1 < len(self.tracks) else self.leadout_lba
        return track.start_lba, end - track.start_lba


def compute_disc_id(toc: CdToc) -> str:
    """Compute the MusicBrainz Disc ID from a CD table of contents.

    See https://musicbrainz.org/doc/Disc_ID_Calculation
    """
    offsets = [0] * _MAX_OFFSET_SLOTS
    offsets[0] = toc.leadout_lba + _LEAD_IN_FRAMES
    for track in toc.tracks:
        offsets[track.number] = track.start_lba + _LEAD_IN_FRAMES

    text = f"{toc.first_track_number:02X}{toc.last_track_number:02X}"
    text += "".join(f"{offset:08X}" for offset in offsets)
    digest = hashlib.sha1(text.encode("ascii")).digest()
    encoded = base64.b64encode(digest).decode("ascii")
    return encoded.replace("+", ".").replace("/", "_").replace("=", "-")
