"""One download, the same for every job: HTTPS, with a limit on its time, its size and where it may lead."""

import time
import urllib.request
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit

from pricelib.rules import Problem

SECONDS = 30


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect that stays on the same https host, if any may be followed. Another one is an error."""

    def __init__(self, allowed: bool):
        self.allowed = allowed

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if self.allowed and urlsplit(newurl)[:2] == urlsplit(request.full_url)[:2]:
            return super().redirect_request(request, fp, code, msg, headers, newurl)
        return None  # urllib then raises the redirect itself as an HTTPError.


def download(url: str, headers: dict[str, str], limit: int, redirects: bool = True) -> tuple[bytes, str]:
    """What an https address answers, and its content type. Anything but a whole 200 answer raises `Problem`."""
    opener = urllib.request.build_opener(_Redirects(redirects))
    end = time.monotonic() + SECONDS
    body = b""
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=SECONDS) as answer:
            if answer.status != 200:
                raise Problem(f"{url}: answered {answer.status}")
            while chunk := answer.read1(65_536):
                body += chunk
                if len(body) > limit:
                    raise Problem(f"{url}: is over {limit} bytes")
                if time.monotonic() > end:
                    raise Problem(f"{url}: took over {SECONDS} seconds")
            if answer.headers.get("Content-Length", str(len(body))) != str(len(body)):
                raise Problem(f"{url}: was cut short")
            return body, answer.headers.get_content_type()
    except HTTPError as error:
        with error:
            raise Problem(f"{url}: answered {error.code}") from None
    except (OSError, HTTPException, ValueError) as error:
        raise Problem(f"{url}: {error}") from None
