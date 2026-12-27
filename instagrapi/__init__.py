import logging
from copy import deepcopy
from importlib.metadata import PackageNotFoundError, version
from typing import Optional
from urllib.parse import urlparse

import requests
from requests.packages.urllib3.exceptions import InsecureRequestWarning

from instagrapi.mixins.account import AccountMixin
from instagrapi.mixins.album import DownloadAlbumMixin, UploadAlbumMixin
from instagrapi.mixins.attestation import DeviceAttestationMixin
from instagrapi.mixins.auth import LoginMixin
from instagrapi.mixins.bloks import BloksMixin
from instagrapi.mixins.challenge import ChallengeResolveMixin
from instagrapi.mixins.clip import ClipMixin, DownloadClipMixin, UploadClipMixin
from instagrapi.mixins.collection import CollectionMixin
from instagrapi.mixins.comment import CommentMixin
from instagrapi.mixins.crossposting import CrossPostingMixin
from instagrapi.mixins.direct import DirectMixin
from instagrapi.mixins.explore import ExploreMixin
from instagrapi.mixins.fbsearch import FbSearchMixin
from instagrapi.mixins.fundraiser import FundraiserMixin
from instagrapi.mixins.graphql import PrivateGraphQLRequestMixin
from instagrapi.mixins.hashtag import HashtagMixin
from instagrapi.mixins.highlight import HighlightMixin
from instagrapi.mixins.igtv import DownloadIGTVMixin, UploadIGTVMixin
from instagrapi.mixins.insights import InsightsMixin
from instagrapi.mixins.location import LocationMixin
from instagrapi.mixins.media import MediaMixin
from instagrapi.mixins.multiple_accounts import MultipleAccountsMixin
from instagrapi.mixins.note import NoteMixin
from instagrapi.mixins.notification import NotificationMixin
from instagrapi.mixins.password import PasswordMixin
from instagrapi.mixins.photo import DownloadPhotoMixin, UploadPhotoMixin
from instagrapi.mixins.private import PrivateRequestMixin
from instagrapi.mixins.public import (
    ProfilePublicMixin,
    PublicRequestMixin,
    TopSearchesPublicMixin,
)
from instagrapi.mixins.quicksnap import QuickSnapMixin
from instagrapi.mixins.realtime import RealtimeMixin
from instagrapi.mixins.share import ShareMixin
from instagrapi.mixins.signup import SignUpMixin
from instagrapi.mixins.sticker import StickerMixin
from instagrapi.mixins.story import StoryMixin
from instagrapi.mixins.timeline import ReelsMixin
from instagrapi.mixins.totp import TOTPMixin
from instagrapi.mixins.track import TrackMixin
from instagrapi.mixins.user import UserMixin
from instagrapi.mixins.video import DownloadVideoMixin, UploadVideoMixin

requests.packages.urllib3.disable_warnings(InsecureRequestWarning)

# Used as fallback logger if another is not provided.
DEFAULT_LOGGER = logging.getLogger("instagrapi")

try:
    __version__ = version("instagrapi")
except PackageNotFoundError:
    __version__ = "0.0.0"


class Client(
    PublicRequestMixin,
    ChallengeResolveMixin,
    PrivateRequestMixin,
    PrivateGraphQLRequestMixin,
    CrossPostingMixin,
    TopSearchesPublicMixin,
    ProfilePublicMixin,
    LoginMixin,
    ShareMixin,
    TrackMixin,
    FbSearchMixin,
    HighlightMixin,
    DownloadPhotoMixin,
    UploadPhotoMixin,
    DownloadVideoMixin,
    UploadVideoMixin,
    DownloadAlbumMixin,
    NotificationMixin,
    UploadAlbumMixin,
    DownloadIGTVMixin,
    UploadIGTVMixin,
    MediaMixin,
    UserMixin,
    InsightsMixin,
    CollectionMixin,
    AccountMixin,
    DirectMixin,
    LocationMixin,
    HashtagMixin,
    CommentMixin,
    StoryMixin,
    StickerMixin,
    PasswordMixin,
    SignUpMixin,
    ClipMixin,
    DownloadClipMixin,
    UploadClipMixin,
    ReelsMixin,
    ExploreMixin,
    DeviceAttestationMixin,
    BloksMixin,
    TOTPMixin,
    MultipleAccountsMixin,
    NoteMixin,
    QuickSnapMixin,
    FundraiserMixin,
    RealtimeMixin,
):
    proxy = None

    def __init__(
        self,
        settings: Optional[dict] = None,
        proxy: Optional[str] = None,
        delay_range: Optional[list] = None,
        logger=DEFAULT_LOGGER,
        override_app_version: bool = False,
        **kwargs,
    ):
        self._users_cache = {}
        self._userhorts_cache = {}
        self._usernames_cache = {}
        self._users_following = {}
        self._users_followers = {}
        self._medias_cache = {}
        self._stories_cache = {}
        self.tls_verify = kwargs.pop("tls_verify", True)
        self.request_timeout = kwargs.pop("request_timeout", 1)
        self.public_request_retries_count = kwargs.pop("public_request_retries_count", 3)
        self.public_request_retries_timeout = kwargs.pop("public_request_retries_timeout", 2)
        self.session_retry_total = kwargs.pop("session_retry_total", 3)
        self.session_retry_backoff_factor = kwargs.pop("session_retry_backoff_factor", 2)
        self.session_retry_statuses = list(kwargs.pop("session_retry_statuses", [429, 500, 502, 503, 504]))
        self.timezone_offset = kwargs.pop("timezone_offset", -14400)
        self.timezone_name = kwargs.pop("timezone_name", "")
        self.push_disabled = kwargs.pop("push_disabled", True)

        super().__init__(**kwargs)

        self.settings = deepcopy(settings or {})
        self.override_app_version = override_app_version
        self.logger = logger
        self.delay_range = delay_range

        self.set_proxy(proxy)

        self.init()

    def set_proxy(self, dsn: Optional[str]):
        if dsn:
            assert isinstance(dsn, str), f'Proxy must been string (URL), but now "{dsn}" ({type(dsn)})'
            self.proxy = dsn
            proxy_href = "{scheme}{href}".format(
                scheme="http://" if not urlparse(self.proxy).scheme else "",
                href=self.proxy,
            )
            proxies = {
                "http": proxy_href,
                "https": proxy_href,
            }
            self.public.proxies = self.private.proxies = proxies
            if hasattr(self, "graphql"):
                self.graphql.proxies = proxies
            return True
        self.public.proxies = self.private.proxies = {}
        if hasattr(self, "graphql"):
            self.graphql.proxies = {}
        return False
