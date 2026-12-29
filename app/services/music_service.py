"""The editor's song list, and mixing a chosen song into an uploaded video."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.music import MusicTrack
from app.schemas.music import MusicListResponse, MusicTrackResponse

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "music_catalog.json"

# Order of the mood chips in the app.
MOODS = ["Happy", "Chill", "Dance", "Romantic", "Epic", "Funny", "Indian"]


def load_catalog(path: Path = CATALOG_PATH) -> list[dict]:
    """Songs to import (see scripts/import_music.py)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("tracks", []))


def display_title(track: MusicTrack) -> str:
    """What reels show under the caption: "Title – Artist"."""
    return f"{track.title} – {track.artist}"[:150]


def clamp_volume(value: float | None, default: float) -> float:
    if value is None:
        return default
    return max(0.0, min(1.0, float(value)))


@dataclass(frozen=True)
class MusicMix:
    """A song to mix into a video during transcoding."""

    music_path: Path
    music_volume: float
    original_volume: float
    start_seconds: float = 0.0


def build_mp4_command(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    has_audio: bool,
    duration_seconds: float,
    mix: MusicMix | None,
    original_volume: float = 1.0,
) -> list[str]:
    """FFmpeg command for the universal H.264 MP4, with the song mixed in when chosen.

    Without a song, `original_volume` (0..1) sets the video's own sound; 0 removes it.
    """
    video_args = [
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "22",
        "-profile:v", "main",
        "-level", "4.0",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    audio_args = ["-c:a", "aac", "-b:a", "128k", "-ar", "44100"]
    scale = "scale='min(1080,iw)':-2"

    if mix is None:
        cmd = [ffmpeg_bin, "-y", "-i", str(input_path), "-vf", scale, *video_args]
        if not has_audio or original_volume <= 0.001:
            cmd += ["-an"]
        else:
            if original_volume < 0.999:
                cmd += ["-af", f"volume={original_volume:.3f}"]
            cmd += audio_args
        cmd.append(str(output_path))
        return cmd

    mv = mix.music_volume
    ov = mix.original_volume
    if has_audio and ov > 0.001:
        # amix halves each input, so double the volumes to keep the chosen levels.
        audio_graph = (
            f"[0:a]volume={ov * 2:.3f}[a0];"
            f"[1:a]volume={mv * 2:.3f}[a1];"
            "[a0][a1]amix=inputs=2:duration=first:dropout_transition=0[aout]"
        )
    else:
        audio_graph = f"[1:a]volume={mv:.3f}[aout]"

    cmd = [
        ffmpeg_bin, "-y",
        "-i", str(input_path),
        # The song repeats if the video is longer than it.
        "-stream_loop", "-1",
        "-ss", f"{max(0.0, mix.start_seconds):.2f}",
        "-i", str(mix.music_path),
        "-filter_complex", f"[0:v]{scale}[vout];{audio_graph}",
        "-map", "[vout]",
        "-map", "[aout]",
        *video_args,
        *audio_args,
    ]
    if duration_seconds > 0:
        cmd += ["-t", f"{duration_seconds:.2f}"]
    cmd += ["-shortest", str(output_path)]
    return cmd


class MusicService:
    def list_tracks(
        self,
        db: Session,
        query_text: str | None = None,
        mood: str | None = None,
        limit: int = 100,
    ) -> MusicListResponse:
        stmt = select(MusicTrack).where(MusicTrack.is_active.is_(True))
        if mood and mood.strip():
            stmt = stmt.where(MusicTrack.mood == mood.strip())
        if query_text and query_text.strip():
            like = f"%{query_text.strip().lower()}%"
            stmt = stmt.where(
                or_(func.lower(MusicTrack.title).like(like), func.lower(MusicTrack.artist).like(like))
            )
        stmt = stmt.order_by(MusicTrack.sort_order, MusicTrack.title).limit(max(1, min(limit, 200)))
        tracks = db.scalars(stmt).all()

        present = set(db.scalars(select(MusicTrack.mood).where(MusicTrack.is_active.is_(True)).distinct()).all())
        moods = [m for m in MOODS if m in present] + sorted(m for m in present if m not in MOODS)
        return MusicListResponse(items=[self.to_response(t) for t in tracks], moods=moods)

    def get_active(self, db: Session, track_id: str) -> MusicTrack | None:
        track = db.get(MusicTrack, track_id)
        return track if track is not None and track.is_active else None

    @staticmethod
    def to_response(track: MusicTrack) -> MusicTrackResponse:
        return MusicTrackResponse(
            id=track.id,
            title=track.title,
            artist=track.artist,
            mood=track.mood,
            durationSeconds=round(track.duration_seconds or 0.0, 2),
            url=track.audio_url,
            credit=track.credit,
            licenseUrl=track.license_url,
        )


music_service = MusicService()
