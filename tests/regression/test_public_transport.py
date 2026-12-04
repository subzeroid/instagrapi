import sys
from importlib.metadata import requires
from unittest import mock

from packaging.requirements import Requirement

from instagrapi import Client


def test_default_public_transport_does_not_require_curl_adapter():
    assert Client().public_transport == "requests"


def test_public_user_agent_override_is_preserved():
    client = Client(public_user_agent="custom-public-agent")

    assert client.public.headers["User-Agent"] == "custom-public-agent"


def test_curl_extra_works_without_external_adapter():
    requirements = [Requirement(value) for value in requires("instagrapi")]
    assert all(requirement.name != "curl-adapter" for requirement in requirements)
    with mock.patch.dict(sys.modules, {"curl_adapter": None}):
        client = Client(public_transport="curl", public_transport_impersonate="chrome")
        restored = Client(settings=client.get_settings())
    assert restored.public_transport == "curl"
    assert restored.public_transport_impersonate == "chrome"
