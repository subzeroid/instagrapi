import requests
from PIL import Image, ImageDraw

from instagrapi.utils.sticker import inspect_animated_webp
from tests import helpers as _helpers
from tests.helpers import *


class ClientAnimatedStickerTestCase(_helpers.ClientPrivateTestCase):
    def __init__(self, *args, **kwargs):
        # Skip the login that ClientPrivateTestCase performs during collection.
        self.cl = None
        unittest.TestCase.__init__(self, *args, **kwargs)

    def setUp(self):
        if not TEST_ACCOUNTS_URL:
            self.skipTest("TEST_ACCOUNTS_URL is required for animated sticker live tests")
        self.cl = _helpers.client_from_test_account(_helpers.fetch_test_accounts(count=1)[0])

    def make_animated_webp(self):
        frames = []
        for index in range(8):
            frame = Image.new("RGB", (256, 256), "navy")
            ImageDraw.Draw(frame).rectangle([index * 24, 80, index * 24 + 64, 176], fill="orange")
            frames.append(frame)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = Path(tmpdir.name) / "sticker.webp"
        frames[0].save(path, "WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0)
        return path

    def test_animated_sticker_upload_keeps_frames(self):
        webp = self.make_animated_webp()
        uploaded = inspect_animated_webp(webp)
        self.assertEqual(uploaded.distinct_frame_count, 8)

        sticker = self.cl.animated_sticker_upload(webp)
        sticker_id = sticker["id"]
        try:
            section = self.cl.private_request(
                "media/sticker_tray_section/",
                params={"surface": "STORIES", "section_name": "custom_stickers"},
            )
            saved = {item["id"]: item for item in section["stickers"]}
            self.assertIn(sticker_id, saved)
            served = inspect_animated_webp(requests.get(saved[sticker_id]["image_url"], timeout=30).content)
            self.assertEqual(served.frame_count, uploaded.frame_count)
            self.assertTrue(served.is_animated)
            self.assertEqual(served.loop, 0)
        finally:
            self.cl.private_request(
                "media/delete_cutout_sticker/", {"cutout_sticker_id": sticker_id.rsplit("_", 1)[-1]}
            )
