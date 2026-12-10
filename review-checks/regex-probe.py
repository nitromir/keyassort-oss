import sys
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
from keyassort.content_authoring import _PRODUCT_PROMISE_RE, _SENTENCE_SPLIT_RE, _CONDITIONAL_RE

def flagged(text):
    out = []
    for s in _SENTENCE_SPLIT_RE.split(text):
        if _CONDITIONAL_RE.search(s):
            continue
        out.extend(_PRODUCT_PROMISE_RE.findall(s))
    return out

cases = [
    ("The broader test is whether the tool can serve solopreneurs.", False),
    ("The tool can schedule appointments.", True),
    ("Our product can book clients automatically.", True),
    ("It depends on whether the product will scale.", False),
]
for text, expected in cases:
    got = bool(flagged(text))
    print(("OK  " if got == expected else "FAIL"), got, "|", text)
