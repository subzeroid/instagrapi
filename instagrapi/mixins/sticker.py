import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from instagrapi.exceptions import ClientError, ClientGraphqlError
from instagrapi.utils.serialization import dumps
from instagrapi.utils.sticker import inspect_animated_webp

CONFIGURE_CUTOUT_STICKER_FRIENDLY_NAME = "IGDirectConfigureCutoutStickerMutation"
CONFIGURE_CUTOUT_STICKER_ROOT_FIELD = "xig_direct_configure_cutout_sticker"
CONFIGURE_CUTOUT_STICKER_CLIENT_DOC_ID = "12206059136599645443487720594"

STICKERS_FRIENDLY_NAME = "IGStickerConsolidatedQuery"
STICKERS_ROOT_FIELD = "xig_igd_stickers_query"
STICKERS_CLIENT_DOC_ID = "33864784116382645727617285904"


class StickerMixin:
    """
    Helpers for animated stickers in the personal Direct collection
    """

    def _animated_image_rupload(self, image_bytes: bytes, upload_id: str) -> int:
        """Upload animated WebP bytes unchanged to messenger_gif and return the media_id."""
        import requests

        entity_name = f"{upload_id}_0_{random.randint(10**9, 10**10 - 1)}"
        url = f"https://rupload.facebook.com/messenger_gif/{entity_name}"

        sess = requests.Session()
        sess.verify = self.tls_verify
        if getattr(self, "proxy", None):
            sess.proxies = {"http": self.proxy, "https": self.proxy}

        headers = self._messenger_rupload_headers(
            {
                "image_type": "FILE_ATTACHMENT",
                "render_as_sticker": "1",
                "desired_upload_handler": "animated_image",
            }
        )
        headers.update(
            {
                "content-type": "application/octet-stream",
                "offset": "0",
                "x-entity-length": str(len(image_bytes)),
                "x-entity-name": entity_name,
                "x-entity-type": "image/webp",
                "x-instagram-rupload-params": dumps(
                    {
                        "media_type": "-1",
                        "upload_id": upload_id,
                        "upload_engine_config_enum": "6",
                        "is_optimistic_upload": "false",
                    }
                ),
            }
        )
        response = sess.post(url, data=image_bytes, headers=headers, timeout=120)
        if response.status_code != 200:
            raise ClientError(f"messenger_gif upload POST failed: {response.status_code} {response.text[:300]}")
        try:
            media_id = int(response.json()["media_id"])
        except Exception as exc:
            raise ClientError(f"messenger_gif response missing media_id: {response.text[:300]}") from exc
        return media_id

    def animated_sticker_configure(self, media_id: int) -> Dict[str, Any]:
        """
        Save an uploaded animated image to the personal sticker collection.

        Parameters
        ----------
        media_id: int
            Identifier returned by the Direct animated image upload

        Returns
        -------
        Dict[str, Any]
            Raw ``xig_direct_configure_cutout_sticker`` payload
        """
        assert self.user_id, "Login required"
        # The same documents return a null root without an error on /graphql/query.
        result = self.private_graphql_www_request(
            friendly_name=CONFIGURE_CUTOUT_STICKER_FRIENDLY_NAME,
            variables={"data": {"media_id": str(media_id), "creation_flow_type": "riff"}},
            client_doc_id=CONFIGURE_CUTOUT_STICKER_CLIENT_DOC_ID,
        )
        return self._sticker_graphql_payload(result, CONFIGURE_CUTOUT_STICKER_ROOT_FIELD)

    def animated_sticker_upload(self, path: Path) -> Dict[str, Any]:
        """
        Create an animated sticker in the personal Direct collection.

        The file is uploaded byte for byte. It does not go through
        ``photo_rupload``, which re-encodes every image as a single JPEG frame.

        Parameters
        ----------
        path: Path
            Path to an animated WebP. Use
            ``instagrapi.utils.sticker.video_to_animated_webp`` to make one from a video.

        Returns
        -------
        Dict[str, Any]
            Raw ``xig_direct_configure_cutout_sticker`` payload
        """
        assert self.user_id, "Login required"
        content = Path(path).read_bytes()
        if not inspect_animated_webp(content).is_animated:
            raise ValueError("The WebP image must contain at least two distinct frames")
        media_id = self._animated_image_rupload(content, str(int(time.time() * 1000)))
        return self.animated_sticker_configure(media_id)

    def direct_stickers(self, sticker_types: Optional[List[str]] = None) -> Dict[str, Any]:
        """
        Retrieve the first page of stickers shown in the Direct sticker picker.

        Parameters
        ----------
        sticker_types: List[str], optional
            Sections to request, default is ``["CUTOUT_STICKER"]``, the personal collection

        Returns
        -------
        Dict[str, Any]
            Raw ``xig_igd_stickers_query`` payload
        """
        assert self.user_id, "Login required"
        result = self.private_graphql_www_request(
            friendly_name=STICKERS_FRIENDLY_NAME,
            variables={
                "data": {
                    "sticker_types": sticker_types or ["CUTOUT_STICKER"],
                    "request_surface": "direct_sticker",
                }
            },
            client_doc_id=STICKERS_CLIENT_DOC_ID,
        )
        return self._sticker_graphql_payload(result, STICKERS_ROOT_FIELD)

    @staticmethod
    def _sticker_graphql_payload(result: Dict[str, Any], root_field: str) -> Dict[str, Any]:
        if result.get("errors"):
            raise ClientGraphqlError(result["errors"])
        for key, value in (result.get("data") or {}).items():
            # Canonical naming can add a prefix and the arguments to the field name.
            if root_field in key and value:
                return value
        raise ClientGraphqlError(f"{root_field} is missing in the response")
