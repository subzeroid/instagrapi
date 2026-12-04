"""Requests adapter for the public web transport backed by curl_cffi."""

import io
import os
from email.message import Message
from threading import Lock, local
from types import SimpleNamespace
from weakref import WeakSet

from curl_cffi import CurlHttpVersion, CurlOpt, ffi
from curl_cffi import requests as curl_requests
from requests import exceptions
from requests.adapters import HTTPAdapter
from requests.utils import select_proxy
from urllib3._collections import HTTPHeaderDict
from urllib3.exceptions import ProtocolError
from urllib3.response import HTTPResponse


class _CurlBody(io.RawIOBase):
    """Expose native transfer chunks as a file for urllib3's content decoders."""

    def __init__(self, response):
        self.response = response
        self.chunks = response.iter_content()
        self.pending = memoryview(b"")

    def readable(self):
        return True

    def readinto(self, buffer):
        while not self.pending:
            try:
                chunk = next(self.chunks, None)
            except curl_requests.exceptions.RequestException as exc:
                raise ProtocolError("curl transfer interrupted", exc) from exc
            if chunk is None:
                return 0
            self.pending = memoryview(chunk)
        size = min(len(buffer), len(self.pending))
        buffer[:size] = self.pending[:size]
        self.pending = self.pending[size:]
        return size

    def close(self):
        if not self.closed:
            try:
                self.response.close()
            finally:
                super().close()


class PublicCurlAdapter(HTTPAdapter):
    def __init__(self, impersonate):
        super().__init__(max_retries=0)
        self.impersonate = impersonate
        self._local = local()
        self._sessions = WeakSet()
        self._lock = Lock()

    def _session(self, ca_directory):
        # Keep directory-specific libcurl settings isolated across concurrent requests.
        with self._lock:
            if not hasattr(self._local, "sessions"):
                self._local.sessions = {}
            sessions = self._local.sessions
            if ca_directory not in sessions:
                options = {CurlOpt.HTTP_CONTENT_DECODING: 0, CurlOpt.NOPROXY: ""}
                if ca_directory:
                    options.update({CurlOpt.CAPATH: ca_directory, CurlOpt.CAINFO: ffi.NULL})
                session = curl_requests.Session(
                    impersonate=self.impersonate,
                    discard_cookies=True,
                    trust_env=False,
                    curl_options=options,
                    use_thread_local_curl=False,
                )
                session.verify = True
                sessions[ca_directory] = session
                self._sessions.add(session)
            return sessions[ca_directory]

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        directory = verify if isinstance(verify, str) and os.path.isdir(verify) else None
        data = request.body
        if hasattr(data, "read"):
            data = data.read()
        elif isinstance(data, (bytearray, memoryview)):
            data = bytes(data)
        elif data is not None and not isinstance(data, (str, bytes)):
            data = b"".join(part.encode() if isinstance(part, str) else part for part in data)
        try:
            upstream = self._session(directory).request(
                request.method,
                request.url,
                data=data,
                headers=list(request.headers.items()),
                proxies={"all": select_proxy(request.url, proxies) or ""},
                timeout=timeout,
                verify=True if directory else verify,
                cert=cert,
                stream=stream,
                allow_redirects=False,
                accept_encoding=None,
                quote=False,
            )
        except curl_requests.exceptions.RequestException as exc:
            for parent in type(exc).__mro__:
                category = getattr(exceptions, parent.__name__, None)
                if isinstance(category, type) and issubclass(category, exceptions.RequestException):
                    raise category(str(exc), request=request) from exc
            raise exceptions.ConnectionError(str(exc), request=request) from exc

        pairs = [(key.decode("ascii"), val.decode("latin-1")) for key, val in upstream.headers.raw]
        message = Message()
        for key, val in pairs:
            message[key] = val
        body = io.BufferedReader(_CurlBody(upstream)) if stream else io.BytesIO(upstream.content)
        versions = {
            CurlHttpVersion.V1_0: 10,
            CurlHttpVersion.V1_1: 11,
            CurlHttpVersion.V2_0: 20,
            CurlHttpVersion.V3: 30,
        }
        raw = HTTPResponse(
            body=body,
            status=upstream.status_code,
            headers=HTTPHeaderDict(pairs),
            reason=upstream.reason,
            version=versions.get(upstream.http_version, 0),
            request_method=request.method,
            preload_content=False,
            decode_content=False,
            original_response=SimpleNamespace(msg=message, close=body.close, isclosed=lambda: body.closed),
        )
        return self.build_response(request, raw)

    def close(self):
        with self._lock:
            for session in list(self._sessions):
                session.close()
            self._sessions.clear()
            self._local = local()
        super().close()
