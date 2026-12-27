import io
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Literal, Union, get_args, get_origin, get_type_hints

from PIL import Image

from instagrapi.exceptions import ClipNotUpload
from instagrapi.extractors import extract_media_v1
from instagrapi.types import StoryBuild
from tests.helpers import *


class UploadRegressionTestCase(unittest.TestCase):
    def build_client(self):
        client = Client()
        client.settings = {}
        client._user_id = "1"
        client.uuid = "uuid"
        client.android_device_id = "device"
        client.client_session_id = "client-session"
        client.timezone_offset = 0
        client.last_json = {}
        client.last_response = None
        client.set_device({})
        client.with_default_data = lambda data: data
        client.request_log = lambda response: None
        client.expose = lambda: None
        # Upload helpers inspect the current feed before configuration; keep the fixture offline.
        client.user_medias_v1 = mock.Mock(return_value=[])
        return client

    def build_media_payload(self, media_type=2):
        payload = {
            "pk": "1",
            "id": "1_1",
            "code": "abc",
            "taken_at": 1710000000,
            "media_type": media_type,
            "caption": {"text": "caption"},
            "user": {
                "pk": "1",
                "username": "example",
                "profile_pic_url": "https://example.com/profile.jpg",
            },
            "like_count": 0,
        }
        if media_type == 2:
            payload["video_versions"] = [
                {
                    "url": "https://example.com/video.mp4",
                    "width": 720,
                    "height": 1280,
                }
            ]
            payload["image_versions2"] = {
                "candidates": [
                    {
                        "url": "https://example.com/thumbnail.jpg",
                        "width": 720,
                        "height": 1280,
                    }
                ]
            }
        else:
            payload["image_versions2"] = {
                "candidates": [
                    {
                        "url": "https://example.com/photo.jpg",
                        "width": 720,
                        "height": 720,
                    }
                ]
            }
        return payload

    def assert_fb_destination_type_literal(self, method_name, parameter_name):
        hints = get_type_hints(getattr(Client, method_name))
        annotation = hints[parameter_name]
        self.assertIs(get_origin(annotation), Union)
        self.assertIn(type(None), get_args(annotation))
        literal_args = [arg for arg in get_args(annotation) if get_origin(arg) is Literal]
        self.assertEqual(1, len(literal_args))
        self.assertEqual(("USER", "PAGE"), get_args(literal_args[0]))

    def test_clip_share_to_fb_destination_type_annotations_are_literal(self):
        self.assert_fb_destination_type_literal("clip_share_to_fb_destination", "destination_type")
        self.assert_fb_destination_type_literal("clip_share_to_fb_extra_data", "destination_type")
        self.assert_fb_destination_type_literal("clip_upload", "fb_destination_type")
        self.assert_fb_destination_type_literal("media_share_to_fb_destination", "destination_type")
        self.assert_fb_destination_type_literal("media_share_to_fb_extra_data", "destination_type")
        for method_name in ("photo_upload", "video_upload", "album_upload"):
            self.assert_fb_destination_type_literal(method_name, "fb_destination_type")

    def build_story(self, story_pk="10", media_type=1):
        return Story(
            pk=str(story_pk),
            id=f"{story_pk}_1",
            code=f"story{story_pk}",
            taken_at=datetime.now(UTC()),
            media_type=media_type,
            product_type="story",
            thumbnail_url="https://example.com/story.jpg",
            user=UserShort(
                pk="1",
                username="example",
                profile_pic_url="https://example.com/profile.jpg",
            ),
            sponsor_tags=[],
            mentions=[],
            links=[],
            hashtags=[],
            locations=[],
            stickers=[],
        )

    def test_clip_share_to_fb_config_requests_reel_facebook_config(self):
        client = self.build_client()
        expected = {"status": "ok", "eligible": True}

        with mock.patch.object(client, "private_request", return_value=expected) as private_request:
            result = client.clip_share_to_fb_config()

        private_request.assert_called_once()
        endpoint = private_request.call_args.args[0]
        params = private_request.call_args.kwargs["params"]
        self.assertEqual(endpoint, "clips/user/share_to_fb_config/")
        device_status = json.loads(params["device_status"])
        self.assertEqual(device_status["chip_vendor"], "others")
        self.assertFalse(device_status["hw_av1_dec"])
        self.assertEqual(result, expected)

    def test_clip_interest_topics_requests_reel_topic_catalog(self):
        client = self.build_client()
        expected = {
            "sub_interests": [
                {"name": "Technology", "fit_id": 607271032992452},
            ],
            "status": "ok",
        }

        with mock.patch.object(client, "private_request", return_value=expected) as private_request:
            result = client.clip_interest_topics()

        private_request.assert_called_once_with(
            "interest_nux/list_all/",
            params={"caller": "INTEREST_NUX"},
            with_signature=False,
        )
        self.assertEqual(result, expected["sub_interests"])

    def test_clip_share_to_fb_unified_config_requests_android_cxp_query(self):
        client = self.build_client()
        response = {"data": {"xcxp_unified_crossposting_configs_root": {}}}

        with (
            mock.patch.object(client, "private_graphql_www_request", return_value=response) as graphql_request,
            mock.patch.object(client, "private_graphql_query_request") as legacy_graphql_request,
        ):
            result = client.clip_share_to_fb_unified_config()

        legacy_graphql_request.assert_not_called()
        graphql_request.assert_called_once()
        kwargs = graphql_request.call_args.kwargs
        self.assertEqual(kwargs["friendly_name"], "CrosspostingUnifiedConfigsQuery")
        self.assertEqual(kwargs["client_doc_id"], "216179630714134719310007237117")
        self.assertEqual(kwargs["domain"], "i.instagram.com")
        self.assertIsNone(kwargs["purpose"])
        self.assertEqual(
            kwargs["extra_headers"],
            {
                "Priority": "u=3, i",
                "X-FB-RMD": "state=URL_ELIGIBLE",
                "X-Root-Field-Name": "xcxp_unified_crossposting_configs_root",
            },
        )
        self.assertEqual(
            kwargs["variables"],
            {
                "configs_request": {
                    "source_app": "IG",
                    "crosspost_app_surface_list": [
                        {
                            "source_surface": "STORY",
                            "destination_app": "FB",
                            "destination_surface": "STORY",
                        },
                        {
                            "source_surface": "FEED",
                            "destination_app": "FB",
                            "destination_surface": "FEED",
                        },
                        {
                            "source_surface": "REELS",
                            "destination_app": "FB",
                            "destination_surface": "REELS",
                        },
                    ],
                }
            },
        )
        self.assertEqual(
            result,
            {
                "data": {"xcxp_unified_crossposting_configs_root": {}},
                "status": "ok",
            },
        )

    def test_media_share_to_fb_unified_config_requests_android_graphql_www(self):
        client = self.build_client()
        response = {"data": {"xcxp_unified_crossposting_configs_root": {}}}

        with (
            mock.patch.object(client, "private_graphql_www_request", return_value=response) as graphql_request,
            mock.patch.object(client, "private_graphql_query_request") as legacy_graphql_request,
        ):
            result = client.media_share_to_fb_unified_config()

        legacy_graphql_request.assert_not_called()
        graphql_request.assert_called_once()
        kwargs = graphql_request.call_args.kwargs
        self.assertEqual(kwargs["friendly_name"], "CrosspostingUnifiedConfigsQuery")
        self.assertEqual(kwargs["client_doc_id"], "216179630714134719310007237117")
        self.assertEqual(kwargs["domain"], "i.instagram.com")
        self.assertIsNone(kwargs["purpose"])
        self.assertEqual(
            kwargs["extra_headers"],
            {
                "Priority": "u=3, i",
                "X-FB-RMD": "state=URL_ELIGIBLE",
                "X-Root-Field-Name": "xcxp_unified_crossposting_configs_root",
            },
        )
        self.assertEqual(
            kwargs["variables"],
            {
                "configs_request": {
                    "source_app": "IG",
                    "crosspost_app_surface_list": [
                        {
                            "source_surface": "STORY",
                            "destination_app": "FB",
                            "destination_surface": "STORY",
                        },
                        {
                            "source_surface": "FEED",
                            "destination_app": "FB",
                            "destination_surface": "FEED",
                        },
                        {
                            "source_surface": "REELS",
                            "destination_app": "FB",
                            "destination_surface": "REELS",
                        },
                    ],
                }
            },
        )
        self.assertEqual(
            result,
            {
                "data": {"xcxp_unified_crossposting_configs_root": {}},
                "status": "ok",
            },
        )

    def test_media_share_to_fb_connected_services_config_requests_android_fx_query(self):
        client = self.build_client()
        response = {"data": {"fx_service_cache": {"services": []}}}

        with mock.patch.object(
            client,
            "private_graphql_www_request",
            return_value=response,
        ) as graphql_request:
            result = client.media_share_to_fb_connected_services_config()

        graphql_request.assert_called_once_with(
            friendly_name="FxIgConnectedServicesInfoQuery",
            variables={
                "service_names": ["CROSS_POSTING_SETTING"],
                "custom_partner_params": [
                    {"value": "FB", "key": "CROSSPOSTING_DESTINATION_APP"},
                    {"value": "", "key": "CROSSPOSTING_SHARE_TO_SURFACE"},
                    {
                        "value": "true",
                        "key": "OVERRIDE_USER_VALIDATION_WITH_CXP_ELIGIBILITY_RULE",
                    },
                ],
                "client_caller_name": "ig_android_service_cache_crossposting_setting",
                "caller_name": "fx_product_foundation_client_FXOnline_client_cache",
            },
            client_doc_id="21631519911413744205623093060",
            domain="i.instagram.com",
            extra_headers={
                "Priority": "u=3, i",
                "X-FB-RMD": "state=URL_ELIGIBLE",
                "X-Root-Field-Name": "fx_service_cache",
            },
            purpose=None,
        )
        self.assertEqual(
            result,
            {
                "data": {"fx_service_cache": {"services": []}},
                "status": "ok",
            },
        )

    def test_media_share_to_fb_destination_falls_back_to_connected_services_identity(self):
        client = self.build_client()
        unified_config = {
            "data": {"xcxp_unified_crossposting_configs_root": {"configs": []}},
            "status": "ok",
        }
        connected_services_config = {
            "data": {
                "1$fx_service_cache(caller_name:$caller_name)": {
                    "services": [
                        {
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "feed-service-destination",
                                            "identity_type": "FB_USER",
                                            "surface_to_xpost_eligibilities": [
                                                {"surface": "FEED", "is_eligible": True},
                                                {"surface": "REELS", "is_eligible": False},
                                            ],
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                }
            },
            "status": "ok",
        }

        with (
            mock.patch.object(
                client,
                "media_share_to_fb_unified_config",
                return_value=unified_config,
            ) as unified,
            mock.patch.object(
                client,
                "media_share_to_fb_connected_services_config",
                return_value=connected_services_config,
            ) as connected_services,
        ):
            destination = client.media_share_to_fb_destination()

        self.assertEqual(unified.call_count, 2)
        connected_services.assert_called_once_with()
        self.assertEqual(
            destination,
            {
                "destination_id": "feed-service-destination",
                "destination_type": "USER",
            },
        )

    def test_media_share_to_fb_destination_selects_feed_and_normalizes_identity_type(self):
        client = self.build_client()
        config = {
            "data": {
                "xcxp_unified_crossposting_configs_root": {
                    "configs": [
                        {
                            "source_surface": "REELS",
                            "destination_app": "FB",
                            "destination_surface": "REELS",
                            "destination": {
                                "destination_id": "reels-destination",
                                "destination_type": "USER",
                            },
                        },
                        {
                            "source_surface": "FEED",
                            "destination_app": "FB",
                            "destination_surface": "FEED",
                            "destination": {
                                "obfuscated_identity_id": "feed-destination",
                                "identity_type": "FB_PAGE",
                            },
                        },
                    ]
                }
            }
        }

        destination = client.media_share_to_fb_destination(config=config)

        self.assertEqual(
            destination,
            {
                "destination_id": "feed-destination",
                "destination_type": "PAGE",
            },
        )

    def test_media_share_to_fb_destination_applies_partial_type_override_to_unified_identity(self):
        client = self.build_client()
        config = {
            "data": {
                "xcxp_unified_crossposting_configs_root": {
                    "configs": [
                        {
                            "source_surface": "FEED",
                            "destination_app": "FB",
                            "destination_surface": "FEED",
                            "destination": {
                                "destination_id": "feed-destination",
                                "destination_type": "USER",
                            },
                        }
                    ]
                }
            }
        }

        destination = client.media_share_to_fb_destination(
            config=config,
            destination_type="PAGE",
        )

        self.assertEqual(
            destination,
            {
                "destination_id": "feed-destination",
                "destination_type": "PAGE",
            },
        )

    def test_media_share_to_fb_destination_extracts_feed_service_identity_mapping(self):
        client = self.build_client()
        config = {
            "data": {
                "fx_service_cache": {
                    "services": [
                        {
                            "custom_service_data": {
                                "auto_xpost_setting": [
                                    {
                                        "is_auto_crosspost_enabled": True,
                                        "source_surface": "STORY",
                                    },
                                    {
                                        "is_auto_crosspost_enabled": True,
                                        "source_surface": "FEED",
                                    },
                                ]
                            },
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "feed-service-destination",
                                            "identity_type": "FB_USER",
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                }
            }
        }

        destination = client.media_share_to_fb_destination(config=config)

        self.assertEqual(
            destination,
            {
                "destination_id": "feed-service-destination",
                "destination_type": "USER",
            },
        )

    def test_media_share_to_fb_destination_rejects_ineligible_connected_service_identity(self):
        client = self.build_client()
        config = {
            "data": {
                "fx_service_cache": {
                    "services": [
                        {
                            "custom_service_data": {
                                "auto_xpost_setting": [
                                    {
                                        "is_auto_crosspost_enabled": True,
                                        "source_surface": "FEED",
                                    }
                                ]
                            },
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "ineligible-feed-destination",
                                            "identity_type": "FB_USER",
                                            "surface_to_xpost_eligibilities": [
                                                {
                                                    "surface": "FEED",
                                                    "is_eligible": False,
                                                }
                                            ],
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                }
            }
        }

        with self.assertRaises(ClientError):
            client.media_share_to_fb_destination(config=config)

    def test_media_share_to_fb_destination_applies_partial_id_override_to_connected_service_identity(self):
        client = self.build_client()
        config = {
            "data": {
                "fx_service_cache": {
                    "services": [
                        {
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "service-destination",
                                            "identity_type": "FB_USER",
                                            "surface_to_xpost_eligibilities": [
                                                {"surface": "FEED", "is_eligible": True}
                                            ],
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                }
            }
        }

        destination = client.media_share_to_fb_destination(
            config=config,
            destination_id="override-destination",
        )

        self.assertEqual(
            destination,
            {
                "destination_id": "override-destination",
                "destination_type": "USER",
            },
        )

    def test_media_share_to_fb_extra_data_builds_feed_crosspost_payload(self):
        client = self.build_client()

        extra_data = client.media_share_to_fb_extra_data(
            destination_id="fb-destination",
            destination_type="USER",
            validation_bypass=["AUTO_CROSSPOST_SETTING"],
            attempt_id="attempt-id",
        )

        self.assertEqual(
            extra_data,
            {
                "share_to_facebook": "1",
                "share_to_fb_destination_id": "fb-destination",
                "share_to_fb_destination_type": "USER",
                "share_to_facebook_validation_bypass": ["AUTO_CROSSPOST_SETTING"],
                "no_token_crosspost": "1",
                "attempt_id": "attempt-id",
            },
        )

    def test_media_share_to_threads_config_requests_linked_profile_query(self):
        client = self.build_client()
        response = {
            "data": {
                "xcxp_fetch_linked_threads_profile": {
                    "id": "threads-destination",
                    "username": "threads-user",
                }
            }
        }

        with (
            mock.patch.object(client, "private_graphql_www_request", return_value=response) as graphql_request,
            mock.patch.object(client, "private_graphql_query_request") as legacy_graphql_request,
        ):
            result = client.media_share_to_threads_config()

        legacy_graphql_request.assert_not_called()
        graphql_request.assert_called_once_with(
            friendly_name="LinkedBarcelonaProfileQuery",
            variables={},
            client_doc_id="1294688273527445410149299611",
            domain="i.instagram.com",
            extra_headers={
                "Priority": "u=3, i",
                "X-FB-RMD": "state=URL_ELIGIBLE",
                "X-Root-Field-Name": "xcxp_fetch_linked_threads_profile",
            },
            purpose=None,
        )
        self.assertEqual(
            result,
            {
                "data": {
                    "xcxp_fetch_linked_threads_profile": {
                        "id": "threads-destination",
                        "username": "threads-user",
                    }
                },
                "status": "ok",
            },
        )

    def test_media_share_to_threads_config_falls_back_when_graphql_www_rejects_unlinked_account(self):
        client = self.build_client()
        response = {"data": {"xcxp_fetch_linked_threads_profile": None}, "status": "ok"}

        with (
            mock.patch.object(
                client,
                "private_graphql_www_request",
                side_effect=ClientGraphqlError("GraphQL rejected the unlinked profile query"),
            ) as graphql_www_request,
            mock.patch.object(
                client,
                "private_graphql_query_request",
                return_value=response,
            ) as legacy_graphql_request,
        ):
            result = client.media_share_to_threads_config()

        graphql_www_request.assert_called_once()
        legacy_graphql_request.assert_called_once_with(
            friendly_name="LinkedBarcelonaProfileQuery",
            root_field_name="xcxp_fetch_linked_threads_profile",
            variables={},
            client_doc_id="1294688273527445410149299611",
            priority="u=3, i",
            extra_headers={"X-FB-RMD": "state=URL_ELIGIBLE"},
        )
        self.assertEqual(result, response)

    def test_media_share_to_threads_destination_extracts_linked_profile_id(self):
        client = self.build_client()

        destination = client.media_share_to_threads_destination(
            config={
                "data": {
                    "xcxp_fetch_linked_threads_profile": {
                        "id": "threads-destination",
                        "username": "threads-user",
                        "profile_pic_url": "https://example.com/threads.jpg",
                    }
                }
            }
        )

        self.assertEqual(
            destination,
            {
                "destination_id": "threads-destination",
                "username": "threads-user",
                "profile_pic_url": "https://example.com/threads.jpg",
            },
        )

    def test_media_share_to_threads_destination_rejects_unlinked_profile(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.media_share_to_threads_destination(config={"data": {"xcxp_fetch_linked_threads_profile": None}})

        self.assertIn("no linked Threads profile", str(ctx.exception))

    def test_media_share_to_threads_extra_data_builds_android_payload(self):
        client = self.build_client()

        extra_data = client.media_share_to_threads_extra_data(
            destination_id="threads-destination",
            validation_bypass=["AUTO_CROSSPOST_SETTING"],
        )

        self.assertEqual(
            extra_data,
            {
                "share_to_threads": "1",
                "share_to_threads_destination_id": "threads-destination",
                "share_to_threads_validation_bypass": ["AUTO_CROSSPOST_SETTING"],
            },
        )

    def test_media_crossposting_extra_data_combines_destinations_without_mutating_input(self):
        client = self.build_client()
        original = {"disable_comments": 1, "attempt_id": "caller-attempt"}

        with mock.patch.object(
            client,
            "media_share_to_fb_extra_data",
            return_value={"share_to_facebook": "1", "attempt_id": "generated-attempt"},
        ) as facebook_extra:
            with mock.patch.object(
                client,
                "media_share_to_threads_extra_data",
                return_value={
                    "share_to_threads": "1",
                    "share_to_threads_destination_id": "threads-destination",
                },
            ) as threads_extra:
                result = client._media_crossposting_extra_data(
                    original,
                    share_to_facebook=True,
                    share_to_threads=True,
                    fb_destination_id="fb-destination",
                    fb_destination_type="PAGE",
                    threads_destination_id="threads-destination",
                )

        self.assertEqual(original, {"disable_comments": 1, "attempt_id": "caller-attempt"})
        self.assertEqual(
            result,
            {
                "share_to_facebook": "1",
                "share_to_threads": "1",
                "share_to_threads_destination_id": "threads-destination",
                "disable_comments": 1,
                "attempt_id": "caller-attempt",
            },
        )
        facebook_extra.assert_called_once_with(
            destination_id="fb-destination",
            destination_type="PAGE",
            validation_bypass=None,
        )
        threads_extra.assert_called_once_with(
            destination_id="threads-destination",
            validation_bypass=None,
        )

    def test_extract_media_preserves_crosspost_metadata(self):
        payload = self.build_media_payload(media_type=1)
        payload.update(
            {
                "crosspost": ["FB", "IG", "THREADS"],
                "crosspost_metadata": {
                    "fb_crosspost_fbid": "fb-media-id",
                    "threads_crosspost_id": "threads-media-id",
                },
                "has_shared_to_fb": 3,
            }
        )

        media = extract_media_v1(payload)

        self.assertEqual(media.crosspost, ["FB", "IG", "THREADS"])
        self.assertEqual(
            media.crosspost_metadata,
            {
                "fb_crosspost_fbid": "fb-media-id",
                "threads_crosspost_id": "threads-media-id",
            },
        )
        self.assertEqual(media.has_shared_to_fb, 3)

    def test_photo_rupload_sends_private_auth_headers(self):
        client = self.build_client()
        client.authorization_data = {
            "ds_user_id": "1",
            "sessionid": "1:session",
            "should_use_header_over_cookies": True,
        }
        response = Mock(status_code=200)
        opened = Mock()
        opened.__enter__ = Mock(return_value=Mock(size=(720, 720)))
        opened.__exit__ = Mock(return_value=False)

        with mock.patch("instagrapi.mixins.photo.prepare_image", return_value=(b"photo-bytes", (720, 720))):
            with mock.patch("instagrapi.mixins.photo.Image.open", return_value=opened):
                with mock.patch("random.randint", return_value=1234567890):
                    with mock.patch.object(client.private, "post", return_value=response) as private_post:
                        upload_id, width, height = client.photo_rupload(Path("image.jpg"), upload_id="upload-id")

        self.assertEqual((upload_id, width, height), ("upload-id", 720, 720))
        headers = private_post.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], client.authorization)
        self.assertEqual(headers["IG-U-DS-USER-ID"], "1")
        self.assertEqual(headers["X-Entity-Length"], "11")
        self.assertEqual(headers["X-Entity-Name"], "upload-id_0_1234567890")

    def test_photo_story_fit_resize_letterboxes_without_cropping(self):
        client = self.build_client()
        ok_response = Mock(status_code=200)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "wide.jpg"
            image = Image.new("RGB", (1280, 720), "green")
            image.paste("red", (0, 0, 320, 720))
            image.paste("blue", (960, 0, 1280, 720))
            image.save(path)

            with mock.patch.object(client.private, "post", return_value=ok_response) as private_post:
                upload_id, width, height = client.photo_rupload(
                    path,
                    upload_id="upload-id",
                    for_story=True,
                    resize_mode="fit",
                )

        self.assertEqual((upload_id, width, height), ("upload-id", 1080, 1920))
        uploaded = private_post.call_args.kwargs["data"]
        with Image.open(io.BytesIO(uploaded)) as prepared:
            self.assertEqual(prepared.size, (1080, 1920))
            self.assertEqual(prepared.getpixel((10, 960)), (254, 0, 0))
            self.assertEqual(prepared.getpixel((1070, 960)), (0, 0, 254))
            self.assertEqual(prepared.getpixel((540, 100)), (0, 0, 0))

    def test_clip_share_to_fb_destination_normalizes_current_reel_destination_fields(self):
        client = self.build_client()

        result = client.clip_share_to_fb_destination(
            config={
                "enabled": True,
                "is_account_linked": True,
                "share_to_fb_destination_id": "fb-destination-id",
                "share_to_fb_destination_type": "page",
                "share_to_fb_destination_audience_type": "PUBLIC",
                "reels_cross_app_share_fb_validation_check_bypass": True,
                "status": "ok",
            }
        )

        self.assertEqual(
            result,
            {
                "destination_id": "fb-destination-id",
                "destination_type": "PAGE",
                "destination_audience_type": "PUBLIC",
                "validation_bypass": ["AUTO_CROSSPOST_SETTING"],
                "validation_check_bypass": True,
            },
        )

    def test_clip_share_to_fb_extra_data_preserves_normalized_destination_bypass(self):
        client = self.build_client()
        destination = client.clip_share_to_fb_destination(
            config={},
            destination_id="fb-destination-id",
            destination_type="USER",
            validation_check_bypass=True,
        )

        result = client.clip_share_to_fb_extra_data(
            config=destination,
            attempt_id="attempt-id",
        )

        self.assertEqual(
            result["share_to_facebook_validation_bypass"],
            '["AUTO_CROSSPOST_SETTING"]',
        )

    def test_clip_share_to_fb_destination_rejects_unavailable_config_without_destination(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.clip_share_to_fb_destination(
                config={
                    "share_to_fb_unavailable": True,
                    "status": "ok",
                }
            )

        self.assertIn("unavailable", str(ctx.exception))

    def test_clip_share_to_fb_destination_does_not_use_account_id_as_destination(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.clip_share_to_fb_destination(
                config={
                    "enabled": True,
                    "is_account_linked": True,
                    "account_id": "account-center-or-linking-id",
                    "posting_type": "USER",
                    "status": "ok",
                }
            )

        self.assertIn("no destination", str(ctx.exception))

    def test_clip_share_to_fb_destination_falls_back_to_unified_reels_fb_destination(self):
        client = self.build_client()
        unified_config = {
            "data": {
                "1$xcxp_unified_crossposting_configs_root(configs_request:$configs_request)": {
                    "configs": [
                        {
                            "source_surface": "FEED",
                            "destination_app": "FB",
                            "destination_surface": "FEED",
                            "destination": {
                                "destination_id": "feed-destination-id",
                                "destination_type": "USER",
                            },
                        },
                        {
                            "source_surface": "REELS",
                            "destination_app": "FB",
                            "destination_surface": "REELS",
                            "destination": {
                                "destination_id": "reels-destination-id",
                                "destination_type": "page",
                                "destination_audience_type": "PUBLIC",
                            },
                        },
                    ]
                }
            },
            "status": "ok",
        }

        with (
            mock.patch.object(
                client,
                "clip_share_to_fb_config",
                return_value={"share_to_fb_unavailable": True, "status": "ok"},
            ) as share_to_fb_config,
            mock.patch.object(client, "clip_share_to_fb_unified_config", return_value=unified_config) as unified,
        ):
            result = client.clip_share_to_fb_destination()

        share_to_fb_config.assert_called_once()
        unified.assert_called_once()
        self.assertEqual(
            result,
            {
                "destination_id": "reels-destination-id",
                "destination_type": "PAGE",
                "destination_audience_type": "PUBLIC",
                "validation_bypass": ["AUTO_CROSSPOST_SETTING"],
                "validation_check_bypass": True,
            },
        )

    def test_clip_share_to_fb_unified_destination_tries_android_surface_variants(self):
        client = self.build_client()
        default_config = {
            "data": {
                "xcxp_unified_crossposting_configs_root": {
                    "configs": [],
                }
            },
            "status": "ok",
        }
        reels_only_config = {
            "data": {
                "xcxp_unified_crossposting_configs_root": {
                    "configs": [
                        {
                            "source_surface": "REELS",
                            "destination_app": "FB",
                            "destination_surface": "REELS",
                            "destination": {
                                "destination_id": "reels-destination-id",
                                "destination_type": "USER",
                            },
                        },
                    ],
                }
            },
            "status": "ok",
        }

        with mock.patch.object(
            client,
            "clip_share_to_fb_unified_config",
            side_effect=[default_config, reels_only_config],
        ) as unified:
            result = client.clip_share_to_fb_unified_destination()

        self.assertEqual(
            result,
            {
                "destination_id": "reels-destination-id",
                "destination_type": "USER",
            },
        )
        self.assertEqual(unified.call_count, 2)
        self.assertEqual(unified.call_args_list[0].kwargs, {})
        self.assertEqual(
            unified.call_args_list[1].kwargs,
            {
                "crosspost_app_surface_list": [
                    {
                        "source_surface": "REELS",
                        "destination_app": "FB",
                        "destination_surface": "REELS",
                    }
                ]
            },
        )

    def test_clip_share_to_fb_destination_falls_back_to_connected_services_identity(self):
        client = self.build_client()
        unified_config = {
            "data": {"xcxp_unified_crossposting_configs_root": {"configs": []}},
            "status": "ok",
        }
        connected_services_config = {
            "data": {
                "1$fx_service_cache(caller_name:$caller_name)": {
                    "services": [
                        {
                            "custom_service_data": {
                                "fb_reels_privacy_setting_service_data": {
                                    "fb_reels_audience": "PUBLIC",
                                }
                            },
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "reels-service-destination",
                                            "identity_type": "FB_PAGE",
                                            "surface_to_xpost_eligibilities": [
                                                {"surface": "FEED", "is_eligible": False},
                                                {"surface": "REELS", "is_eligible": True},
                                            ],
                                        }
                                    ]
                                }
                            ],
                        }
                    ]
                }
            },
            "status": "ok",
        }

        with (
            mock.patch.object(
                client,
                "clip_share_to_fb_config",
                return_value={"share_to_fb_unavailable": True, "status": "ok"},
            ),
            mock.patch.object(
                client,
                "clip_share_to_fb_unified_config",
                return_value=unified_config,
            ) as unified,
            mock.patch.object(
                client,
                "media_share_to_fb_connected_services_config",
                return_value=connected_services_config,
            ) as connected_services,
        ):
            destination = client.clip_share_to_fb_destination()

        self.assertEqual(unified.call_count, 3)
        connected_services.assert_called_once_with()
        self.assertEqual(
            destination,
            {
                "destination_id": "reels-service-destination",
                "destination_type": "PAGE",
                "destination_audience_type": "PUBLIC",
                "validation_bypass": ["AUTO_CROSSPOST_SETTING"],
                "validation_check_bypass": True,
            },
        )

    def test_clip_share_to_fb_unified_destination_rejects_ineligible_connected_service_identity(self):
        client = self.build_client()
        connected_services_config = {
            "data": {
                "fx_service_cache": {
                    "services": [
                        {
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "ineligible-reels-destination",
                                            "identity_type": "FB_USER",
                                            "surface_to_xpost_eligibilities": [
                                                {"surface": "FEED", "is_eligible": True},
                                                {"surface": "REELS", "is_eligible": False},
                                            ],
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                }
            },
            "status": "ok",
        }

        with (
            mock.patch.object(
                client,
                "clip_share_to_fb_unified_config",
                return_value={
                    "data": {"xcxp_unified_crossposting_configs_root": {"configs": []}},
                    "status": "ok",
                },
            ),
            mock.patch.object(
                client,
                "media_share_to_fb_connected_services_config",
                return_value=connected_services_config,
            ),
            self.assertRaises(ClientError),
        ):
            client.clip_share_to_fb_unified_destination()

    def test_clip_share_to_fb_unified_destination_ignores_generic_account_center_ids(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.clip_share_to_fb_unified_destination(
                config={
                    "data": {
                        "xcxp_unified_crossposting_configs_root": {
                            "configs": [
                                {
                                    "source_surface": "REELS",
                                    "destination_app": "FB",
                                    "destination_surface": "REELS",
                                    "account_id": "account-center-id",
                                    "fbid": "facebook-linking-id",
                                    "posting_type": "USER",
                                }
                            ]
                        }
                    },
                    "status": "ok",
                }
            )

        self.assertIn("no confirmed Reel Facebook destination", str(ctx.exception))

    def test_clip_share_to_fb_extra_data_builds_current_reel_crosspost_payload(self):
        client = self.build_client()
        config = {
            "enabled": True,
            "is_account_linked": True,
            "reels_share_to_facebook": True,
            "reels_destination_id": "fb-destination-id",
            "posting_type": "USER",
            "reels_cross_app_share_type": "2",
            "reels_cross_app_share_fb_validation_check_bypass": True,
            "status": "ok",
        }

        result = client.clip_share_to_fb_extra_data(config=config, attempt_id="attempt-id")

        self.assertEqual(
            result,
            {
                "share_to_facebook": "1",
                "is_reel_shared_to_fb": True,
                "share_to_facebook_reels": True,
                "cross_app_share_type": "2",
                "share_to_fb_destination_id": "fb-destination-id",
                "share_to_fb_destination_type": "USER",
                "share_to_facebook_validation_bypass": '["AUTO_CROSSPOST_SETTING"]',
                "xpost_surface": "IG_REELS_COMPOSER",
                "no_token_crosspost": "1",
                "attempt_id": "attempt-id",
            },
        )

    def test_clip_share_to_fb_extra_data_allows_explicit_destination_when_preflight_is_unavailable(self):
        client = self.build_client()

        result = client.clip_share_to_fb_extra_data(
            config={
                "share_to_fb_unavailable": True,
                "status": "ok",
            },
            destination_id="fb-destination-id",
            destination_type="USER",
            attempt_id="attempt-id",
        )

        self.assertEqual(result["share_to_fb_destination_id"], "fb-destination-id")
        self.assertEqual(result["share_to_fb_destination_type"], "USER")
        self.assertEqual(result["cross_app_share_type"], "2")
        self.assertEqual(
            result["share_to_facebook_validation_bypass"],
            '["AUTO_CROSSPOST_SETTING"]',
        )
        self.assertNotIn("cross_app_share_fb_validation_check_bypass", result)
        self.assertEqual(result["attempt_id"], "attempt-id")

    def test_clip_share_to_fb_extra_data_allows_config_destination_when_preflight_is_unavailable(self):
        client = self.build_client()

        result = client.clip_share_to_fb_extra_data(
            config={
                "share_to_fb_unavailable": True,
                "reels_destination_id": "fb-destination-id",
                "posting_type": "PAGE",
                "status": "ok",
            },
            attempt_id="attempt-id",
        )

        self.assertEqual(result["share_to_fb_destination_id"], "fb-destination-id")
        self.assertEqual(result["share_to_fb_destination_type"], "PAGE")

    def test_clip_share_to_fb_extra_data_preserves_explicit_false_validation_bypass(self):
        client = self.build_client()

        result = client.clip_share_to_fb_extra_data(
            config={
                "share_to_fb_unavailable": True,
                "status": "ok",
            },
            destination_id="fb-destination-id",
            destination_type="USER",
            validation_check_bypass=False,
        )

        self.assertNotIn("share_to_facebook_validation_bypass", result)

    def test_clip_share_to_fb_extra_data_applies_bypass_to_automatically_discovered_destination(self):
        client = self.build_client()
        connected_services_config = {
            "data": {
                "1$fx_service_cache(caller_name:$caller_name)": {
                    "services": [
                        {
                            "identity_mapping": [
                                {
                                    "destination_identities": [
                                        {
                                            "obfuscated_identity_id": "reels-service-destination",
                                            "identity_type": "FB_USER",
                                            "surface_to_xpost_eligibilities": [
                                                {"surface": "REELS", "is_eligible": True},
                                            ],
                                        }
                                    ]
                                }
                            ]
                        }
                    ]
                }
            },
            "status": "ok",
        }

        with (
            mock.patch.object(
                client,
                "clip_share_to_fb_config",
                return_value={
                    "default_share_to_fb_enabled": False,
                    "share_to_fb_unavailable": True,
                    "status": "ok",
                },
            ),
            mock.patch.object(
                client,
                "clip_share_to_fb_unified_config",
                return_value={
                    "data": {"xcxp_unified_crossposting_configs_root": {"configs": []}},
                    "status": "ok",
                },
            ),
            mock.patch.object(
                client,
                "media_share_to_fb_connected_services_config",
                return_value=connected_services_config,
            ),
        ):
            result = client.clip_share_to_fb_extra_data()

        self.assertEqual(result["share_to_fb_destination_id"], "reels-service-destination")
        self.assertEqual(
            result["share_to_facebook_validation_bypass"],
            '["AUTO_CROSSPOST_SETTING"]',
        )

    def test_clip_share_to_fb_extra_data_does_not_use_cross_app_share_type_as_destination_type(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.clip_share_to_fb_extra_data(
                config={
                    "enabled": True,
                    "is_account_linked": True,
                    "reels_destination_id": "fb-destination-id",
                    "reels_cross_app_share_type": "CROSSPOST",
                    "status": "ok",
                }
            )

        self.assertIn("destination type", str(ctx.exception))

    def test_clip_share_to_fb_extra_data_raises_without_destination(self):
        client = self.build_client()

        with self.assertRaises(ClientError) as ctx:
            client.clip_share_to_fb_extra_data(
                config={
                    "enabled": True,
                    "default_share_to_fb_enabled": False,
                    "status": "ok",
                }
            )

        self.assertIn("Facebook Reel sharing configuration has no destination", str(ctx.exception))

    def test_clip_info_for_creation_requests_reel_creation_config(self):
        client = self.build_client()
        expected = {
            "trial_config": {"is_enabled": True},
            "auto_reshare_to_story_config": {
                "is_enabled_for_reels": False,
                "is_enabled_for_feed_posts": False,
            },
            "status": "ok",
        }

        with mock.patch.object(client, "private_request", return_value=expected) as private_request:
            result = client.clip_info_for_creation()

        private_request.assert_called_once()
        self.assertEqual(private_request.call_args.args[0], "clips/clips_info_for_creation/")
        device_status = json.loads(private_request.call_args.kwargs["params"]["device_status"])
        self.assertEqual(device_status["chip_vendor"], "others")
        self.assertFalse(device_status["hw_av1_dec"])
        self.assertEqual(result, expected)

    def test_clip_trial_eligible_reads_creation_trial_config(self):
        client = self.build_client()

        with mock.patch.object(
            client,
            "clip_info_for_creation",
            return_value={"trial_config": {"is_enabled": True}, "status": "ok"},
        ):
            self.assertTrue(client.clip_trial_eligible())

    def test_clip_trial_eligible_returns_false_when_creation_trial_config_is_missing(self):
        client = self.build_client()

        with mock.patch.object(client, "clip_info_for_creation", return_value={"status": "ok"}):
            self.assertFalse(client.clip_trial_eligible())

    def test_photo_upload_falls_back_to_recent_media_when_configure_has_no_media(self):
        client = self.build_client()
        existing_media = extract_media_v1(self.build_media_payload(media_type=1))
        uploaded_media = extract_media_v1(dict(self.build_media_payload(media_type=1), pk="2", id="2_1", code="def"))

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(client, "photo_configure", return_value={"status": "ok"}):
                with mock.patch.object(
                    client, "user_medias_v1", side_effect=[[existing_media], [uploaded_media, existing_media]]
                ):
                    with mock.patch("time.sleep"):
                        media = client.photo_upload(Path("example.jpg"), "caption")

        self.assertEqual(media.id, uploaded_media.id)

    def test_photo_upload_raises_clear_error_when_configure_has_no_media_and_recent_media_missing(self):
        client = self.build_client()

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(client, "photo_configure", return_value={"status": "ok"}):
                with mock.patch.object(client, "user_medias_v1", return_value=[]):
                    with mock.patch("time.sleep"):
                        with self.assertRaises(PhotoConfigureError) as ctx:
                            client.photo_upload(Path("example.jpg"), "caption")

        self.assertIn("without media payload and uploaded media was not visible", str(ctx.exception))

    def test_photo_upload_prefers_configure_media_over_stale_last_json(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        client.last_json = {"status": "ok"}
        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(client, "photo_configure", return_value={"status": "ok", "media": media_payload}):
                with mock.patch("time.sleep"):
                    media = client.photo_upload(Path("example.jpg"), "caption")

        self.assertIsInstance(media, Media)
        self.assertEqual(media.pk, "1")

    def test_photo_upload_applies_usertags_with_media_edit_when_configure_ignores_them(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        tagged_payload = self.build_media_payload(media_type=1)
        tagged_payload["usertags"] = {
            "in": [
                {
                    "user": {
                        "pk": "25025320",
                        "username": "instagram",
                        "profile_pic_url": "https://example.com/instagram.jpg",
                    },
                    "position": [0.5, 0.5],
                }
            ]
        }
        usertag = Usertag(
            user=UserShort(
                pk="25025320",
                username="instagram",
                profile_pic_url="https://example.com/instagram.jpg",
            ),
            x=0.5,
            y=0.5,
        )

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(client, "photo_configure", return_value={"status": "ok", "media": media_payload}):
                with mock.patch.object(
                    client,
                    "media_edit",
                    return_value={"status": "ok", "media": tagged_payload},
                ) as media_edit:
                    with mock.patch("time.sleep"):
                        media = client.photo_upload(Path("example.jpg"), "caption", usertags=[usertag])

        media_edit.assert_called_once_with(media_payload["id"], "caption", usertags=[usertag], location=None)
        self.assertEqual(len(media.usertags), 1)
        self.assertEqual(media.usertags[0].user.pk, "25025320")
        self.assertEqual(media.usertags[0].x, 0.5)
        self.assertEqual(media.usertags[0].y, 0.5)

    def test_photo_upload_sends_scheduled_publish_metadata(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        schedule_at = 1779808917

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(
                client, "photo_configure", return_value={"status": "ok", "media": media_payload}
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.photo_upload(Path("example.jpg"), "caption", schedule_at=schedule_at)

        self.assertIsInstance(media, Media)
        extra_data = configure.call_args.kwargs["extra_data"]
        self.assertEqual(extra_data["publish_mode"], "scheduled")
        self.assertEqual(json.loads(extra_data["content_scheduling_metadata"]), {"scheduled_publish_time": schedule_at})

    def test_photo_upload_accepts_datetime_schedule_at(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        schedule_at = datetime.fromtimestamp(1779808917, tz=timezone.utc)

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(
                client, "photo_configure", return_value={"status": "ok", "media": media_payload}
            ) as configure:
                with mock.patch("time.sleep"):
                    client.photo_upload(Path("example.jpg"), "caption", schedule_at=schedule_at)

        extra_data = configure.call_args.kwargs["extra_data"]
        self.assertEqual(json.loads(extra_data["content_scheduling_metadata"]), {"scheduled_publish_time": 1779808917})

    def test_video_upload_sends_scheduled_publish_metadata(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=2)
        schedule_at = 1779808917

        with mock.patch.object(
            client,
            "video_rupload",
            return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
        ):
            with mock.patch.object(
                client, "video_configure", return_value={"status": "ok", "media": media_payload}
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.video_upload(Path("example.mp4"), "caption", schedule_at=schedule_at)

        self.assertIsInstance(media, Media)
        extra_data = configure.call_args.kwargs["extra_data"]
        self.assertEqual(extra_data["publish_mode"], "scheduled")
        self.assertEqual(json.loads(extra_data["content_scheduling_metadata"]), {"scheduled_publish_time": schedule_at})

    def test_album_upload_sends_scheduled_publish_metadata(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=8)
        media_payload["carousel_media"] = [self.build_media_payload(media_type=1)]
        schedule_at = 1779808917

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(
                client,
                "album_configure",
                return_value={"status": "ok", "media": media_payload},
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.album_upload([Path("one.jpg")], "caption", schedule_at=schedule_at)

        self.assertIsInstance(media, Media)
        extra_data = configure.call_args.kwargs["extra_data"]
        self.assertEqual(extra_data["publish_mode"], "scheduled")
        self.assertEqual(json.loads(extra_data["content_scheduling_metadata"]), {"scheduled_publish_time": schedule_at})

    def test_photo_upload_adds_feed_crossposting_params_before_upload(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        original = {"disable_comments": 1}
        crosspost_data = {
            "disable_comments": 1,
            "share_to_facebook": "1",
            "share_to_threads": "1",
        }

        with mock.patch.object(
            client,
            "_media_crossposting_extra_data",
            return_value=crosspost_data,
        ) as crossposting:
            with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)) as photo_rupload:
                with mock.patch.object(
                    client,
                    "photo_configure",
                    return_value={"status": "ok", "media": media_payload},
                ) as configure:
                    with mock.patch("time.sleep"):
                        media = client.photo_upload(
                            Path("example.jpg"),
                            "caption",
                            extra_data=original,
                            share_to_facebook=True,
                            share_to_threads=True,
                            fb_destination_id="fb-destination",
                            fb_destination_type="PAGE",
                            threads_destination_id="threads-destination",
                        )

        self.assertIsInstance(media, Media)
        self.assertEqual(original, {"disable_comments": 1})
        crossposting.assert_called_once_with(
            {"disable_comments": 1},
            share_to_facebook=True,
            share_to_threads=True,
            fb_destination_id="fb-destination",
            fb_destination_type="PAGE",
            fb_validation_bypass=None,
            threads_destination_id="threads-destination",
            threads_validation_bypass=None,
        )
        photo_rupload.assert_called_once()
        self.assertEqual(configure.call_args.kwargs["extra_data"], crosspost_data)

    def test_video_upload_adds_feed_crossposting_params_before_upload(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=2)
        crosspost_data = {
            "share_to_facebook": "1",
            "share_to_threads": "1",
        }

        with mock.patch.object(
            client,
            "_media_crossposting_extra_data",
            return_value=crosspost_data,
        ) as crossposting:
            with mock.patch.object(
                client,
                "video_rupload",
                return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
            ) as video_rupload:
                with mock.patch.object(
                    client,
                    "video_configure",
                    return_value={"status": "ok", "media": media_payload},
                ) as configure:
                    with mock.patch("time.sleep"):
                        media = client.video_upload(
                            Path("example.mp4"),
                            "caption",
                            share_to_facebook=True,
                            share_to_threads=True,
                            fb_destination_id="fb-destination",
                            fb_destination_type="USER",
                            threads_destination_id="threads-destination",
                        )

        self.assertIsInstance(media, Media)
        crossposting.assert_called_once_with(
            {},
            share_to_facebook=True,
            share_to_threads=True,
            fb_destination_id="fb-destination",
            fb_destination_type="USER",
            fb_validation_bypass=None,
            threads_destination_id="threads-destination",
            threads_validation_bypass=None,
        )
        video_rupload.assert_called_once()
        self.assertEqual(configure.call_args.kwargs["extra_data"], crosspost_data)

    def test_album_upload_adds_feed_crossposting_params_before_upload(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=8)
        media_payload["carousel_media"] = [self.build_media_payload(media_type=1)]
        crosspost_data = {
            "share_to_facebook": "1",
            "share_to_threads": "1",
        }

        with mock.patch.object(
            client,
            "_media_crossposting_extra_data",
            return_value=crosspost_data,
        ) as crossposting:
            with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)) as photo_rupload:
                with mock.patch.object(
                    client,
                    "album_configure",
                    return_value={"status": "ok", "media": media_payload},
                ) as configure:
                    with mock.patch("time.sleep"):
                        media = client.album_upload(
                            [Path("one.jpg")],
                            "caption",
                            share_to_facebook=True,
                            share_to_threads=True,
                            fb_destination_id="fb-destination",
                            fb_destination_type="PAGE",
                            threads_destination_id="threads-destination",
                        )

        self.assertIsInstance(media, Media)
        crossposting.assert_called_once_with(
            {},
            share_to_facebook=True,
            share_to_threads=True,
            fb_destination_id="fb-destination",
            fb_destination_type="PAGE",
            fb_validation_bypass=None,
            threads_destination_id="threads-destination",
            threads_validation_bypass=None,
        )
        photo_rupload.assert_called_once()
        self.assertEqual(configure.call_args.kwargs["extra_data"], crosspost_data)

    def test_feed_crossposting_preflight_fails_before_uploading_bytes(self):
        cases = (
            (
                "photo",
                "photo_rupload",
                lambda client: client.photo_upload(
                    Path("example.jpg"),
                    "caption",
                    share_to_threads=True,
                ),
            ),
            (
                "video",
                "video_rupload",
                lambda client: client.video_upload(
                    Path("example.mp4"),
                    "caption",
                    share_to_threads=True,
                ),
            ),
            (
                "album",
                "photo_rupload",
                lambda client: client.album_upload(
                    [Path("one.jpg")],
                    "caption",
                    share_to_threads=True,
                ),
            ),
        )

        for label, upload_method, invoke in cases:
            with self.subTest(label=label):
                client = self.build_client()
                with mock.patch.object(
                    client,
                    "_media_crossposting_extra_data",
                    side_effect=ClientError("no linked Threads profile"),
                ):
                    with mock.patch.object(client, upload_method) as upload:
                        with self.assertRaises(ClientError):
                            invoke(client)
                upload.assert_not_called()

    def test_album_upload_with_music_forwards_schedule_at_without_mutating_extra_data(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [12000],
            "title": "Album song",
            "display_artist": "Album artist",
        }
        extra_data = {"disable_comments": 1}
        schedule_at = datetime.fromtimestamp(1779808917, tz=timezone.utc)

        with mock.patch.object(client, "album_upload", return_value="uploaded") as album_upload:
            result = client.album_upload_with_music(
                [Path("one.jpg"), Path("two.jpg")],
                "caption",
                track,
                extra_data=extra_data,
                alacorn_session_id="alacorn-1",
                schedule_at=schedule_at,
            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"disable_comments": 1})
        self.assertEqual(album_upload.call_args.kwargs["schedule_at"], schedule_at)

    def test_feed_music_uploads_forward_crossposting_options(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [12000],
            "title": "Crosspost song",
            "display_artist": "Crosspost artist",
        }
        options = {
            "share_to_facebook": True,
            "share_to_threads": True,
            "fb_destination_id": "fb-destination",
            "fb_destination_type": "USER",
            "threads_destination_id": "threads-destination",
        }

        with mock.patch.object(client, "photo_upload", return_value="photo") as photo_upload:
            result = client.photo_upload_with_music(
                Path("one.jpg"),
                "caption",
                track,
                alacorn_session_id="alacorn-1",
                **options,
            )
        self.assertEqual(result, "photo")
        for key, value in options.items():
            self.assertEqual(photo_upload.call_args.kwargs[key], value)

        with mock.patch.object(client, "album_upload", return_value="album") as album_upload:
            result = client.album_upload_with_music(
                [Path("one.jpg"), Path("two.jpg")],
                "caption",
                track,
                alacorn_session_id="alacorn-1",
                **options,
            )
        self.assertEqual(result, "album")
        for key, value in options.items():
            self.assertEqual(album_upload.call_args.kwargs[key], value)

    def test_photo_upload_adds_coauthor_user_ids_without_mutating_extra_data(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)
        extra_data = {"disable_comments": 1}

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(
                client,
                "photo_configure",
                return_value={"status": "ok", "media": media_payload},
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.photo_upload(
                        Path("example.jpg"),
                        "caption",
                        extra_data=extra_data,
                        coauthor_user_ids=[123, "456"],
                    )

        self.assertIsInstance(media, Media)
        self.assertEqual(extra_data, {"disable_comments": 1})
        configure_extra = configure.call_args.kwargs["extra_data"]
        self.assertEqual(configure_extra["disable_comments"], 1)
        self.assertEqual(configure_extra["invite_coauthor_user_ids"], ["123", "456"])

    def test_video_upload_adds_coauthor_user_ids(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=2)

        with mock.patch.object(
            client,
            "video_rupload",
            return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
        ):
            with mock.patch.object(
                client,
                "video_configure",
                return_value={"status": "ok", "media": media_payload},
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.video_upload(
                        Path("example.mp4"),
                        "caption",
                        coauthor_user_ids=["123", "456"],
                    )

        self.assertIsInstance(media, Media)
        self.assertEqual(configure.call_args.kwargs["extra_data"]["invite_coauthor_user_ids"], ["123", "456"])

    def test_album_upload_adds_coauthor_user_ids(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=8)
        media_payload["carousel_media"] = [self.build_media_payload(media_type=1)]

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(
                client,
                "album_configure",
                return_value={"status": "ok", "media": media_payload},
            ) as configure:
                with mock.patch("time.sleep"):
                    media = client.album_upload(
                        [Path("one.jpg")],
                        "caption",
                        coauthor_user_ids=["123", "456"],
                    )

        self.assertIsInstance(media, Media)
        self.assertEqual(configure.call_args.kwargs["extra_data"]["invite_coauthor_user_ids"], ["123", "456"])

    def test_coauthor_user_ids_rejects_conflicting_extra_data_key(self):
        client = self.build_client()

        with self.assertRaises(ValueError) as ctx:
            client.photo_upload(
                Path("example.jpg"),
                "caption",
                extra_data={"invite_coauthor_user_ids": ["789"]},
                coauthor_user_ids=["123"],
            )

        self.assertIn("coauthor_user_ids", str(ctx.exception))
        self.assertIn("invite_coauthor_user_ids", str(ctx.exception))

    def test_video_upload_raises_clear_error_when_configure_has_no_media(self):
        client = self.build_client()

        with mock.patch.object(
            client,
            "video_rupload",
            return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
        ):
            with mock.patch.object(client, "video_configure", return_value={"status": "ok"}):
                with mock.patch("time.sleep"):
                    with self.assertRaises(VideoConfigureError) as ctx:
                        client.video_upload(Path("example.mp4"), "caption")

        self.assertIn("without media payload", str(ctx.exception))

    def test_album_upload_raises_clear_error_when_configure_has_no_media(self):
        client = self.build_client()

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 720)):
            with mock.patch.object(client, "album_configure", return_value={"status": "ok"}):
                with mock.patch("time.sleep"):
                    with self.assertRaises(AlbumConfigureError) as ctx:
                        client.album_upload([Path("one.jpg")], "caption")

        self.assertIn("without media payload", str(ctx.exception))

    def test_album_upload_rejects_empty_paths_with_clear_error(self):
        client = self.build_client()

        with self.assertRaises(PrivateError) as ctx:
            client.album_upload([], "caption")

        self.assertIn("requires at least one media path", str(ctx.exception))

    def test_album_upload_rejects_unknown_format_with_filename_in_error(self):
        client = self.build_client()

        with self.assertRaises(PrivateError) as ctx:
            client.album_upload([Path("clip.mov")], "caption")

        self.assertIn('Unsupported album media format ".mov"', str(ctx.exception))
        self.assertIn("clip.mov", str(ctx.exception))

    def test_album_upload_accepts_png_via_photo_rupload(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=8)
        media_payload["carousel_media"] = [self.build_media_payload(media_type=1)]

        with mock.patch.object(
            client,
            "photo_rupload",
            return_value=("1", 720, 720),
        ) as photo_rupload:
            with mock.patch.object(
                client,
                "album_configure",
                return_value={"status": "ok", "media": media_payload},
            ):
                with mock.patch("time.sleep"):
                    media = client.album_upload([Path("slide.png")], "caption")

        self.assertIsInstance(media, Media)
        photo_rupload.assert_called_once_with(Path("slide.png"), to_album=True)

    def test_album_configure_assigns_nested_usertags_by_carousel_index(self):
        client = self.build_client()
        first_user = UserShort(pk="10", username="first")
        second_user = UserShort(pk="20", username="second")
        children = [{"upload_id": "1"}, {"upload_id": "2"}]

        with mock.patch.object(client, "private_request", return_value={"status": "ok"}) as private_request:
            client.album_configure(
                children,
                "caption",
                usertags=[
                    [Usertag(user=first_user, x=0.25, y=0.75)],
                    [Usertag(user=second_user, x=0.5, y=0.5)],
                ],
            )

        metadata = private_request.call_args.args[1]["children_metadata"]
        first_tags = json.loads(metadata[0]["usertags"])
        second_tags = json.loads(metadata[1]["usertags"])
        self.assertEqual(first_tags, {"in": [{"user_id": "10", "position": [0.25, 0.75]}]})
        self.assertEqual(second_tags, {"in": [{"user_id": "20", "position": [0.5, 0.5]}]})

    def test_album_configure_keeps_flat_usertags_on_first_carousel_item(self):
        client = self.build_client()
        user = UserShort(pk="10", username="first")
        children = [{"upload_id": "1"}, {"upload_id": "2"}]

        with mock.patch.object(client, "private_request", return_value={"status": "ok"}) as private_request:
            client.album_configure(children, "caption", usertags=[Usertag(user=user, x=0.25, y=0.75)])

        metadata = private_request.call_args.args[1]["children_metadata"]
        first_tags = json.loads(metadata[0]["usertags"])
        self.assertEqual(first_tags, {"in": [{"user_id": "10", "position": [0.25, 0.75]}]})
        self.assertNotIn("usertags", metadata[1])

    def test_music_in_feed_audio_browser_requests_feed_music_product(self):
        client = self.build_client()
        expected = {"status": "ok", "alacorn_session_id": "alacorn-1"}

        with mock.patch.object(client, "private_request", return_value=expected) as private_request:
            result = client.music_in_feed_audio_browser(browse_session_id="browse-1")

        self.assertEqual(result, expected)
        private_request.assert_called_once_with(
            "music/music_in_feed_audio_browser/",
            data={
                "product": "music_in_feed",
                "_uuid": "uuid",
                "browse_session_id": "browse-1",
            },
            with_signature=False,
        )

    def test_photo_upload_with_music_adds_music_params_without_mutating_extra_data(self):
        client = self.build_client()
        track = types.SimpleNamespace(
            id="track-id",
            audio_asset_id="asset-id",
            audio_cluster_id="cluster-id",
            highlight_start_times_in_ms=[58000],
            title="Memories",
            display_artist="Justin Lee",
        )
        extra_data = {"share_to_facebook": 1}

        with mock.patch.object(client, "photo_upload", return_value="uploaded") as photo_upload:
            result = client.photo_upload_with_music(
                Path("photo.jpg"),
                "caption",
                track,
                extra_data=extra_data,
                alacorn_session_id="alacorn-1",
            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"share_to_facebook": 1})
        upload_extra = photo_upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["share_to_facebook"], 1)
        self.assertEqual(
            upload_extra["music_params"],
            {
                "audio_asset_id": "asset-id",
                "audio_cluster_id": "cluster-id",
                "audio_asset_start_time_in_ms": 58000,
                "derived_content_start_time_in_ms": 0,
                "overlap_duration_in_ms": 30000,
                "browse_session_id": None,
                "product": "music_in_feed",
                "song_name": "Memories",
                "artist_name": "Justin Lee",
                "alacorn_session_id": "alacorn-1",
                "audio_apply_source": 0,
            },
        )

    def test_album_upload_with_music_adds_music_params_without_mutating_extra_data(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [12000],
            "title": "Album song",
            "display_artist": "Album artist",
        }
        extra_data = {"disable_comments": 1}

        with mock.patch.object(client, "album_upload", return_value="uploaded") as album_upload:
            result = client.album_upload_with_music(
                [Path("one.jpg"), Path("two.jpg")],
                "caption",
                track,
                extra_data=extra_data,
                alacorn_session_id="alacorn-1",
                browse_session_id="browse-1",
                overlap_duration=15000,
            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"disable_comments": 1})
        upload_extra = album_upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["disable_comments"], 1)
        self.assertEqual(upload_extra["music_params"]["audio_asset_id"], "track-id")
        self.assertEqual(upload_extra["music_params"]["audio_cluster_id"], "cluster-id")
        self.assertEqual(upload_extra["music_params"]["audio_asset_start_time_in_ms"], 12000)
        self.assertEqual(upload_extra["music_params"]["overlap_duration_in_ms"], 15000)
        self.assertEqual(upload_extra["music_params"]["browse_session_id"], "browse-1")
        self.assertEqual(upload_extra["music_params"]["product"], "music_in_feed")
        self.assertEqual(upload_extra["music_params"]["song_name"], "Album song")
        self.assertEqual(upload_extra["music_params"]["artist_name"], "Album artist")
        self.assertEqual(upload_extra["music_params"]["alacorn_session_id"], "alacorn-1")

    def test_clip_music_extra_data_builds_reels_music_payload_from_dict(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [40500],
            "title": "Runaway",
            "display_artist": "AURORA",
            "music_canonical_id": "canonical-id",
        }

        result = client.clip_music_extra_data(track, overlap_duration=34000)

        self.assertEqual(
            result["clips_audio_metadata"],
            {
                "original": {"volume_level": 1.0},
                "song": {
                    "volume_level": 1.0,
                    "is_saved": "0",
                    "artist_name": "AURORA",
                    "audio_asset_id": "track-id",
                    "audio_cluster_id": "cluster-id",
                    "track_name": "Runaway",
                    "is_picked_precapture": "1",
                    "music_canonical_id": "canonical-id",
                },
            },
        )
        self.assertEqual(
            result["music_params"],
            {
                "audio_asset_id": "track-id",
                "audio_cluster_id": "cluster-id",
                "audio_asset_start_time_in_ms": 40500,
                "derived_content_start_time_in_ms": 0,
                "overlap_duration_in_ms": 34000,
                "product": "story_camera_clips_v2",
                "song_name": "Runaway",
                "artist_name": "AURORA",
                "alacorn_session_id": "null",
                "music_canonical_id": "canonical-id",
            },
        )

    def test_clip_upload_with_music_adds_reels_music_metadata_without_mutating_extra_data(self):
        client = self.build_client()
        extra_data = {"disable_comments": 1}
        track = types.SimpleNamespace(
            id="track-id",
            audio_cluster_id="cluster-id",
            highlight_start_times_in_ms=[1500],
            title="Track title",
            display_artist="Artist",
        )

        with mock.patch.object(client, "clip_upload", return_value="uploaded") as clip_upload:
            result = client.clip_upload_with_music(
                Path("clip.mp4"),
                "caption",
                track,
                extra_data=extra_data,
                overlap_duration=2500,
            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"disable_comments": 1})
        clip_upload.assert_called_once()
        self.assertEqual(clip_upload.call_args.args[:2], (Path("clip.mp4"), "caption"))
        upload_extra = clip_upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["disable_comments"], 1)
        self.assertEqual(upload_extra["music_params"]["audio_asset_id"], "track-id")
        self.assertEqual(upload_extra["music_params"]["audio_cluster_id"], "cluster-id")
        self.assertEqual(upload_extra["music_params"]["audio_asset_start_time_in_ms"], 1500)
        self.assertEqual(upload_extra["music_params"]["overlap_duration_in_ms"], 2500)
        self.assertIn("clips_audio_metadata", upload_extra)

    def test_story_music_extra_data_builds_story_music_payload_from_dict(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_asset_id": "asset-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [40500],
            "title": "Runaway",
            "display_artist": "AURORA",
            "music_canonical_id": "canonical-id",
        }
        extra_data = {
            "share_to_facebook": "1",
            "edits": {"crop_zoom": 1.0},
        }

        result = client.story_music_extra_data(
            track,
            extra_data=extra_data,
            overlap_duration=34000,
            audio_overlay_uuid="overlay-id",
        )

        self.assertEqual(extra_data, {"share_to_facebook": "1", "edits": {"crop_zoom": 1.0}})
        self.assertEqual(result["share_to_facebook"], "1")
        self.assertEqual(result["edits"]["crop_zoom"], 1.0)
        self.assertEqual(
            json.loads(result["music_burnin_params"]),
            {"asset_fbid": "asset-id", "offset_ms": 40500},
        )
        self.assertEqual(
            result["music_params"],
            {
                "audio_asset_id": "asset-id",
                "audio_cluster_id": "cluster-id",
                "audio_asset_start_time_in_ms": 40500,
                "overlap_duration_in_ms": 34000,
                "product": "story_camera_music_overlay_post_capture",
                "song_name": "Runaway",
                "artist_name": "AURORA",
                "alacorn_session_id": "null",
                "music_canonical_id": "canonical-id",
            },
        )
        self.assertEqual(
            result["edits"]["audio_state_edits"],
            {
                "has_music_sticker": True,
                "is_music_burned_into_video": True,
                "is_video_muted": False,
                "did_user_mute_audio": False,
                "force_play_video_audio": True,
            },
        )
        self.assertEqual(
            result["edits"]["media_audio_overlay_info"],
            {
                "audio_mix_burned_in": True,
                "video_volume": 0.0,
                "media_audio_overlays": [
                    {
                        "audio_asset_id": "asset-id",
                        "audio_overlay_uuid": "overlay-id",
                        "audio_volume": 1.0,
                        "seek_time_ms": 40500,
                        "start_at_time_ms": 0,
                        "audio_duration_ms": 34000,
                        "media_audio_overlay_type": "audio_track",
                    }
                ],
            },
        )

    def test_video_upload_to_story_with_music_muxes_track_and_uploads_story(self):
        client = self.build_client()
        extra_data = {"share_to_facebook": "1"}
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [1500],
            "title": "Story song",
            "display_artist": "Story artist",
            "uri": "https://example.com/track.m4a",
        }
        audio_segments = []
        video_paths_seen = []

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path

            def subclipped(self, start, end):
                audio_segments.append((start, end))
                return self

            def close(self):
                return None

        class FakeVideoClip:
            def __init__(self, path):
                self.path = path
                self.duration = 2.5

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip
        fake_mp.AudioFileClip = FakeAudioClip

        def upload_side_effect(path, caption="", **kwargs):
            video_paths_seen.append(Path(path))
            self.assertTrue(Path(path).exists())
            return "uploaded"

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            with mock.patch.dict("sys.modules", {"moviepy": fake_mp}):
                with mock.patch.object(client, "track_download_by_url", return_value=audio_path) as download:
                    with mock.patch.object(
                        client,
                        "video_upload_to_story",
                        side_effect=upload_side_effect,
                    ) as upload:
                        result = client.video_upload_to_story_with_music(
                            Path("input.mp4"),
                            "caption",
                            track,
                            extra_data=extra_data,
                        )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"share_to_facebook": "1"})
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0], "https://example.com/track.m4a")
        self.assertEqual(audio_segments, [(1.5, 4.0)])
        self.assertEqual(len(video_paths_seen), 1)
        upload.assert_called_once()
        self.assertEqual(upload.call_args.args[:2], (video_paths_seen[0], "caption"))
        upload_extra = upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["share_to_facebook"], "1")
        self.assertEqual(upload_extra["music_params"]["audio_asset_start_time_in_ms"], 1500)
        self.assertEqual(upload_extra["music_params"]["overlap_duration_in_ms"], 2500)
        self.assertEqual(upload_extra["edits"]["media_audio_overlay_info"]["video_volume"], 0.0)

    def test_photo_upload_to_story_with_music_renders_photo_story_video(self):
        client = self.build_client()
        track = {
            "id": "track-id",
            "audio_cluster_id": "cluster-id",
            "highlight_start_times_in_ms": [0],
            "title": "Photo song",
            "display_artist": "Photo artist",
            "progressive_download_url": "https://example.com/track.m4a",
        }
        audio_segments = []
        image_durations = []
        image_clips = []

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path

            def subclipped(self, start, end):
                audio_segments.append((start, end))
                return self

            def close(self):
                return None

        class FakeImageClip:
            def __init__(self, path):
                self.path = path
                self.duration = None
                self.fps = None
                image_clips.append(self)

            def with_duration(self, duration):
                self.duration = duration
                image_durations.append(duration)
                return self

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.ImageClip = FakeImageClip
        fake_mp.AudioFileClip = FakeAudioClip

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            with mock.patch.dict("sys.modules", {"moviepy": fake_mp}):
                with mock.patch.object(client, "track_download_by_url", return_value=audio_path):
                    with mock.patch.object(client, "video_upload_to_story", return_value="uploaded") as upload:
                        result = client.photo_upload_to_story_with_music(
                            Path("story.jpg"),
                            "caption",
                            track,
                            duration=7,
                        )

        self.assertEqual(result, "uploaded")
        self.assertEqual(image_durations, [7])
        self.assertEqual(audio_segments, [(0.0, 7.0)])
        self.assertEqual(image_clips[0].fps, 30)
        self.assertEqual(upload.call_args.kwargs["extra_data"]["music_params"]["overlap_duration_in_ms"], 7000)
        upload.assert_called_once()
        self.assertEqual(upload.call_args.args[1], "caption")

    def test_photo_story_upload_falls_back_to_recent_story_when_configure_has_no_media(self):
        client = self.build_client()
        existing = self.build_story("10")
        uploaded = self.build_story("11")

        with mock.patch.object(client, "photo_rupload", return_value=("1", 720, 1280)):
            with mock.patch.object(client, "photo_configure_to_story", return_value={"status": "ok"}):
                with mock.patch.object(client, "user_stories", side_effect=[[existing], [uploaded, existing]]):
                    with mock.patch("time.sleep"):
                        result = client.photo_upload_to_story(Path("story.jpg"))

        self.assertEqual(result.id, uploaded.id)

    def test_clip_upload_falls_back_to_last_json_media_payload(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 5),
        ):
            with mock.patch.object(client.private, "get", return_value=ok_response):
                with mock.patch.object(client.private, "post", return_value=ok_response):
                    with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}):
                        with mock.patch("builtins.open", mock.mock_open(read_data=b"video-bytes")):
                            with mock.patch("time.sleep"):
                                media = client.clip_upload(Path("example.mp4"), "caption")

        self.assertIsInstance(media, Media)
        self.assertEqual(str(media.video_url), "https://example.com/video.mp4")

    def test_clip_upload_uses_current_reels_rupload_shape(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        client.authorization_data = {
            "ds_user_id": "1",
            "sessionid": "1:session",
            "should_use_header_over_cookies": True,
        }
        ok_response = Mock(status_code=200)

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch("time.time", return_value=1778346423.0):
                with mock.patch.object(client.private, "get", return_value=ok_response) as private_get:
                    with mock.patch.object(
                        client.private,
                        "post",
                        side_effect=[ok_response, ok_response],
                    ) as private_post:
                        with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}):
                            with mock.patch(
                                "builtins.open",
                                mock.mock_open(read_data=b"video-bytes"),
                            ):
                                with mock.patch("time.sleep"):
                                    client.clip_upload(Path("example.mp4"), "caption")

        post_calls = private_post.call_args_list
        self.assertEqual(len(post_calls), 2)
        upload_settings_call, video_upload_call = post_calls
        self.assertRegex(
            upload_settings_call.args[0],
            r"https://i\.instagram\.com/upload_settings/[0-9a-f-]{36}$",
        )
        settings_headers = upload_settings_call.kwargs["headers"]
        self.assertEqual(settings_headers["Authorization"], client.authorization)
        self.assertEqual(settings_headers["IG-U-DS-USER-ID"], "1")
        self.assertEqual(settings_headers["Content-Type"], "application/json")
        self.assertEqual(settings_headers["X-Entity-Name"], "upload_settings")
        self.assertEqual(settings_headers["X-Entity-Type"], "application/json")
        self.assertEqual(settings_headers["Offset"], "0")
        self.assertEqual(
            settings_headers["Content-Length"],
            settings_headers["X-Entity-Length"],
        )
        settings_payload = json.loads(upload_settings_call.kwargs["data"])
        self.assertEqual(
            settings_payload["composer_session_id"],
            upload_settings_call.args[0].rsplit("/", 1)[-1],
        )
        settings_properties = settings_payload["upload_setting_properties"]
        self.assertEqual(settings_properties["context"]["source_type"], "clips")
        self.assertEqual(settings_properties["context"]["target_id"], 1)
        self.assertEqual(settings_properties["video"]["video_width"], 720)
        self.assertEqual(settings_properties["video"]["video_height"], 1280)
        self.assertEqual(settings_properties["video"]["video_original_file_size"], 11)
        self.assertEqual(settings_payload["preview_spec"]["video_dur_ms"], 6023)

        upload_url = video_upload_call.args[0]
        upload_name = upload_url.rsplit("/", 1)[-1]
        self.assertRegex(
            upload_name,
            r"^[0-9a-f]{32}-0-11-1778346423000-1778346423000$",
        )
        self.assertTrue(private_get.call_args.args[0].endswith(upload_name))

        headers = video_upload_call.kwargs["headers"]
        self.assertEqual(headers["Authorization"], client.authorization)
        self.assertEqual(headers["IG-U-DS-USER-ID"], "1")
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["X-Entity-Type"], "video/mp4")
        self.assertEqual(headers["X-Entity-Length"], "11")
        self.assertEqual(headers["X-Entity-Name"], upload_name)
        self.assertEqual(headers["Offset"], "0")
        self.assertEqual(headers["Segment-Start-Offset"], "0")
        self.assertEqual(headers["Segment-Type"], "3")

        rupload_params = json.loads(headers["X-Instagram-Rupload-Params"])
        self.assertEqual(rupload_params["share_type"], "reels")
        self.assertEqual(rupload_params["is_optimistic_upload"], "true")
        self.assertEqual(rupload_params["content_tags"], "use_default_cover")
        self.assertEqual(rupload_params["xsharing_user_ids"], "[]")
        self.assertEqual(rupload_params["upload_media_duration_ms"], "6023")
        self.assertEqual(rupload_params["session_id"], rupload_params["upload_id"])

    def test_clip_upload_preserves_direct_upload_failure_response(self):
        client = self.build_client()
        failure = Mock(status_code=400, text='{"message":"media_needs_reupload","status":"fail"}')
        failure.json.return_value = {"message": "media_needs_reupload", "status": "fail"}

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch.object(client.private, "post", return_value=failure):
                with mock.patch("builtins.open", mock.mock_open(read_data=b"video-bytes")):
                    with self.assertRaises(ClipNotUpload) as ctx:
                        client.clip_upload(Path("example.mp4"), "caption")

        exc = ctx.exception
        self.assertIs(exc.response, failure)
        self.assertEqual(exc.stage, "upload_settings")
        self.assertEqual(exc.status_code, 400)
        self.assertEqual(exc.error_response["message"], "media_needs_reupload")
        self.assertIn("upload_settings", str(exc))
        self.assertNotIn("response': None", str(exc))

    def test_clip_upload_trial_adds_trial_params_without_mutating_extra_data(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)
        extra_data = {"share_to_facebook": 1}

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch.object(client.private, "get", return_value=ok_response):
                with mock.patch.object(
                    client.private,
                    "post",
                    side_effect=[ok_response, ok_response],
                ):
                    with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}) as clip_configure:
                        with mock.patch(
                            "builtins.open",
                            mock.mock_open(read_data=b"video-bytes"),
                        ):
                            with mock.patch("time.sleep"):
                                client.clip_upload(
                                    Path("example.mp4"),
                                    "caption",
                                    trial=True,
                                    trial_graduation_strategy="manual",
                                    extra_data=extra_data,
                                )

        self.assertEqual(extra_data, {"share_to_facebook": 1})
        self.assertEqual(clip_configure.call_args.args[8], "0")
        configure_extra = clip_configure.call_args.kwargs["extra_data"]
        self.assertEqual(configure_extra["share_to_facebook"], 1)
        self.assertEqual(
            configure_extra["trial_params"],
            {"graduation_strategy": "manual"},
        )

    def test_clip_upload_trial_preserves_explicit_trial_params(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)
        extra_data = {
            "trial_params": {
                "graduation_strategy": "ss_performance",
                "custom_field": "1",
            },
        }

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch.object(client.private, "get", return_value=ok_response):
                with mock.patch.object(
                    client.private,
                    "post",
                    side_effect=[ok_response, ok_response],
                ):
                    with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}) as clip_configure:
                        with mock.patch(
                            "builtins.open",
                            mock.mock_open(read_data=b"video-bytes"),
                        ):
                            with mock.patch("time.sleep"):
                                client.clip_upload(
                                    Path("example.mp4"),
                                    "caption",
                                    trial=True,
                                    extra_data=extra_data,
                                )

        self.assertEqual(clip_configure.call_args.args[8], "0")
        configure_extra = clip_configure.call_args.kwargs["extra_data"]
        self.assertEqual(
            configure_extra["trial_params"],
            {
                "graduation_strategy": "ss_performance",
                "custom_field": "1",
            },
        )

    def test_clip_upload_topics_adds_interest_topics_without_mutating_extra_data(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)
        extra_data = {"disable_comments": "1"}

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch.object(client.private, "get", return_value=ok_response):
                with mock.patch.object(
                    client.private,
                    "post",
                    side_effect=[ok_response, ok_response],
                ):
                    with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}) as clip_configure:
                        with mock.patch(
                            "builtins.open",
                            mock.mock_open(read_data=b"video-bytes"),
                        ):
                            with mock.patch("time.sleep"):
                                client.clip_upload(
                                    Path("example.mp4"),
                                    "caption",
                                    topics=[123, "456"],
                                    extra_data=extra_data,
                                )

        self.assertEqual(extra_data, {"disable_comments": "1"})
        configure_extra = clip_configure.call_args.kwargs["extra_data"]
        self.assertEqual(configure_extra["disable_comments"], "1")
        self.assertEqual(configure_extra["interest_topics"], ["123", "456"])

    def test_clip_upload_show_preview_in_feed_false_sends_feed_show_zero(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)

        with mock.patch(
            "instagrapi.mixins.clip.analyze_video",
            return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
        ):
            with mock.patch.object(client.private, "get", return_value=ok_response):
                with mock.patch.object(
                    client.private,
                    "post",
                    side_effect=[ok_response, ok_response],
                ):
                    with mock.patch.object(client, "clip_configure", return_value={"status": "ok"}) as clip_configure:
                        with mock.patch(
                            "builtins.open",
                            mock.mock_open(read_data=b"video-bytes"),
                        ):
                            with mock.patch("time.sleep"):
                                client.clip_upload(
                                    Path("example.mp4"),
                                    "caption",
                                    show_preview_in_feed=False,
                                )

        self.assertEqual(clip_configure.call_args.args[8], "0")

    def test_clip_configure_show_preview_in_feed_false_sends_feed_show_zero(self):
        client = self.build_client()

        with mock.patch.object(client, "photo_rupload", return_value=None):
            with mock.patch.object(client, "location_build", return_value=None):
                with mock.patch.object(client, "private_request", return_value={"status": "ok"}) as private_request:
                    client.clip_configure(
                        "upload-id",
                        Path("/tmp/thumb.jpg"),
                        720,
                        1280,
                        6023,
                        "caption",
                        show_preview_in_feed=False,
                    )

        payload = private_request.call_args.args[1]
        self.assertEqual(payload["clips_share_preview_to_feed"], "0")

    def test_clip_configure_sends_reel_facebook_crosspost_fields_in_signed_payload(self):
        client = self.build_client()
        destination_id = "9" * 114
        extra_data = client.clip_share_to_fb_extra_data(
            config={
                "default_share_to_fb_enabled": False,
                "share_to_fb_unavailable": True,
                "status": "ok",
            },
            destination_id=destination_id,
            destination_type="USER",
            attempt_id="attempt-id",
        )

        with (
            mock.patch.object(client, "photo_rupload", return_value=None),
            mock.patch.object(client, "location_build", return_value=None),
            mock.patch.object(client, "private_request", return_value={"status": "ok"}) as private_request,
        ):
            client.clip_configure(
                "upload-id",
                Path("/tmp/thumb.jpg"),
                720,
                1280,
                6023,
                "caption",
                extra_data=extra_data,
            )

        private_request.assert_called_once()
        self.assertEqual(private_request.call_args.args[0], "media/configure_to_clips/?video=1")
        self.assertTrue(private_request.call_args.kwargs["with_signature"])
        payload = private_request.call_args.args[1]
        self.assertEqual(payload["share_to_facebook"], "1")
        self.assertEqual(payload["cross_app_share_type"], "2")
        self.assertEqual(payload["share_to_fb_destination_id"], destination_id)
        self.assertEqual(len(payload["share_to_fb_destination_id"]), 114)
        self.assertEqual(payload["share_to_fb_destination_type"], "USER")
        self.assertEqual(
            payload["share_to_facebook_validation_bypass"],
            '["AUTO_CROSSPOST_SETTING"]',
        )
        self.assertNotIn("cross_app_share_fb_validation_check_bypass", payload)
        self.assertEqual(payload["no_token_crosspost"], "1")
        self.assertEqual(payload["attempt_id"], "attempt-id")

    def test_clip_upload_share_to_facebook_adds_crosspost_params_before_upload(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)
        extra_data = {"disable_comments": "1"}
        fb_extra = {
            "share_to_facebook": "1",
            "is_reel_shared_to_fb": True,
            "share_to_facebook_reels": True,
            "cross_app_share_type": "2",
            "share_to_fb_destination_id": "fb-destination-id",
            "share_to_fb_destination_type": "USER",
            "xpost_surface": "IG_REELS_COMPOSER",
            "no_token_crosspost": "1",
            "attempt_id": "attempt-id",
        }

        with mock.patch.object(client, "clip_share_to_fb_extra_data", return_value=fb_extra) as share_to_fb_extra:
            with mock.patch(
                "instagrapi.mixins.clip.analyze_video",
                return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
            ) as analyze_video:
                with mock.patch.object(client.private, "get", return_value=ok_response):
                    with mock.patch.object(
                        client.private,
                        "post",
                        side_effect=[ok_response, ok_response],
                    ):
                        with mock.patch.object(
                            client, "clip_configure", return_value={"status": "ok"}
                        ) as clip_configure:
                            with mock.patch(
                                "builtins.open",
                                mock.mock_open(read_data=b"video-bytes"),
                            ):
                                with mock.patch("time.sleep"):
                                    client.clip_upload(
                                        Path("example.mp4"),
                                        "caption",
                                        share_to_facebook=True,
                                        fb_destination_id="fb-destination-id",
                                        fb_destination_type="USER",
                                        extra_data=extra_data,
                                    )

        share_to_fb_extra.assert_called_once_with(
            destination_id="fb-destination-id",
            destination_type="USER",
            destination_audience_type=None,
            xpost_surface="IG_REELS_COMPOSER",
            validation_check_bypass=None,
        )
        analyze_video.assert_called_once()
        self.assertEqual(extra_data, {"disable_comments": "1"})
        configure_extra = clip_configure.call_args.kwargs["extra_data"]
        self.assertEqual(configure_extra["disable_comments"], "1")
        self.assertEqual(configure_extra["share_to_fb_destination_id"], "fb-destination-id")
        self.assertEqual(configure_extra["cross_app_share_type"], "2")
        self.assertTrue(configure_extra["share_to_facebook_reels"])
        self.assertEqual(configure_extra["xpost_surface"], "IG_REELS_COMPOSER")

    def test_clip_upload_share_to_threads_adds_crosspost_params_before_upload(self):
        client = self.build_client()
        client.last_json = {"media": self.build_media_payload()}
        ok_response = Mock(status_code=200)
        threads_extra = {
            "share_to_threads": "1",
            "share_to_threads_destination_id": "threads-destination",
        }

        with mock.patch.object(
            client,
            "media_share_to_threads_extra_data",
            return_value=threads_extra,
        ) as share_to_threads_extra:
            with mock.patch(
                "instagrapi.mixins.clip.analyze_video",
                return_value=(Path("/tmp/thumb.jpg"), 720, 1280, 6.023),
            ):
                with mock.patch.object(client.private, "get", return_value=ok_response):
                    with mock.patch.object(
                        client.private,
                        "post",
                        side_effect=[ok_response, ok_response],
                    ):
                        with mock.patch.object(
                            client,
                            "clip_configure",
                            return_value={"status": "ok"},
                        ) as clip_configure:
                            with mock.patch(
                                "builtins.open",
                                mock.mock_open(read_data=b"video-bytes"),
                            ):
                                with mock.patch("time.sleep"):
                                    client.clip_upload(
                                        Path("example.mp4"),
                                        "caption",
                                        share_to_threads=True,
                                        threads_destination_id="threads-destination",
                                    )

        share_to_threads_extra.assert_called_once_with(
            destination_id="threads-destination",
            validation_bypass=None,
        )
        configure_extra = clip_configure.call_args.kwargs["extra_data"]
        self.assertEqual(configure_extra, threads_extra)

    def test_video_story_upload_falls_back_to_recent_story_when_configure_has_no_media(self):
        client = self.build_client()
        existing = self.build_story("20", media_type=2)
        uploaded = self.build_story("21", media_type=2)

        with mock.patch.object(
            client,
            "video_rupload",
            return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
        ):
            with mock.patch.object(client, "video_configure_to_story", return_value={"status": "ok"}):
                with mock.patch.object(client, "user_stories", side_effect=[[existing], [uploaded, existing]]):
                    with mock.patch("time.sleep"):
                        result = client.video_upload_to_story(Path("story.mp4"))

        self.assertEqual(result.id, uploaded.id)

    def test_video_story_fit_resize_renders_canvas_before_upload(self):
        client = self.build_client()
        existing = self.build_story("20", media_type=2)
        uploaded = self.build_story("21", media_type=2)

        with tempfile.TemporaryDirectory() as tmpdir:
            fitted = Path(tmpdir) / "fitted.mp4"
            fitted.touch()
            rendered = StoryBuild(path=str(fitted), mentions=[], paths=[], stickers=[])
            with mock.patch("instagrapi.mixins.video.StoryBuilder") as story_builder:
                story_builder.return_value.video_fit.return_value = rendered
                with mock.patch.object(
                    client,
                    "video_rupload",
                    return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
                ) as video_rupload:
                    with mock.patch.object(client, "video_configure_to_story", return_value={"status": "ok"}):
                        with mock.patch.object(client, "user_stories", side_effect=[[existing], [uploaded, existing]]):
                            with mock.patch("time.sleep"):
                                result = client.video_upload_to_story(Path("wide.mp4"), resize_mode="fit")

        self.assertEqual(result.id, uploaded.id)
        story_builder.assert_called_once_with(Path("wide.mp4"))
        story_builder.return_value.video_fit.assert_called_once()
        video_rupload.assert_called_once_with(Path(rendered.path), None, to_story=True)

    def test_video_direct_upload_raises_clear_error_when_configure_has_no_message(self):
        client = self.build_client()

        with mock.patch.object(
            client,
            "video_rupload",
            return_value=("1", 720, 1280, 5, Path("/tmp/thumb.jpg")),
        ):
            with mock.patch.object(client, "video_configure_to_story", return_value={"status": "ok"}):
                with mock.patch("time.sleep"):
                    with self.assertRaises(VideoConfigureStoryError) as ctx:
                        client.video_upload_to_direct(
                            Path("story.mp4"),
                            thread_ids=[123],
                        )

        self.assertIn("without message_metadata payload", str(ctx.exception))

    def test_cutout_sticker_upload_raises_clear_error_when_configure_has_no_media(self):
        client = self.build_client()

        with mock.patch.object(client, "private_request", return_value={"status": "ok"}):
            with self.assertRaises(PrivateError) as ctx:
                client.media_configure_to_cutout_sticker("1", manual_box=[0.0, 0.0, 1.0, 1.0])

        self.assertIn("without media payload", str(ctx.exception))

    def test_cutout_sticker_upload_uses_returned_media_payload(self):
        client = self.build_client()
        media_payload = self.build_media_payload(media_type=1)

        with mock.patch.object(
            client,
            "private_request",
            return_value={"status": "ok", "media": media_payload},
        ):
            media = client.media_configure_to_cutout_sticker("1", manual_box=[0.0, 0.0, 1.0, 1.0])

        self.assertIsInstance(media, Media)
        self.assertEqual(media.media_type, 1)

    def test_media_delete_cutout_sticker_posts_sticker_id(self):
        client = self.build_client()
        client.authorization_data = {"ds_user_id": "1"}

        with mock.patch.object(client, "private_request", return_value={"status": "ok"}) as private_request:
            self.assertTrue(client.media_delete_cutout_sticker(123))

        private_request.assert_called_once_with("media/delete_cutout_sticker/", {"cutout_sticker_id": "123"})

    def test_cutout_sticker_accepts_live_response_without_user_and_taken_at(self):
        client = self.build_client()
        client.username = "example"
        client.authorization_data = {"ds_user_id": "7"}
        # Shape returned by media/configure_to_cutout_sticker/ on a real account
        payload = {
            "code": "abc",
            "id": "123_7",
            "image_versions2": {"candidates": [{"url": "https://example.com/a.webp", "width": 256, "height": 256}]},
            "media_type": 1,
            "strong_id__": "123_7",
            "original_height": 256,
            "original_width": 256,
            "pk": 123,
        }

        with mock.patch.object(client, "private_request", return_value={"status": "ok", "media": payload}):
            media = client.media_configure_to_cutout_sticker("1")

        self.assertEqual(media.user.pk, "7")
        self.assertEqual(media.user.username, "example")
        self.assertEqual(media.media_type, 1)
        self.assertIsNotNone(media.taken_at)

    def test_video_cutout_sticker_uploads_one_frame_and_removes_it(self):
        client = self.build_client()
        uploaded = []

        def rupload(path):
            uploaded.append((path, path.exists()))
            return "123", 720, 1280

        with mock.patch("instagrapi.mixins.video.generate_video_thumbnail") as generate:
            generate.side_effect = lambda video, frame: frame.write_bytes(b"jpg")
            with mock.patch.object(client, "photo_rupload", side_effect=rupload):
                with mock.patch.object(client, "media_configure_to_cutout_sticker") as configure:
                    client.video_upload_to_cutout_sticker(Path("sticker.mp4"), extra_data={"source_type": "camera"})

        frame, existed_during_upload = uploaded[0]
        self.assertEqual(frame.suffix, ".jpg")
        self.assertTrue(existed_during_upload)
        self.assertFalse(frame.exists())
        configure.assert_called_once_with(
            "123",
            manual_box=[0.0, 0.0, 1.0, 1.0],
            use_ai_detection=False,
            extra_data={"source_type": "camera"},
        )

    def test_video_cutout_sticker_uploads_webp_directly_with_ai_detection(self):
        client = self.build_client()

        with mock.patch("instagrapi.mixins.video.generate_video_thumbnail") as generate:
            with mock.patch.object(client, "photo_rupload", return_value=("123", 512, 512)) as rupload:
                with mock.patch.object(client, "media_configure_to_cutout_sticker") as configure:
                    client.video_upload_to_cutout_sticker(Path("sticker.webp"), bypass_ai=False)

        generate.assert_not_called()
        rupload.assert_called_once_with(Path("sticker.webp"))
        configure.assert_called_once_with("123", manual_box=None, use_ai_detection=True, extra_data=None)

    def test_video_cutout_sticker_extracts_a_real_frame(self):
        try:
            import imageio_ffmpeg
            import moviepy  # noqa: F401
        except ImportError:
            self.skipTest("MoviePy and imageio_ffmpeg are required to extract a frame")
        client = self.build_client()
        sizes = []

        def rupload(path):
            with Image.open(path) as image:
                sizes.append(image.size)
            return "123", 320, 240

        with tempfile.TemporaryDirectory() as tmpdir:
            video = Path(tmpdir) / "video.mp4"
            command = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi"]
            command += ["-i", "testsrc=s=320x240:r=15:d=1", "-pix_fmt", "yuv420p", str(video)]
            subprocess.run(command, check=True)

            with mock.patch.object(client, "photo_rupload", side_effect=rupload):
                with mock.patch.object(client, "media_configure_to_cutout_sticker"):
                    client.video_upload_to_cutout_sticker(video)

        self.assertEqual(sizes, [(320, 240)])

    def test_clip_upload_as_reel_with_music_does_not_mutate_extra_data(self):
        client = self.build_client()
        extra_data = {"share_to_facebook": 1}
        track = Mock(
            uri="https://example.com/track.m4a",
            highlight_start_times_in_ms=[1500],
            display_artist="Artist",
            id="track-id",
            audio_cluster_id="cluster-id",
            title="Track title",
        )

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path

            def subclipped(self, start, end):
                return self

            def close(self):
                return None

        class FakeVideoClip:
            def __init__(self, path):
                self.path = path
                self.duration = 2.5

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip
        fake_mp.AudioFileClip = FakeAudioClip

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            video_path = Path(tmpdir) / "output.mp4"
            with mock.patch.dict(
                "sys.modules",
                {
                    "moviepy": fake_mp,
                },
            ):
                with mock.patch("tempfile.mktemp", side_effect=[str(audio_path), str(video_path)]):
                    with mock.patch.object(client, "track_download_by_url", return_value=audio_path):
                        with mock.patch.object(client, "clip_upload", return_value="uploaded") as clip_upload:
                            result = client.clip_upload_as_reel_with_music(
                                Path("input.mp4"),
                                "caption",
                                track,
                                extra_data=extra_data,
                            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(extra_data, {"share_to_facebook": 1})
        upload_extra = clip_upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["share_to_facebook"], 1)
        self.assertIn("clips_audio_metadata", upload_extra)
        self.assertIn("music_params", upload_extra)

    def test_clip_upload_as_reel_with_music_includes_music_canonical_id(self):
        client = self.build_client()
        track = Mock(
            uri="https://example.com/track.m4a",
            highlight_start_times_in_ms=[1500],
            display_artist="Artist",
            id="track-id",
            audio_cluster_id="cluster-id",
            music_canonical_id="canonical-id",
            title="Track title",
        )

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path

            def subclipped(self, start, end):
                return self

            def close(self):
                return None

        class FakeVideoClip:
            def __init__(self, path):
                self.path = path
                self.duration = 2.5

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip
        fake_mp.AudioFileClip = FakeAudioClip

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            video_path = Path(tmpdir) / "output.mp4"
            with mock.patch.dict(
                "sys.modules",
                {
                    "moviepy": fake_mp,
                },
            ):
                with mock.patch("tempfile.mktemp", side_effect=[str(audio_path), str(video_path)]):
                    with mock.patch.object(client, "track_download_by_url", return_value=audio_path):
                        with mock.patch.object(client, "clip_upload", return_value="uploaded") as clip_upload:
                            client.clip_upload_as_reel_with_music(
                                Path("input.mp4"),
                                "caption",
                                track,
                            )

        upload_extra = clip_upload.call_args.kwargs["extra_data"]
        self.assertEqual(
            upload_extra["clips_audio_metadata"]["song"]["music_canonical_id"],
            "canonical-id",
        )
        self.assertEqual(
            upload_extra["music_params"]["music_canonical_id"],
            "canonical-id",
        )

    def test_clip_upload_as_reel_with_music_keeps_audio_window_inside_track(self):
        client = self.build_client()
        track = Mock(
            uri="https://example.com/track.m4a",
            highlight_start_times_in_ms=[173000],
            display_artist="Artist",
            id="track-id",
            audio_cluster_id="cluster-id",
            title="Track title",
        )
        audio_segments = []

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path
                self.duration = 174.0

            def subclipped(self, start, end):
                if end > self.duration:
                    raise OSError(f"end {end} exceeds audio duration {self.duration}")
                audio_segments.append((start, end))
                return self

            def close(self):
                return None

        class FakeVideoClip:
            def __init__(self, path):
                self.path = path
                self.duration = 2.5

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip
        fake_mp.AudioFileClip = FakeAudioClip

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            video_path = Path(tmpdir) / "output.mp4"
            with mock.patch.dict(
                "sys.modules",
                {
                    "moviepy": fake_mp,
                },
            ):
                with mock.patch("tempfile.mktemp", side_effect=[str(audio_path), str(video_path)]):
                    with mock.patch.object(client, "track_download_by_url", return_value=audio_path):
                        with mock.patch.object(client, "clip_upload", return_value="uploaded") as clip_upload:
                            result = client.clip_upload_as_reel_with_music(
                                Path("input.mp4"),
                                "caption",
                                track,
                            )

        self.assertEqual(result, "uploaded")
        self.assertEqual(audio_segments, [(171.5, 174.0)])
        upload_extra = clip_upload.call_args.kwargs["extra_data"]
        self.assertEqual(upload_extra["music_params"]["audio_asset_start_time_in_ms"], 171500)
        self.assertEqual(upload_extra["music_params"]["overlap_duration_in_ms"], 2500)

    def test_clip_upload_as_reel_with_music_cleans_temp_files_on_failure(self):
        client = self.build_client()
        track = Mock(
            uri="https://example.com/track.m4a",
            highlight_start_times_in_ms=[0],
            display_artist="Artist",
            id="track-id",
            audio_cluster_id="cluster-id",
            title="Track title",
        )

        class FakeAudioClip:
            def __init__(self, path):
                self.path = path

            def subclipped(self, start, end):
                return self

            def close(self):
                return None

        class FakeVideoClip:
            def __init__(self, path):
                self.path = path
                self.duration = 2.5

            def with_audio(self, audio_clip):
                self.audio_clip = audio_clip
                return self

            def write_videofile(self, path):
                Path(path).write_bytes(b"video")

            def close(self):
                return None

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip
        fake_mp.AudioFileClip = FakeAudioClip

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_path = Path(tmpdir) / "track.m4a"
            audio_path.write_bytes(b"audio")
            video_path = Path(tmpdir) / "output.mp4"
            with mock.patch.dict(
                "sys.modules",
                {
                    "moviepy": fake_mp,
                },
            ):
                with mock.patch("tempfile.mktemp", side_effect=[str(audio_path), str(video_path)]):
                    with mock.patch.object(client, "track_download_by_url", return_value=audio_path):
                        with mock.patch.object(
                            client,
                            "clip_upload",
                            side_effect=ClipConfigureError("boom"),
                        ):
                            with self.assertRaises(ClipConfigureError):
                                client.clip_upload_as_reel_with_music(
                                    Path("input.mp4"),
                                    "caption",
                                    track,
                                )

            self.assertFalse(audio_path.exists())
            self.assertFalse(video_path.exists())

    def test_clip_analyze_video_closes_video_file(self):
        import instagrapi.mixins.clip as clip_mixin

        closed = {"value": False}

        class FakeVideoClip:
            def __init__(self, path):
                self.size = (720, 1280)
                self.duration = 5

            def close(self):
                closed["value"] = True

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip

        with mock.patch.dict(
            "sys.modules",
            {
                "moviepy": fake_mp,
            },
        ):
            result = clip_mixin.analyze_video(Path("input.mp4"), thumbnail=Path("thumb.jpg"))

        self.assertEqual(result, (Path("thumb.jpg"), 720, 1280, 5))
        self.assertTrue(closed["value"])

    def test_video_analyze_video_closes_video_file_on_save_frame_error(self):
        import instagrapi.mixins.video as video_mixin

        closed = {"value": False}

        class FakeVideoClip:
            def __init__(self, path):
                self.size = (720, 1280)
                self.duration = 5

            def save_frame(self, path, t):
                raise RuntimeError("save failed")

            def close(self):
                closed["value"] = True

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip

        with mock.patch.dict(
            "sys.modules",
            {
                "moviepy": fake_mp,
            },
        ):
            with self.assertRaises(RuntimeError):
                video_mixin.analyze_video(Path("input.mp4"))

        self.assertTrue(closed["value"])

    def test_clip_analyze_video_closes_video_file_on_save_frame_error(self):
        import instagrapi.mixins.clip as clip_mixin

        closed = {"value": False}

        class FakeVideoClip:
            def __init__(self, path):
                self.size = (720, 1280)
                self.duration = 5

            def save_frame(self, path, t):
                raise RuntimeError("save failed")

            def close(self):
                closed["value"] = True

        fake_mp = types.ModuleType("moviepy")
        fake_mp.VideoFileClip = FakeVideoClip

        with mock.patch.dict(
            "sys.modules",
            {
                "moviepy": fake_mp,
            },
        ):
            with self.assertRaises(RuntimeError):
                clip_mixin.analyze_video(Path("input.mp4"))

        self.assertTrue(closed["value"])

    def _assert_crop_thumbnail_closes_images(self, module):
        source_image = None
        cropped_image = None

        class FakeImage:
            def __init__(self, size=(1780, 1000)):
                self.size = size
                self.closed = False
                self.saved = False
                self.crop_box = None
                self.crop_result = None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                self.close()

            def crop(self, box):
                self.crop_box = box
                return self.crop_result

            def save(self, fp):
                self.saved = True

            def close(self):
                self.closed = True

        source_image = FakeImage()
        cropped_image = FakeImage()
        source_image.crop_result = cropped_image

        with mock.patch.object(module.Image, "open", return_value=source_image) as image_open:
            with mock.patch("builtins.open", mock.mock_open()) as output_open:
                result = module.crop_thumbnail(Path("thumb.jpg"))

        self.assertTrue(result)
        image_open.assert_called_once_with("thumb.jpg")
        output_open.assert_called_once_with(Path("thumb.jpg"), "wb")
        expected_box = (609.1011235955056, 0, 1170.8988764044943, 1000)
        for actual, expected in zip(source_image.crop_box, expected_box):
            self.assertAlmostEqual(actual, expected)
        self.assertTrue(source_image.closed)
        self.assertTrue(cropped_image.saved)
        self.assertTrue(cropped_image.closed)

    def test_clip_crop_thumbnail_closes_source_and_cropped_images(self):
        import instagrapi.mixins.clip as clip_mixin

        self._assert_crop_thumbnail_closes_images(clip_mixin)

    def test_igtv_crop_thumbnail_closes_source_and_cropped_images(self):
        import instagrapi.mixins.igtv as igtv_mixin

        self._assert_crop_thumbnail_closes_images(igtv_mixin)

    def test_video_story_sticker_ids_include_all_stickers(self):
        client = self.build_client()

        with mock.patch.object(client, "private_request") as private_request:
            private_request.side_effect = [
                {"status": "ok"},
                {"status": "ok"},
            ]
            client.video_configure_to_story(
                upload_id="1",
                width=720,
                height=1280,
                duration=5,
                thumbnail=Path("/tmp/placeholder.jpg"),
                caption="",
                links=[StoryLink(webUri="https://example.com")],
                hashtags=[
                    StoryHashtag(
                        hashtag=Hashtag(id="1", name="example"),
                        x=0.2,
                        y=0.3,
                        width=0.5,
                        height=0.2,
                    )
                ],
            )

        configure_args, _ = private_request.call_args_list[1]
        self.assertEqual(
            configure_args[1]["story_sticker_ids"],
            "hashtag_sticker,link_sticker_default",
        )

    def test_extract_story_v1_reads_links_from_story_link_stickers(self):
        story = extract_story_v1(
            {
                "pk": "1",
                "id": "1_2",
                "code": "abc",
                "taken_at": 1710000000,
                "media_type": 1,
                "image_versions2": {
                    "candidates": [
                        {
                            "url": "https://example.com/thumbnail.jpg",
                            "width": 720,
                            "height": 1280,
                        }
                    ]
                },
                "user": {
                    "pk": "2",
                    "username": "example",
                    "profile_pic_url": "https://example.com/profile.jpg",
                },
                "story_link_stickers": [
                    {
                        "x": 0.5,
                        "y": 0.5,
                        "width": 0.5,
                        "height": 0.2,
                        "rotation": 0.0,
                        "story_link": {
                            "url": "https://example.com/story-link",
                            "link_type": "web",
                        },
                    }
                ],
                "story_hashtags": [
                    {
                        "x": 0.2,
                        "y": 0.3,
                        "width": 0.5,
                        "height": 0.2,
                        "rotation": 0.0,
                        "hashtag": {"id": "1", "name": "example"},
                    }
                ],
            }
        )

        self.assertEqual(len(story.links), 1)
        self.assertEqual(str(story.links[0].webUri), "https://example.com/story-link")
        self.assertEqual(len(story.stickers), 1)
        self.assertEqual(len(story.hashtags), 1)
        self.assertEqual(story.hashtags[0].hashtag.name, "example")
