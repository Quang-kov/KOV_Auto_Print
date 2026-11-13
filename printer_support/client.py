import json
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


class ApiError(Exception):
    def __init__(self, code, status):
        self.code, self.status = code, status
        super().__init__(code)


class ApiClient:
    def __init__(self, base_url, token):
        url = urlsplit(base_url)
        if url.username or url.password or url.query or url.fragment or url.path not in {"", "/"}:
            raise ValueError("API URL must be an origin")
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}):
            raise ValueError("HTTPS required outside loopback")
        self.base = base_url.rstrip("/")
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, body=None):
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Invalid API path")
        data = json.dumps(body).encode() if body is not None else None
        req = Request(self.base + path, data=data, method=method,
                      headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        for attempt in range(2):
            try:
                with self.opener.open(req, timeout=15) as result:
                    return json.load(result)
            except (ConnectionResetError, ConnectionAbortedError):
                if attempt == 0:
                    time.sleep(0.05)
                    continue
                raise
            except HTTPError as exc:
                try:
                    code = json.load(exc).get("error", "HTTP_ERROR")
                except (ValueError, AttributeError):
                    code = "HTTP_ERROR"
                raise ApiError(code, exc.code) from None
