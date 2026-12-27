import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from _common import make_client

from instagrapi.utils.sticker import video_to_animated_webp

if len(sys.argv) != 2:
    raise SystemExit("Usage: python create_animated_sticker.py VIDEO")

with TemporaryDirectory() as tmpdir:
    webp = Path(tmpdir) / "sticker.webp"
    info = video_to_animated_webp(sys.argv[1], webp, size=512, fps=20)
    print(f"Encoded {info.distinct_frame_count} distinct frames, {info.duration_ms} ms, {info.size_bytes} bytes")

    sticker = make_client().animated_sticker_upload(webp)
    print(f"Sticker created: {sticker['id']}")
