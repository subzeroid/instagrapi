from tests import helpers as _helpers
from tests.helpers import *


class ClientCutoutStickerTestCase(_helpers.ClientPrivateTestCase):
    """Test cases for Cutout Sticker functionality (PR #2342)"""

    def __init__(self, *args, **kwargs):
        self.cl = None
        return unittest.TestCase.__init__(self, *args, **kwargs)

    def setUp(self):
        if not TEST_ACCOUNTS_URL:
            self.skipTest("TEST_ACCOUNTS_URL is required for Cutout Sticker live tests")
        last_error = None
        for account in _helpers.fetch_test_accounts(count=20):
            try:
                self.cl = _helpers.client_from_test_account(account)
                return
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
        self.skipTest(f"Could not login with any test account: {last_error}")

    def test_photo_upload_to_cutout_sticker_bypass_ai(self):
        """Test uploading a photo as cutout sticker with AI bypass (full image selection)"""
        path = self.copy_media_fixture("examples/kanada.jpg")
        self.assertIsInstance(path, Path)
        media = None
        try:
            # Upload as cutout sticker with bypass_ai=True (default)
            media = self.cl.photo_upload_to_cutout_sticker(path, bypass_ai=True)
            self.assertIsInstance(media, Media)
            self.assertUploadedMediaAccessible(media, media_type=1)
        finally:
            if media:
                self.cl.media_delete_cutout_sticker(media.pk)

    def test_photo_upload_to_cutout_sticker_with_ai(self):
        """Test uploading a photo as cutout sticker with AI detection"""
        path = self.copy_media_fixture("examples/kanada.jpg")
        self.assertIsInstance(path, Path)
        media = None
        try:
            # Upload as cutout sticker with AI detection
            media = self.cl.photo_upload_to_cutout_sticker(path, bypass_ai=False)
            self.assertIsInstance(media, Media)
            self.assertUploadedMediaAccessible(media, media_type=1)
        finally:
            if media:
                self.cl.media_delete_cutout_sticker(media.pk)

    def test_video_upload_to_cutout_sticker(self):
        """Test creating a static cutout sticker from a video"""
        path = self.make_video_fixture(label="cutout sticker video")
        media = None
        try:
            media = self.cl.video_upload_to_cutout_sticker(path)
            self.assertIsInstance(media, Media)
            self.assertUploadedMediaAccessible(media, media_type=1)
        finally:
            if media:
                self.cl.media_delete_cutout_sticker(media.pk)
