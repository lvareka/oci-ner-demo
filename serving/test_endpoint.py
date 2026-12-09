"""Smoke-test the serving endpoint: poll /health, then POST samples to /predict.

Usage:
  python test_endpoint.py                  # base URL from vm_ids.json
  python test_endpoint.py 92.6.148.231     # explicit IP
  python test_endpoint.py http://host:8080 # explicit base URL
"""

import json
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent

SAMPLES = [
    "Alice works at Oracle in Frankfurt .",
    "Google is headquartered in London .",
    "Bob deployed TensorFlow in Berlin .",
]


def base_url():
    """Resolve the target from argv (IP or URL) or from vm_ids.json."""
    if len(sys.argv) > 1:
        arg = sys.argv[1].rstrip("/")
        return arg if "://" in arg else f"http://{arg}:8080"
    ip = json.loads((HERE / "vm_ids.json").read_text())["public_ip"]
    return f"http://{ip}:8080"


def main():
    base = base_url()
    print(f"Polling {base}/health (cloud-init can take ~10 min) ...")
    # 72 x 10 s: cloud-init plus a cold container/model start.
    for _ in range(72):
        try:
            with urllib.request.urlopen(base + "/health", timeout=5) as r:
                if r.status == 200:
                    break
        except Exception as e:
            print("  not ready:", type(e).__name__)
        time.sleep(10)
    else:
        sys.exit("ERROR: /health never became ready")

    for text in SAMPLES:
        body = json.dumps({"text": text}).encode()
        req = urllib.request.Request(
            base + "/predict",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            print("\nINPUT:", text)
            print("OUTPUT:", json.loads(r.read().decode()))


if __name__ == "__main__":
    main()
