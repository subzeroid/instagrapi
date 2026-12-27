import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from instagrapi import Client
from instagrapi.exceptions import ClientError, ClientGraphqlError
from instagrapi.image_util import prepare_image
from instagrapi.utils.sticker import inspect_animated_webp, video_to_animated_webp


def make_frames(count=3, size=(64, 64)):
    frames = []
    for index in range(count):
        frame = Image.new("RGB", size, "navy")
        ImageDraw.Draw(frame).rectangle([index * 8, 8, index * 8 + 16, 40], fill="orange")
        frames.append(frame)
    return frames


def make_webp(frames, **options):
    buffer = io.BytesIO()
    params = {"save_all": True, "append_images": frames[1:], "duration": 100, "loop": 0, **options}
    frames[0].save(buffer, "WEBP", **params)
    return buffer.getvalue()


class AnimatedWebPTestCase(unittest.TestCase):
    def test_inspect_reports_animation(self):
        info = inspect_animated_webp(make_webp(make_frames(3)))

        self.assertEqual((info.width, info.height), (64, 64))
        self.assertEqual(info.frame_count, 3)
        self.assertEqual(info.distinct_frame_count, 3)
        self.assertEqual(info.duration_ms, 300)
        self.assertEqual(info.loop, 0)
        self.assertTrue(info.is_animated)

    def test_inspect_reports_static_image(self):
        buffer = io.BytesIO()
        make_frames(1)[0].save(buffer, "WEBP")

        info = inspect_animated_webp(buffer.getvalue())

        self.assertEqual(info.frame_count, 1)
        self.assertFalse(info.is_animated)

    def test_inspect_rejects_other_formats(self):
        buffer = io.BytesIO()
        make_frames(1)[0].save(buffer, "PNG")

        with self.assertRaisesRegex(ValueError, "Expected a WebP image, got PNG"):
            inspect_animated_webp(buffer.getvalue())

    def test_prepare_image_flattens_animation(self):
        """Documents why animated stickers must not use photo_rupload."""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "animated.webp"
            path.write_bytes(make_webp(make_frames(3)))
            content, _ = prepare_image(str(path), min_size=(64, 64), aspect_ratios=None)

        with Image.open(io.BytesIO(content)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(getattr(image, "n_frames", 1), 1)


class VideoToAnimatedWebPTestCase(unittest.TestCase):
    def setUp(self):
        self.imageio_ffmpeg = __import__("imageio_ffmpeg")
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.tmpdir = Path(tmpdir.name)
        self.video = self.tmpdir / "video.mp4"
        writer = self.imageio_ffmpeg.write_frames(str(self.video), (96, 64), fps=10, macro_block_size=16)
        writer.send(None)
        for frame in make_frames(10, size=(96, 64)):
            writer.send(frame.tobytes())
        writer.close()

    def test_encodes_square_looping_animation(self):
        source = self.video.read_bytes()

        info = video_to_animated_webp(self.video, self.tmpdir / "out.webp", size=48, fps=10)

        self.assertEqual((info.width, info.height), (48, 48))
        self.assertGreaterEqual(info.distinct_frame_count, 5)
        self.assertAlmostEqual(info.duration_ms, 1000, delta=200)
        self.assertEqual(info.loop, 0)
        self.assertEqual(self.video.read_bytes(), source)

    def test_crop_selects_requested_square(self):
        output = self.tmpdir / "out.webp"

        video_to_animated_webp(self.video, output, size=32, fps=10, crop=(64, 0, 32))

        with Image.open(output) as image:
            red, _, blue = image.convert("RGB").getpixel((28, 28))
        self.assertGreater(blue, red)

    def test_rejects_crop_outside_video(self):
        with self.assertRaisesRegex(ValueError, "does not fit in a 96x64 video"):
            video_to_animated_webp(self.video, self.tmpdir / "out.webp", crop=(50, 0, 64))


class StickerMixinTestCase(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.client.authorization_data = {"ds_user_id": "1"}
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.path = Path(tmpdir.name) / "sticker.webp"

    @staticmethod
    def session(status_code=200, payload=None):
        session = mock.Mock(proxies={})
        session.post.return_value = mock.Mock(status_code=status_code, text="body")
        session.post.return_value.json.return_value = payload or {}
        return session

    def test_upload_sends_animated_bytes_unchanged(self):
        content = make_webp(make_frames(3))
        self.path.write_bytes(content)
        session = self.session(payload={"media_id": 987})
        response = {"data": {"xig_direct_configure_cutout_sticker": {"id": "1"}}}

        with (
            mock.patch("requests.Session", return_value=session),
            mock.patch.object(self.client, "private_graphql_www_request", return_value=response) as graphql,
            mock.patch.object(self.client, "photo_rupload") as photo_rupload,
        ):
            result = self.client.animated_sticker_upload(self.path)

        self.assertEqual(result, {"id": "1"})
        photo_rupload.assert_not_called()
        (url,), kwargs = session.post.call_args
        self.assertTrue(url.startswith("https://rupload.facebook.com/messenger_gif/"))
        self.assertEqual(kwargs["data"], content)
        self.assertEqual(inspect_animated_webp(kwargs["data"]).distinct_frame_count, 3)
        headers = kwargs["headers"]
        self.assertEqual(headers["image_type"], "FILE_ATTACHMENT")
        self.assertEqual(headers["render_as_sticker"], "1")
        self.assertEqual(headers["desired_upload_handler"], "animated_image")
        self.assertEqual(headers["x-entity-type"], "image/webp")
        self.assertEqual(headers["x-entity-length"], str(len(content)))
        params = json.loads(headers["x-instagram-rupload-params"])
        self.assertTrue(headers["x-entity-name"].startswith(params["upload_id"]))
        self.assertEqual(
            graphql.call_args.kwargs["variables"],
            {"data": {"media_id": "987", "creation_flow_type": "riff"}},
        )

    def test_upload_rejects_static_webp_before_any_request(self):
        make_frames(1)[0].save(self.path, "WEBP")

        with mock.patch.object(self.client, "_animated_image_rupload") as rupload:
            with self.assertRaisesRegex(ValueError, "at least two distinct frames"):
                self.client.animated_sticker_upload(self.path)
        rupload.assert_not_called()

    def test_rupload_raises_for_failed_upload(self):
        with mock.patch("requests.Session", return_value=self.session(status_code=500)):
            with self.assertRaisesRegex(ClientError, "messenger_gif upload POST failed: 500"):
                self.client._animated_image_rupload(b"webp", "1")

    def test_rupload_raises_when_media_id_is_missing(self):
        with mock.patch("requests.Session", return_value=self.session()):
            with self.assertRaisesRegex(ClientError, "messenger_gif response missing media_id"):
                self.client._animated_image_rupload(b"webp", "1")

    def test_configure_raises_for_graphql_errors(self):
        for response in ({"errors": [{"message": "failed"}]}, {"data": {}}, {"data": None}):
            with self.subTest(response=response):
                with mock.patch.object(self.client, "private_graphql_www_request", return_value=response):
                    with self.assertRaises(ClientGraphqlError):
                        self.client.animated_sticker_configure(987)

    def test_direct_stickers_requests_personal_collection(self):
        payload = {"edges": []}
        response = {"data": {"1$xig_igd_stickers_query(data:$data)": payload}}

        with mock.patch.object(self.client, "private_graphql_www_request", return_value=response) as graphql:
            self.assertEqual(self.client.direct_stickers(), payload)

        self.assertEqual(
            graphql.call_args.kwargs["variables"],
            {"data": {"sticker_types": ["CUTOUT_STICKER"], "request_surface": "direct_sticker"}},
        )
