import json, urllib.request
try:
    with urllib.request.urlopen("http://127.0.0.1:18888/v1/models", timeout=15) as r:
        data = json.load(r)
    ids = [m.get("id") for m in (data.get("data") or [])]
    print("models:", ids[:6])
except Exception as e:
    print("ERR:", type(e).__name__, str(e)[:300])

body = json.dumps({"model": "DeepSeek-v4.1-Flash-EXL3",
                   "messages": [{"role": "user", "content": "Reply with JSON {\"ok\":true}"}],
                   "max_tokens": 64, "temperature": 0}).encode()
req = urllib.request.Request("http://127.0.0.1:18888/v1/chat/completions", data=body,
                             headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.load(r)
    ch = (out.get("choices") or [{}])[0]
    print("result:", json.dumps(ch)[:400])
except Exception as e:
    print("ERR chat:", type(e).__name__, str(e)[:400])
