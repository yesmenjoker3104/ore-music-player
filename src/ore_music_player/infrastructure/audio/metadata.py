from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from mutagen import File, MutagenError


@dataclass(frozen=True)
class AudioTrackMetadata:
	title: str
	artist: str
	album: str
	format_name: str
	bitrate_kbps: int | None
	sample_rate_hz: int | None


def read_track_metadata(path: str | Path) -> AudioTrackMetadata:
	file_path = Path(path)
	try:
		audio = File(str(file_path))
	except (MutagenError, OSError):
		audio = None

	info = getattr(audio, "info", None)
	tags = getattr(audio, "tags", None)

	def tag_value(*names: str) -> str:
		if tags is None:
			return ""
		for name in names:
			values = tags.get(name)
			if values:
				return str(values[0]).strip()
		return ""

	bitrate = getattr(info, "bitrate", None)
	sample_rate = getattr(info, "sample_rate", None)
	return AudioTrackMetadata(
		title=tag_value("TIT2", "title") or file_path.stem,
		artist=tag_value("TPE1", "artist", "\xa9ART"),
		album=tag_value("TALB", "album", "\xa9alb"),
		format_name=(file_path.suffix.lstrip(".").upper() or "不明"),
		bitrate_kbps=round(bitrate / 1000) if bitrate else None,
		sample_rate_hz=int(sample_rate) if sample_rate else None,
	)


def read_duration_seconds(path: str | Path) -> float | None:
	try:
		audio = File(str(path))
	except (MutagenError, OSError):
		return None

	if audio is None:
		return None

	length = getattr(audio.info, "length", None)
	if length is None:
		return None

	try:
		duration = float(length)
	except (TypeError, ValueError):
		return None

	if not isfinite(duration) or duration < 0:
		return None
	return duration


def read_cover_image(path: str | Path) -> bytes | None:
	try:
		audio = File(str(path))
	except (MutagenError, OSError):
		return None

	if audio is None:
		return None

	pictures = getattr(audio, "pictures", ())
	if pictures:
		return bytes(pictures[0].data)

	tags = getattr(audio, "tags", None)
	if tags is None:
		return None

	try:
		apic_frames = tags.getall("APIC")
	except AttributeError:
		apic_frames = ()
	if apic_frames:
		return bytes(apic_frames[0].data)

	try:
		covers = tags.get("covr")
	except AttributeError:
		covers = None
	if covers:
		return bytes(covers[0])
	return None
