"""Standalone tests for pollinations_api.py (no Blender needed).

Run:  python3 -m unittest discover -s tests -v
All network access is mocked; nothing is generated and no Pollen spent.
"""

import http.client
import io
import json
import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pollinations_api as api  # noqa: E402


class FakeResponse:
    def __init__(self, body, content_type="application/json", status=200):
        self._body = body
        self.headers = {"Content-Type": content_type}
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_returning(response, capture=None):
    def _open(request, timeout=None):
        if capture is not None:
            capture.append(request)
        return response
    return _open


class PromptTests(unittest.TestCase):
    def test_texture_prompt_is_tileable(self):
        out = api.build_prompt("TEXTURE", "rusty metal")
        self.assertIn("rusty metal", out)
        self.assertIn("seamless tileable", out)

    def test_hdri_prompt_is_equirectangular(self):
        self.assertIn("equirectangular",
                      api.build_prompt("HDRI", "sunset beach"))

    def test_empty_prompt_rejected(self):
        with self.assertRaises(api.PollinationsError):
            api.build_prompt("TEXTURE", "   ")


class ImageRequestTests(unittest.TestCase):
    def test_url_shape(self):
        url = api.build_image_url("oak planks & nails", width=512,
                                  height=512, seed=7)
        self.assertTrue(url.startswith(
            "https://gen.pollinations.ai/image/oak%20planks%20%26%20nails?"))
        self.assertIn("model=tongyi-mai%2Fz-image-turbo", url)
        self.assertIn("width=512", url)
        self.assertIn("seed=7", url)

    def test_generate_sends_bearer_and_returns_bytes(self):
        capture = []
        png = b"\x89PNG\r\n\x1a\nfake"
        body, ctype = api.generate_image(
            "sk_test", "oak", opener=opener_returning(
                FakeResponse(png, "image/png"), capture))
        self.assertEqual(body, png)
        self.assertEqual(ctype, "image/png")
        self.assertEqual(capture[0].get_header("Authorization"),
                         "Bearer sk_test")

    def test_generate_without_key_fails_before_network(self):
        with self.assertRaises(api.PollinationsError):
            api.generate_image("", "oak")

    def test_non_image_response_rejected(self):
        with self.assertRaises(api.PollinationsError):
            api.generate_image("sk_test", "oak", opener=opener_returning(
                FakeResponse(b"{}", "application/json")))

    def test_402_message_mentions_balance(self):
        def _open(request, timeout=None):
            raise urllib.error.HTTPError(
                request.full_url, 402, "Payment Required", {},
                io.BytesIO(json.dumps(
                    {"error": {"message": "insufficient"}}).encode()))
        with self.assertRaises(api.PollinationsError) as ctx:
            api.generate_image("sk_test", "oak", opener=_open)
        self.assertIn("Not enough Pollen", str(ctx.exception))

    def test_dropped_download_resumes_with_range(self):
        png = b"\x89PNG\r\n\x1a\nfake-image-bytes"
        attempts = []

        class DroppingResponse(FakeResponse):
            def read(self):
                raise http.client.IncompleteRead(png[:8], len(png) - 8)

        def _open(request, timeout=None):
            attempts.append(request)
            if len(attempts) == 1:
                return DroppingResponse(b"", "image/png")
            return FakeResponse(png[8:], "image/png", status=206)

        body, _ctype = api.generate_image("sk_test", "oak", opener=_open)
        self.assertEqual(body, png)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[1].get_header("Range"), "bytes=8-")

    def test_repeated_dropped_download_is_a_clean_error(self):
        class DroppingResponse(FakeResponse):
            def read(self):
                raise http.client.IncompleteRead(b"partial", 100)

        with self.assertRaises(api.PollinationsError) as ctx:
            api.generate_image("sk_test", "oak", opener=opener_returning(
                DroppingResponse(b"", "image/png")))
        self.assertIn("Network error", str(ctx.exception))


class DeviceFlowTests(unittest.TestCase):
    def test_request_device_code_payload(self):
        capture = []
        data = api.request_device_code(opener=opener_returning(FakeResponse(
            json.dumps({"device_code": "dc", "user_code": "ABCD-1234",
                        "verification_uri_complete":
                        "https://enter.pollinations.ai/device?user_code=ABCD-1234",
                        "interval": 5, "expires_in": 1800}).encode()),
            capture))
        self.assertEqual(data["user_code"], "ABCD-1234")
        payload = json.loads(capture[0].data.decode())
        self.assertEqual(payload["models"], "image")
        self.assertNotIn("client_id", payload)  # optional without App Key

    def test_poll_pending_then_token(self):
        pending = api.poll_device_token("dc", opener=opener_returning(
            FakeResponse(json.dumps(
                {"error": "authorization_pending"}).encode())))
        self.assertIsNone(pending)
        token = api.poll_device_token("dc", opener=opener_returning(
            FakeResponse(json.dumps(
                {"access_token": "sk_test", "token_type": "bearer"}
            ).encode())))
        self.assertEqual(token, "sk_test")


class ModelListTests(unittest.TestCase):
    def test_default_is_first_quest_credit_model(self):
        self.assertEqual(api.DEFAULT_MODEL, "tongyi-mai/z-image-turbo")
        ids = [m for m, _label in api.QUEST_CREDIT_MODELS]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
