import sys, inspect
sys.path.insert(0, r"C:/Users/Admin/.zcode/workspace/cb7f0627-27b1-4fe1-aa5f-176bb65a9f82/keyassort-oss/src")
import keyassort.content_authoring as m
print("file:", m.__file__)
src = inspect.getsource(m.AuthoringPipeline.self_check)
print("has fallback:", '"truncated" not in str(exc)' in src)
print("has phases:", "selfCheckPhases" in src)
