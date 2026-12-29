"""Downloads: what goes over the wire, and which answers are refused. A local server answers for every host."""

import threading
import time
import unittest
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from unittest import mock
from urllib.request import HTTPSHandler

import check
import live
from pricelib import web
from pricelib.rules import MAX_BYTES, Problem

URL = "https://prices.example/list"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append((self.path, self.headers))
        self.server.answer(self)

    def log_message(self, *_):
        pass


class Server(ThreadingTCPServer):  # Not HTTPServer, which looks its own name up, and that can take 30 seconds.
    daemon_threads = True


class LocalServer(unittest.TestCase):
    def setUp(self):
        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.seen = []
        self.reply(b"prices")
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        # Everything but the encryption is real: each HTTPS request goes to the server above instead.
        def connect(host, timeout, **_):
            return HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=timeout)

        patch = mock.patch.object(HTTPSHandler, "https_open", lambda self, request: self.do_open(connect, request))
        patch.start()
        self.addCleanup(patch.stop)

    def reply(self, body, status=200, declared=None, **headers):
        def answer(request):
            request.send_response(status)
            request.send_header("Content-Length", str(len(body) if declared is None else declared))
            for name, value in headers.items():
                request.send_header(name.replace("_", "-"), value)
            request.end_headers()
            request.wfile.write(body)
        self.server.answer = answer

    def sent(self):
        """The one request's headers, without those that describe the connection."""
        [(_, headers)] = self.server.seen
        return {name: value for name, value in headers.items()
                if name not in ("Host", "Connection", "Accept-Encoding")}


class Requests(LocalServer):
    def test_live_sends_exactly_the_apps_headers(self):
        self.reply(b"{}", Content_Type="application/json")
        self.assertEqual(live.served(), b"{}")
        self.assertEqual(self.sent(), {"Accept": "application/json", "Accept-Language": "en",
                                       "User-Agent": "GaugeGlass"})
        self.assertEqual(self.server.seen[0][0], "/v1/models.json")
        self.assertEqual(self.server.seen[0][1]["Host"], "prices.mangostruck.com")

    def test_check_names_itself(self):
        """Cloudflare answers Python's own name with a 403."""
        for url, size, host in ((check.PAGE, check.PAGE_BYTES, "platform.claude.com"),
                                (check.LIST, check.LIST_BYTES, "raw.githubusercontent.com")):
            with self.subTest(url=url):
                self.server.seen.clear()
                self.assertEqual(check.download(url, check.HEADERS, size)[0], b"prices")
                self.assertEqual(self.sent(), {"User-Agent": "model-prices-check/1"})
                self.assertEqual(self.server.seen[0][1]["Host"], host)

    def test_every_address_is_https(self):
        for url in (check.PAGE, check.LIST, live.URL):
            self.assertTrue(url.startswith("https://"), url)

    def test_the_caps(self):
        self.assertEqual((check.PAGE_BYTES, check.LIST_BYTES, web.SECONDS), (2_000_000, 30_000_000, 30))


class Answers(LocalServer):
    def refused(self, *words, limit=100, **options):
        with self.assertRaises(Problem) as caught:
            web.download(URL, {}, limit, **options)
        for word in (URL, *words):
            self.assertIn(word, str(caught.exception))

    def test_a_body_and_its_type(self):
        self.reply(b"[]", Content_Type="Application/JSON; charset=utf-8")
        self.assertEqual(web.download(URL, {}, 100), (b"[]", "application/json"))

    def test_the_cap_counts_what_arrives(self):
        self.reply(b"x" * 100)
        self.assertEqual(len(web.download(URL, {}, 100)[0]), 100)
        self.reply(b"x" * 101)
        self.refused("100 bytes")

    def test_a_body_without_a_length_has_the_same_cap(self):
        def endless(request):
            request.send_response(200)
            request.end_headers()
            try:
                while True:
                    request.wfile.write(b"x" * 1000)
            except OSError:
                pass
        self.server.answer = endless
        self.refused("5000 bytes", limit=5000)

    def test_a_body_that_was_cut_short_is_refused(self):
        self.reply(b"x" * 50, declared=60)
        self.refused("cut short")

    def test_the_time_limit_covers_a_slow_drip(self):
        def drip(request):
            request.send_response(200)
            request.end_headers()
            try:
                for _ in range(100):
                    request.wfile.write(b"x")
                    time.sleep(0.02)
            except OSError:
                pass
        self.server.answer = drip
        with mock.patch.object(web, "SECONDS", 0.2):
            self.refused("0.2 seconds", limit=1000)

    def test_silence_is_refused(self):
        done = threading.Event()
        self.server.answer = lambda request: done.wait(5)
        with mock.patch.object(web, "SECONDS", 0.1):
            self.refused("timed out")
        done.set()

    def test_any_status_but_200_is_refused(self):
        for status in (201, 204, 403, 404, 500):
            with self.subTest(status=status):
                self.reply(b"" if status == 204 else b"sorry", status)
                self.refused(str(status))

    def redirect(self, target):
        """The first request is sent to `target`, and any other is answered."""
        def answer(request):
            if len(self.server.seen) == 1:
                request.send_response(302)
                request.send_header("Location", target)
                request.send_header("Content-Length", "0")
                request.end_headers()
            else:
                self.reply(b"moved")
                self.server.answer(request)
        self.server.seen.clear()
        self.server.answer = answer

    def test_a_redirect_within_the_host_is_followed(self):
        for target in ("/new", "https://prices.example/new"):
            with self.subTest(target=target):
                self.redirect(target)
                self.assertEqual(web.download(URL, {"User-Agent": "x"}, 100)[0], b"moved")
                self.assertEqual([path for path, _ in self.server.seen], ["/list", "/new"])
                self.assertEqual(self.server.seen[1][1]["User-Agent"], "x")

    def test_a_redirect_to_anywhere_else_is_refused(self):
        for target in ("https://other.example/list", "//other.example/list", "http://prices.example/list",
                       "https://prices.example:8443/list", "https://prices.example@other.example/",
                       "file:///etc/hosts"):
            with self.subTest(target=target):
                self.redirect(target)
                self.refused("302")
                self.assertEqual(len(self.server.seen), 1)

    def test_no_redirect_is_followed_where_the_app_would_not(self):
        self.redirect("/new")
        self.refused("302", redirects=False)
        self.assertEqual(len(self.server.seen), 1)

    def test_live_takes_only_what_the_app_would(self):
        self.reply(b"{}", Content_Type="text/html")
        with self.assertRaisesRegex(Problem, "text/html"):
            live.served()
        self.reply(b"x" * (MAX_BYTES + 1), Content_Type="application/json")
        with self.assertRaisesRegex(Problem, str(MAX_BYTES)):
            live.served()
        self.redirect("/v2/models.json")
        with self.assertRaisesRegex(Problem, "302"):
            live.served()

    def test_a_connection_that_fails_is_refused(self):
        for error in (OSError("no route"), HTTPException("not HTTP"), ValueError("bad address")):
            with self.subTest(error=error), mock.patch.object(HTTPSHandler, "https_open", side_effect=error):
                self.refused(str(error))


if __name__ == "__main__":
    unittest.main()
