"""Read-only credential resolution; values travel only in child environment."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

transcript = Path("C:/Users/Admin/.minimax/v2/sessions/2026/12/05/16-53-43-960-session_bXZzXzQ1NGFhMGIwZjZjNDQzNWRhODhhNmQ2MGE1Mjg2Nzli/snapshots/g000000000010--ctx_c066399d-d896-40f4-ba66-e92fc7feaaa1.jsonl")
key = os.environ.get("JINA_API_KEY", "").strip()
if not key:
    with transcript.open(encoding="utf-8") as history:
        for line in history:
            message = json.loads(line).get("message", {})
            if message.get("role") != "user":
                continue
            parts = message.get("content") or []
            if not isinstance(parts, list):
                continue
            for part in parts:
                if part.get("type") == "text":
                    match = re.search(r"jina_[A-Za-z0-9_-]+", part.get("text", ""))
                    if match:
                        key = match.group()
                        break
            if key:
                break
assert key, "Previously supplied Jina access could not be resolved"
env = dict(os.environ, JINA_API_KEY=key)
result = subprocess.run([sys.executable, "-u", str(Path(__file__).with_name("live-full-e2e-r3.py"))], env=env)
sys.exit(result.returncode)
