#!/usr/bin/env python3

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_API_BASE = "https://api.atlascloud.ai/api/v1"
DEFAULT_MODEL = "black-forest-labs/flux-schnell"
TERMINAL_FAILURES = {"failed", "error", "cancelled", "canceled"}


def env_value(name):
    if name in os.environ:
        return os.environ[name]
    lower_name = name.lower()
    for key, value in os.environ.items():
        if key.lower() == lower_name:
            return value
    return None


def validate_env_name(name):
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        raise ValueError("--api-key-env must name an environment variable, not contain a secret")


def request_json(url, api_key, method="GET", body=None, timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "custom-image-generation-atlas/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def response_data(payload):
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def prediction_id(payload):
    data = response_data(payload)
    return data.get("id") or data.get("prediction_id")


def prediction_status(payload):
    data = response_data(payload)
    return str(data.get("status") or payload.get("status") or "").lower()


def output_url(payload):
    data = response_data(payload)
    for container in (data, payload):
        for key in ("outputs", "output"):
            value = container.get(key)
            if isinstance(value, str) and value.startswith("http"):
                return value
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, str) and item.startswith("http"):
                        return item
                    if isinstance(item, dict):
                        url = item.get("url") or item.get("output_url")
                        if isinstance(url, str) and url.startswith("http"):
                            return url
        url = container.get("url") or container.get("output_url")
        if isinstance(url, str) and url.startswith("http"):
            return url
    return None


def poll_prediction(api_base, api_key, prediction, attempts, interval, timeout=60):
    endpoint = f"{api_base.rstrip('/')}/model/prediction/{prediction}"
    for attempt in range(attempts):
        payload = request_json(endpoint, api_key, timeout=timeout)
        url = output_url(payload)
        if url:
            return url
        status = prediction_status(payload)
        if status in TERMINAL_FAILURES:
            data = response_data(payload)
            message = data.get("error") or data.get("message") or status
            raise RuntimeError(f"Atlas prediction failed: {message}")
        if attempt + 1 < attempts:
            time.sleep(interval)
    raise TimeoutError(f"Atlas prediction did not finish after {attempts} checks")


def image_suffix(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    raise ValueError("Atlas output is not a recognized PNG, JPEG, or WebP image")


def save_image(url, output_path, timeout=120):
    request = urllib.request.Request(url, headers={"User-Agent": "custom-image-generation-atlas/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read()
    suffix = image_suffix(data)
    path = Path(output_path)
    if path.suffix.lower() not in ({".jpg", ".jpeg"} if suffix == ".jpg" else {suffix}):
        path = path.with_suffix(suffix)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def generate(args):
    validate_env_name(args.api_key_env)
    api_key = env_value(args.api_key_env)
    if not api_key:
        raise ValueError(f"missing Atlas API key in {args.api_key_env}")

    api_base = (env_value("ATLASCLOUD_BASE_URL") or DEFAULT_API_BASE).rstrip("/")
    body = {
        "model": args.model,
        "prompt": args.prompt,
        "size": args.size,
        "num_images": 1,
    }

    # Generation is billable, so this submission is intentionally never retried.
    submitted = request_json(
        f"{api_base}/model/generateImage",
        api_key,
        method="POST",
        body=body,
        timeout=args.timeout,
    )
    url = output_url(submitted)
    if not url:
        prediction = prediction_id(submitted)
        if not prediction:
            raise RuntimeError("Atlas response did not include a prediction id or output URL")
        url = poll_prediction(
            api_base,
            api_key,
            prediction,
            attempts=args.poll_attempts,
            interval=args.poll_interval,
            timeout=args.timeout,
        )
    return save_image(url, args.out, timeout=args.timeout)


def parse_args():
    parser = argparse.ArgumentParser(description="Generate a text-to-image result with Atlas Cloud")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--out", default="generated-atlas.jpg")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--size", default="1024*1024")
    parser.add_argument("--api-key-env", default="ATLASCLOUD_API_KEY")
    parser.add_argument("--poll-attempts", type=int, default=30)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if args.poll_attempts < 1:
        parser.error("--poll-attempts must be at least 1")
    if args.poll_interval < 0:
        parser.error("--poll-interval cannot be negative")
    return args


def main():
    try:
        path = generate(parse_args())
    except (ValueError, RuntimeError, TimeoutError, urllib.error.URLError) as error:
        raise SystemExit(f"Error: {error}") from error
    print(path)


if __name__ == "__main__":
    main()
