from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.music import VideoMusic
from app.models.video import Video
from app.services.music_service import MusicMix, build_mp4_command
from app.services.storage_service import storage_service
from app.services.video_edits import VideoEdits, build_edit_command

_logger = logging.getLogger(__name__)


@dataclass
class VideoProbeResult:
    duration_seconds: float
    width: int
    height: int
    has_audio: bool
    rotation: int = 0

    @property
    def display_size(self) -> tuple[int, int]:
        """Width and height as the picture is shown (phones store some videos turned)."""
        if abs(self.rotation) % 180 == 90:
            return self.height, self.width
        return self.width, self.height


def _stream_rotation(stream: dict) -> int:
    """The turn a phone stored on the video (0, 90, 180, 270 or negative), from ffprobe."""
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(float(side["rotation"]))
            except (TypeError, ValueError):
                return 0
    try:
        return int(float((stream.get("tags") or {}).get("rotate") or 0))
    except (TypeError, ValueError):
        return 0


class TranscoderService:
    """FFmpeg H.264 MP4 + Adaptive HLS transcoding pipeline executed asynchronously."""

    def __init__(self) -> None:
        self._executor: ThreadPoolExecutor | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            settings = get_settings()
            self._executor = ThreadPoolExecutor(
                max_workers=settings.transcode_max_workers,
                thread_name_prefix="tivoo-ffmpeg",
            )
        return self._executor

    def shutdown(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False)
            self._executor = None

    def probe_video(self, input_path: Path) -> VideoProbeResult:
        """Inspect video streams using ffprobe."""
        settings = get_settings()
        cmd = [
            settings.ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(input_path),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=20)
            info = json.loads(proc.stdout or "{}")
        except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
            return VideoProbeResult(duration_seconds=0.0, width=0, height=0, has_audio=False)

        duration = float(info.get("format", {}).get("duration") or 0.0)
        width = 0
        height = 0
        rotation = 0
        has_audio = False

        for stream in info.get("streams", []):
            codec_type = stream.get("codec_type")
            if codec_type == "video" and width == 0:
                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
                rotation = _stream_rotation(stream)
                if duration == 0.0:
                    duration = float(stream.get("duration") or 0.0)
            elif codec_type == "audio":
                has_audio = True

        return VideoProbeResult(
            duration_seconds=round(duration, 2),
            width=width,
            height=height,
            has_audio=has_audio,
            rotation=rotation,
        )

    def extract_thumbnail(self, input_path: Path, output_jpg: Path) -> bool:
        """Extract a poster frame JPEG cleanly at 0.5s (or frame 0)."""
        settings = get_settings()
        for seek_ts in ("00:00:00.500", "00:00:00.000"):
            cmd = [
                settings.ffmpeg_bin,
                "-y",
                "-ss",
                seek_ts,
                "-i",
                str(input_path),
                "-frames:v",
                "1",
                "-vf",
                "scale='min(720,iw)':-2",
                "-q:v",
                "3",
                str(output_jpg),
            ]
            try:
                subprocess.run(cmd, capture_output=True, check=True, timeout=20)
                if output_jpg.exists() and output_jpg.stat().st_size > 0:
                    return True
            except (subprocess.SubprocessError, OSError):
                continue
        return False

    def _load_music_mix(self, db, video_id: str, work_dir: Path) -> MusicMix | None:
        """The song chosen for this video, as a local file ready for FFmpeg, or None."""
        choice = db.get(VideoMusic, video_id)
        if choice is None or choice.track is None:
            return None
        track = choice.track
        settings = get_settings()
        if settings.storage_backend == "local":
            music_path = storage_service.resolve_local_path(track.storage_key)
        else:
            music_path = work_dir / "music.audio"
            try:
                with urllib.request.urlopen(track.audio_url, timeout=60) as resp:
                    music_path.write_bytes(resp.read())
            except OSError:
                return None
        if not music_path.exists():
            # A missing song must not lose the video: post it with its own sound.
            return None
        return MusicMix(
            music_path=music_path,
            music_volume=choice.music_volume,
            original_volume=choice.original_volume,
            start_seconds=choice.start_seconds,
        )

    def enqueue_transcode(
        self,
        video_id: str,
        raw_local_path: Path,
        original_volume: float = 1.0,
        edits: VideoEdits | None = None,
    ) -> None:
        """Dispatch H.264 + HLS transcoding in background thread pool.

        `original_volume` (0..1) is the video's own sound when no song was picked (0 = muted).
        `edits` are the editor's trim, speed, filter and picture layer, applied first.
        """
        settings = get_settings()
        if not settings.enable_auto_transcode:
            if edits is not None and edits.overlay_path is not None:
                edits.overlay_path.unlink(missing_ok=True)
            return
        self._get_executor().submit(self._run_transcode_job, video_id, raw_local_path, original_volume, edits)

    def _apply_edits(self, source: Path, probe: VideoProbeResult, edits: VideoEdits, work_dir: Path) -> Path:
        """Bakes the editor's changes into a new file. If FFmpeg fails, the reel keeps the original."""
        settings = get_settings()
        edited = work_dir / "edited.mp4"
        cmd = build_edit_command(
            settings.ffmpeg_bin, source, edited, probe.has_audio, edits, frame_size=probe.display_size
        )
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (subprocess.SubprocessError, OSError) as exc:
            _logger.warning("Applying editor changes failed: %s", exc.__class__.__name__)
            return source
        if proc.returncode != 0 or not edited.exists():
            _logger.warning("Applying editor changes failed: %s", (proc.stderr or "")[-300:])
            return source
        return edited

    def _run_transcode_job(
        self,
        video_id: str,
        raw_local_path: Path,
        original_volume: float = 1.0,
        edits: VideoEdits | None = None,
    ) -> None:
        settings = get_settings()
        work_dir = Path(tempfile.mkdtemp(prefix=f"tivoo_tr_{video_id}_"))

        db = SessionLocal()
        try:
            video = db.get(Video, video_id)
            if not video:
                return
            video.transcoding_status = "processing"
            video.transcoding_error = None
            db.commit()

            source = raw_local_path
            probe = self.probe_video(source)
            if edits is not None and not edits.is_empty:
                source = self._apply_edits(source, probe, edits, work_dir)
                if source != raw_local_path:
                    probe = self.probe_video(source)
            mp4_out = work_dir / "optimized.mp4"

            # 1. Universal H.264 + faststart MP4 (max 1080px wide), with the creator's song
            #    mixed in when they picked one.
            mix = self._load_music_mix(db, video_id, work_dir)
            mp4_cmd = build_mp4_command(
                settings.ffmpeg_bin,
                source,
                mp4_out,
                has_audio=probe.has_audio,
                duration_seconds=probe.duration_seconds,
                mix=mix,
                original_volume=original_volume,
            )
            muted = mix is None and original_volume <= 0.001
            has_audio = (probe.has_audio and not muted) or mix is not None

            mp4_proc = subprocess.run(mp4_cmd, capture_output=True, text=True, timeout=300)
            if mp4_proc.returncode != 0 and mix is not None:
                # Mixing failed (bad song file?): post the video with its own sound instead.
                mp4_cmd = build_mp4_command(
                    settings.ffmpeg_bin,
                    source,
                    mp4_out,
                    has_audio=probe.has_audio,
                    duration_seconds=probe.duration_seconds,
                    mix=None,
                    original_volume=mix.original_volume,
                )
                has_audio = probe.has_audio and mix.original_volume > 0.001
                mp4_proc = subprocess.run(mp4_cmd, capture_output=True, text=True, timeout=300)
            if mp4_proc.returncode != 0 or not mp4_out.exists():
                raise RuntimeError(mp4_proc.stderr[-600:] if mp4_proc.stderr else "H.264 encode failed")

            # 2. Adaptive HLS packaging (720p + 480p variants or single native-fit variant)
            hls_dir = work_dir / "hls"
            hls_dir.mkdir(parents=True, exist_ok=True)
            variant_720 = hls_dir / "720p"
            variant_480 = hls_dir / "480p"
            variant_720.mkdir(exist_ok=True)
            variant_480.mkdir(exist_ok=True)

            seg_time = str(settings.hls_segment_seconds)
            variants_info: list[tuple[str, int, str]] = []

            for label, max_w, crf, bandwidth, dir_path in [
                ("720p", 720, "23", 2200000, variant_720),
                ("480p", 480, "26", 1100000, variant_480),
            ]:
                playlist_path = dir_path / "index.m3u8"
                seg_pattern = dir_path / "seg_%03d.ts"
                hls_cmd = [
                    settings.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(mp4_out),
                    "-vf",
                    f"scale='min({max_w},iw)':-2",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    crf,
                    "-pix_fmt",
                    "yuv420p",
                    "-g",
                    "60",
                    "-keyint_min",
                    "60",
                    "-sc_threshold",
                    "0",
                ]
                if has_audio:
                    hls_cmd.extend(["-c:a", "aac", "-b:a", "96k"])
                else:
                    hls_cmd.append("-an")
                hls_cmd.extend(
                    [
                        "-f",
                        "hls",
                        "-hls_time",
                        seg_time,
                        "-hls_playlist_type",
                        "vod",
                        "-hls_segment_filename",
                        str(seg_pattern),
                        str(playlist_path),
                    ]
                )
                hls_proc = subprocess.run(hls_cmd, capture_output=True, text=True, timeout=300)
                if hls_proc.returncode == 0 and playlist_path.exists():
                    variants_info.append((label, bandwidth, f"{label}/index.m3u8"))

            master_lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
            for _, bw, rel_path in variants_info:
                master_lines.append(f"#EXT-X-STREAM-INF:BANDWIDTH={bw}")
                master_lines.append(rel_path)
            if variants_info:
                (hls_dir / "master.m3u8").write_text("\n".join(master_lines) + "\n", encoding="utf-8")

            # 3. Ensure thumbnail exists
            thumb_out = work_dir / "thumb.jpg"
            thumb_key = video.thumbnail_storage_key
            thumb_url = video.thumbnail_url
            if (not thumb_url) and self.extract_thumbnail(mp4_out, thumb_out):
                thumb_key = f"videos/{video_id}/thumb.jpg"
                thumb_url = storage_service.save_local_file(thumb_out, thumb_key)

            # 4. Upload transcoded MP4 + HLS directory to active storage driver
            video_key = f"videos/{video_id}/video.mp4"
            hls_prefix = f"videos/{video_id}/hls"
            new_video_url = storage_service.save_local_file(mp4_out, video_key)

            new_hls_url = None
            if (hls_dir / "master.m3u8").exists():
                storage_service.save_directory(hls_dir, hls_prefix)
                new_hls_url = storage_service.build_public_url(f"{hls_prefix}/master.m3u8")

            final_probe = self.probe_video(mp4_out)
            video.video_storage_key = video_key
            video.video_url = new_video_url
            video.hls_storage_prefix = hls_prefix if new_hls_url else ""
            video.hls_url = new_hls_url
            video.thumbnail_storage_key = thumb_key or ""
            video.thumbnail_url = thumb_url
            video.duration_seconds = final_probe.duration_seconds or probe.duration_seconds
            video.width = final_probe.width or probe.width
            video.height = final_probe.height or probe.height
            video.file_size_bytes = mp4_out.stat().st_size
            video.transcoding_status = "ready"
            video.transcoding_error = None
            db.commit()
            # The original upload stops being the reel's video: stop serving it now.
            from app.services import media_access

            media_access.forget(video_id)
        except Exception as exc:
            db.rollback()
            video = db.get(Video, video_id)
            if video:
                video.transcoding_status = "failed"
                video.transcoding_error = str(exc)[:1000]
                db.commit()
        finally:
            db.close()
            shutil.rmtree(work_dir, ignore_errors=True)
            if edits is not None and edits.overlay_path is not None:
                edits.overlay_path.unlink(missing_ok=True)
            # If uploaded to cloud (S3/R2), remove temporary staging file from temp folder
            if settings.storage_backend != "local" and raw_local_path.exists():
                raw_local_path.unlink(missing_ok=True)


transcoder_service = TranscoderService()

