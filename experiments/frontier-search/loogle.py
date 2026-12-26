"""The Mathlib type queries on the public Loogle, one request at a time.

Usage: python loogle.py WORK_DIR

It serves its own, newer Mathlib, and neither Physlib nor Frontier.
"""

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from common import load, save, say

URL = "https://loogle.lean-lang.org/json?"

work = Path(sys.argv[1])
results = []
for q in load(work / "queries.json"):
    if q["set"] != "type" or not q["loogle"]:
        continue
    request = urllib.request.Request(  # noqa: S310 (the scheme is fixed above)
        URL + urllib.parse.urlencode({"q": q["loogle"]}), headers={"User-Agent": "lean-search-eval"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            reply = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        reply = {"error": str(error)}
    names = [hit["name"] for hit in reply.get("hits", [])]
    target = q["answers"][0]
    rank = names.index(target) + 1 if target in names else None
    results.append({"target": target, "rank": rank, "count": reply.get("count")})
    say(target, "| rank", rank, "of", reply.get("count"), "|", str(reply.get("error", ""))[:80])
    time.sleep(1)
save(work / "loogle.json", results)
