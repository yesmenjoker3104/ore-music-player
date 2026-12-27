from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import lameenc
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TRCK

from ore_music_player.application.ports import Mp3Tags

SAMPLE_RATE = 44100
CHANNELS = 2
_ID3_ENCODING_UTF8 = 3
_ID3_COVER_FRONT = 3


class LameMp3Writer:
    """Encodes CD PCM to CBR MP3 with lameenc and writes ID3 tags with mutagen."""

    def write(
        self,
        path: Path,
        pcm_chunks: Iterable[bytes],
        bitrate_kbps: int,
        tags: Mp3Tags,
    ) -> None:
        encoder = lameenc.Encoder()
        encoder.set_in_sample_rate(SAMPLE_RATE)
        encoder.set_channels(CHANNELS)
        encoder.set_quality(2)
        # VBR output was truncated in the spike (probes/probe_cd_rip.py), so only CBR is used.
        encoder.set_vbr(0)
        encoder.set_bit_rate(bitrate_kbps)

        with path.open("wb") as output:
            for chunk in pcm_chunks:
                output.write(encoder.encode(chunk))
            output.write(encoder.flush())

        _write_tags(path, tags)


def _write_tags(path: Path, tags: Mp3Tags) -> None:
    id3 = ID3()
    id3.add(TIT2(encoding=_ID3_ENCODING_UTF8, text=tags.title))
    if tags.album:
        id3.add(TALB(encoding=_ID3_ENCODING_UTF8, text=tags.album))
    if tags.artist:
        id3.add(TPE1(encoding=_ID3_ENCODING_UTF8, text=tags.artist))
    id3.add(TRCK(encoding=_ID3_ENCODING_UTF8, text=str(tags.track_number)))
    if tags.cover:
        id3.add(
            APIC(
                encoding=_ID3_ENCODING_UTF8,
                mime=_image_mime(tags.cover),
                type=_ID3_COVER_FRONT,
                desc="Cover",
                data=tags.cover,
            )
        )
    id3.save(path, v2_version=3)


def _image_mime(data: bytes) -> str:
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
