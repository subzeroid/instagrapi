import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple, Union

from PIL import Image, ImageSequence

FFMPEG_READER_MESSAGE = (
    'Decoding a video requires ffmpeg. Install it with pip install "instagrapi[video]" '
    "or pass an animated WebP that is already encoded."
)


@dataclass(frozen=True)
class AnimatedWebPInfo:
    """Properties of a WebP image, measured by decoding every frame."""

    width: int
    height: int
    frame_count: int
    distinct_frame_count: int
    duration_ms: int
    loop: int
    size_bytes: int

    @property
    def is_animated(self) -> bool:
        return self.distinct_frame_count > 1


def inspect_animated_webp(source: Union[str, Path, bytes]) -> AnimatedWebPInfo:
    """
    Decode a WebP image and measure its animation.

    Frames are compared by their pixels, so a file that repeats one picture is
    reported as not animated regardless of its frame count.

    Parameters
    ----------
    source: Union[str, Path, bytes]
        Path to the image, or its content

    Returns
    -------
    AnimatedWebPInfo
        Measured properties. ``loop`` is 0 when the animation repeats forever.
    """
    content = source if isinstance(source, bytes) else Path(source).read_bytes()
    digests = set()
    duration = 0
    frame_count = 0
    with Image.open(io.BytesIO(content)) as image:
        if image.format != "WEBP":
            raise ValueError(f"Expected a WebP image, got {image.format}")
        width, height = image.size
        loop = int(image.info.get("loop", 0))
        for frame in ImageSequence.Iterator(image):
            pixels = frame.convert("RGBA").tobytes()
            digests.add(hashlib.sha256(pixels).digest())
            duration += int(frame.info.get("duration", 0))
            frame_count += 1
    return AnimatedWebPInfo(
        width=width,
        height=height,
        frame_count=frame_count,
        distinct_frame_count=len(digests),
        duration_ms=duration,
        loop=loop,
        size_bytes=len(content),
    )


def _centered_square(width: int, height: int) -> Tuple[int, int, int]:
    side = min(width, height)
    return (width - side) // 2, (height - side) // 2, side


def _read_square_frames(path: Path, size: int, fps: float, crop: Optional[Tuple[int, int, int]]) -> List[Image.Image]:
    try:
        import imageio_ffmpeg
    except ImportError as exc:
        raise RuntimeError(FFMPEG_READER_MESSAGE) from exc

    probe = imageio_ffmpeg.read_frames(str(path))
    try:
        width, height = next(probe)["size"]
    finally:
        probe.close()
    left, top, side = crop or _centered_square(width, height)
    if side <= 0 or left < 0 or top < 0 or left + side > width or top + side > height:
        raise ValueError(f"crop {(left, top, side)} does not fit in a {width}x{height} video")

    video_filter = f"crop={side}:{side}:{left}:{top},scale={size}:{size}:flags=lanczos"
    reader = imageio_ffmpeg.read_frames(
        str(path),
        output_params=["-vf", video_filter, "-r", f"{fps:g}", "-s", f"{size}x{size}"],
    )
    try:
        next(reader)
        return [Image.frombytes("RGB", (size, size), frame) for frame in reader]
    finally:
        reader.close()


def video_to_animated_webp(
    path: Union[str, Path],
    output: Union[str, Path],
    size: int = 512,
    fps: float = 15,
    crop: Optional[Tuple[int, int, int]] = None,
    quality: int = 80,
) -> AnimatedWebPInfo:
    """
    Encode a video as a square animated WebP that loops forever.

    The source file is only read. No subject segmentation is applied: everything
    inside the square is kept.

    Parameters
    ----------
    path: Union[str, Path]
        Path to the video
    output: Union[str, Path]
        Path to the WebP file to write
    size: int, optional
        Side of the output square in pixels, default is 512
    fps: float, optional
        Frames per second of the output, default is 15
    crop: Tuple[int, int, int], optional
        Square to keep, as (left, top, side) in source pixels.
        Default is the largest centered square.
    quality: int, optional
        WebP lossy quality from 0 to 100, default is 80

    Returns
    -------
    AnimatedWebPInfo
        Properties measured on the written file
    """
    if size <= 0 or fps <= 0:
        raise ValueError("size and fps must be positive")
    frames = _read_square_frames(Path(path), size, fps, crop)
    if len(frames) < 2:
        raise ValueError("The video must yield at least two frames")
    # WebP durations are whole milliseconds. Rounding the timestamps instead of
    # each duration keeps the total length of the clip.
    timestamps = [round(index * 1000 / fps) for index in range(len(frames) + 1)]
    durations = [end - start for start, end in zip(timestamps, timestamps[1:])]
    frames[0].save(
        output,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        quality=quality,
        method=4,
    )
    return inspect_animated_webp(Path(output))
