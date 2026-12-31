"""Editor changes the server bakes into a reel: trim, speed, filter colours, and a picture layer.

The app sends these with the upload. Before the normal transcode, one FFmpeg step cuts the clip,
changes its speed (sound too), applies the filter's colour matrix and puts the picture layer
(text and the filter's overlay, drawn on the phone) on top.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
import json
import math
from pathlib import Path

from app.core.exceptions import BadRequestError

MIN_SPEED = 0.5
MAX_SPEED = 2.0
MIN_CLIP_SECONDS = 0.5
MAX_OVERLAY_BYTES = 8 * 1024 * 1024
MAX_OVERLAY_SIDE = 4096
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IDENTITY = (1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0)


@dataclass(frozen=True)
class VideoEdits:
    trim_start: float = 0.0
    trim_end: float | None = None
    speed: float = 1.0
    # Flutter ColorFilter.matrix: 4 rows of 5, offsets (5th column) in 0..255.
    color_matrix: tuple[float, ...] | None = None
    overlay_path: Path | None = None

    @property
    def is_empty(self) -> bool:
        return (
            self.trim_start <= 0
            and self.trim_end is None
            and self.speed == 1.0
            and self.color_matrix is None
            and self.overlay_path is None
        )


def parse_edits(
    trim_start_ms: int | None,
    trim_end_ms: int | None,
    speed: float | None,
    color_matrix: str | None,
) -> VideoEdits:
    """Checks the editor values from the upload form. Raises BadRequestError when one is wrong."""
    start = max(0, trim_start_ms or 0) / 1000.0
    end = None
    if trim_end_ms is not None and trim_end_ms > 0:
        end = trim_end_ms / 1000.0
        if end - start < MIN_CLIP_SECONDS:
            raise BadRequestError("The trimmed clip is too short.")

    sp = 1.0 if speed is None else float(speed)
    if not math.isfinite(sp) or sp < MIN_SPEED or sp > MAX_SPEED:
        raise BadRequestError(f"Speed must be between {MIN_SPEED}x and {MAX_SPEED}x.")
    if abs(sp - 1.0) < 0.01:
        sp = 1.0

    matrix = None
    if color_matrix and color_matrix.strip():
        try:
            values = json.loads(color_matrix)
        except ValueError:
            raise BadRequestError("The filter colours could not be read.") from None
        if not isinstance(values, list) or len(values) != 20:
            raise BadRequestError("The filter colours could not be read.")
        try:
            nums = tuple(float(v) for v in values)
        except (TypeError, ValueError):
            raise BadRequestError("The filter colours could not be read.") from None
        for i, v in enumerate(nums):
            limit = 255.0 if i % 5 == 4 else 4.0
            if not math.isfinite(v) or abs(v) > limit:
                raise BadRequestError("The filter colours are out of range.")
        if any(abs(a - b) > 1e-4 for a, b in zip(nums, _IDENTITY)):
            matrix = nums

    return VideoEdits(trim_start=start, trim_end=end, speed=sp, color_matrix=matrix)


def check_overlay(data: bytes) -> None:
    """The picture layer must be a real PNG of a sensible size."""
    if not data.startswith(_PNG_SIGNATURE) or len(data) > MAX_OVERLAY_BYTES:
        raise BadRequestError("The text layer must be a PNG under 8 MB.")
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
    except Exception:
        raise BadRequestError("The text layer could not be read.") from None
    if w < 16 or h < 16 or w > MAX_OVERLAY_SIDE or h > MAX_OVERLAY_SIDE:
        raise BadRequestError("The text layer has an unexpected size.")


def _atempo_chain(speed: float) -> str:
    # atempo takes 0.5..2.0 per step; the editor's speeds already fit in one step.
    return f"atempo={speed:.4f}"


def _color_filters(m: tuple[float, ...]) -> list[str]:
    mixer = (
        "colorchannelmixer="
        f"rr={m[0]:.4f}:rg={m[1]:.4f}:rb={m[2]:.4f}:"
        f"gr={m[5]:.4f}:gg={m[6]:.4f}:gb={m[7]:.4f}:"
        f"br={m[10]:.4f}:bg={m[11]:.4f}:bb={m[12]:.4f}"
    )
    filters = ["format=rgb24", mixer]
    offsets = (m[4], m[9], m[14])
    if any(abs(o) > 0.01 for o in offsets):
        r, g, b = (f"clip(val+{o:.2f},0,255)" for o in offsets)
        filters.append(f"lutrgb=r='{r}':g='{g}':b='{b}'")
    return filters


def build_edit_command(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    has_audio: bool,
    edits: VideoEdits,
    frame_size: tuple[int, int] | None = None,
) -> list[str]:
    """One FFmpeg run that applies the edits. Its output goes on to the normal transcode.

    `frame_size` is the video's picture size as shown (width, height, after rotation).
    Without it the picture layer is left out, as it could not be placed right.
    """
    layer = edits.overlay_path if frame_size and frame_size[0] > 0 and frame_size[1] > 0 else None
    cmd = [ffmpeg_bin, "-y"]
    if edits.trim_start > 0:
        cmd += ["-ss", f"{edits.trim_start:.3f}"]
    if edits.trim_end is not None:
        cmd += ["-t", f"{edits.trim_end - edits.trim_start:.3f}"]
    cmd += ["-i", str(input_path)]
    if layer is not None:
        cmd += ["-i", str(layer)]

    vf: list[str] = []
    if edits.speed != 1.0:
        vf.append(f"setpts=PTS/{edits.speed:.4f}")
    if edits.color_matrix is not None:
        vf += _color_filters(edits.color_matrix)
    vf.append("format=yuv420p")
    graph = f"[0:v]{','.join(vf)}[base]"
    if layer is not None:
        # The editor shows the middle 9:16 part of the video (it fills the frame and crops
        # the rest), and the layer was drawn over that part. So fit the layer inside the
        # video's frame, centred. (Plain scale with the measured size: scale2ref does not
        # resize on FFmpeg 8.)
        fw, fh = frame_size
        graph += (
            f";[1:v]scale={fw}:{fh}:force_original_aspect_ratio=decrease[layer]"
            ";[base][layer]overlay=x='(main_w-overlay_w)/2':y='(main_h-overlay_h)/2':format=auto,"
            "format=yuv420p[v]"
        )
    else:
        graph = graph.replace("[base]", "[v]")

    keep_audio = has_audio
    if keep_audio and edits.speed != 1.0:
        graph += f";[0:a]{_atempo_chain(edits.speed)}[a]"

    cmd += ["-filter_complex", graph, "-map", "[v]"]
    if keep_audio:
        cmd += ["-map", "[a]" if edits.speed != 1.0 else "0:a?"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
    if keep_audio:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    cmd.append(str(output_path))
    return cmd
