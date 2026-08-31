import argparse
import importlib.util
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).parents[1] / "scripts" / "generate-atlas-image.py"
SPEC = importlib.util.spec_from_file_location("generate_atlas_image", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        if isinstance(self.payload, bytes):
            return self.payload
        return json.dumps(self.payload).encode("utf-8")


def args(output):
    return argparse.Namespace(
        prompt="A simple test image",
        out=str(output),
        model=MODULE.DEFAULT_MODEL,
        size="1024*1024",
        api_key_env="ATLASCLOUD_API_KEY",
        poll_attempts=3,
        poll_interval=0,
        timeout=10,
    )


class AtlasGenerationTests(unittest.TestCase):
    def test_submits_once_then_polls_and_downloads(self):
        png = b"\x89PNG\r\n\x1a\n" + b"test"
        responses = [
            FakeResponse({"data": {"id": "prediction-1"}}),
            FakeResponse({"data": {"status": "processing"}}),
            FakeResponse({"data": {"status": "completed", "outputs": ["https://example.test/result"]}}),
            FakeResponse(png),
        ]
        requests = []

        def urlopen(request, timeout):
            requests.append(request)
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.jpg"
            with mock.patch.dict(MODULE.os.environ, {"ATLASCLOUD_API_KEY": "test-key"}, clear=True), mock.patch.object(
                MODULE.urllib.request, "urlopen", side_effect=urlopen
            ):
                saved = MODULE.generate(args(output))

            self.assertEqual(saved.suffix, ".png")
            self.assertEqual(saved.read_bytes(), png)
            self.assertEqual(sum(request.get_method() == "POST" for request in requests), 1)
            self.assertEqual([request.get_method() for request in requests], ["POST", "GET", "GET", "GET"])

    def test_failed_submission_is_not_retried(self):
        attempts = []

        def urlopen(request, timeout):
            attempts.append(request)
            raise urllib.error.URLError("submission failed")

        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            MODULE.os.environ, {"ATLASCLOUD_API_KEY": "test-key"}, clear=True
        ), mock.patch.object(
            MODULE.urllib.request, "urlopen", side_effect=urlopen
        ), self.assertRaises(urllib.error.URLError):
            MODULE.generate(args(Path(directory) / "result.jpg"))

        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0].get_method(), "POST")


if __name__ == "__main__":
    unittest.main()
