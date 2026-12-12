"""Fetch official, MIT-licensed BGE-large ONNX files without inference services."""

import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
repository = "BAAI/bge-large-en-v1.5"
revision = "d4aa6901d3a41ba39fb536a557fa166f842b0e09"
with urllib.request.urlopen(
    f"https://huggingface.co/api/models/{repository}/revision/{revision}?blobs=true"
) as response:
    metadata = json.load(response)
if metadata["sha"] != revision:
    raise RuntimeError("Unexpected model revision")
if metadata["cardData"]["license"] != "mit":
    raise RuntimeError("Unexpected model license")
selected = ["onnx/model.onnx", "tokenizer.json", "config.json", "README.md"]
files = []
for name in selected:
    given = next(f for f in metadata["siblings"] if f["rfilename"] == name)
    destination = root / Path(name).name
    expected = given.get("lfs", {}).get("sha256")
    if not destination.exists():
        start = time.perf_counter()
        with (
            urllib.request.urlopen(
                f"https://huggingface.co/{repository}/resolve/{revision}/{name}", timeout=120
            ) as response,
            destination.with_suffix(destination.suffix + ".partial").open("wb") as output,
        ):
            while chunk := response.read(1 << 20):
                output.write(chunk)
        destination.with_suffix(destination.suffix + ".partial").replace(destination)
        sys.stdout.write(f"{name}: downloaded in {time.perf_counter() - start:.1f}s\n")
        sys.stdout.flush()
    with destination.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected is not None and actual != expected:
        raise RuntimeError("Model checksum mismatch")
    if destination.stat().st_size != given["size"]:
        raise RuntimeError("Model size mismatch")
    files.append(
        {
            "path": name,
            "local_name": destination.name,
            "bytes": destination.stat().st_size,
            "sha256": actual,
        }
    )
manifest = {
    "repository": repository,
    "revision": revision,
    "license": "MIT",
    "provider": "CPUExecutionProvider",
    "pooling": "cls",
    "dimensions": 1024,
    "max_tokens": 512,
    "query_prefix": "Represent this sentence for searching relevant passages: ",
    "files": files,
}
(root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
sys.stdout.write(json.dumps(manifest) + "\n")
sys.stdout.flush()
