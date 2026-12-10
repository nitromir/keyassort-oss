import json, urllib.request, os
key = os.environ["REAL_LLM_KEY"]
body = json.dumps({"model": "deepseek/deepseek-v4.1-flash-ultrafast",
                   "messages": [{"role": "user", "content": "Reply with JSON {\"ok\":true}"}],
                   "max_tokens": 64}).encode()
req = urllib.request.Request("https://apis.opengateway.ai/v1/chat/completions", data=body,
                             headers={"Content-Type": "application/json",
                                      "Authorization": "Bearer " + key})
try:
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.load(r)
    print("model:", out.get("model"))
    print("text:", (out.get("choices") or [{}])[0].get("message", {}).get("content"))
    print("usage:", json.dumps(out.get("usage"))[:200])
except Exception as e:
    print("ERR:", type(e).__name__, str(e)[:300])
