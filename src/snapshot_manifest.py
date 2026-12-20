"""Check the exact files in a locally published or public snapshot."""

from hashlib import sha256
from datetime import datetime
import json


def inventory(folder):
    return {path.name: sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.iterdir()) if path.is_file() and path.name != "manifest.json"}


def write_manifest(folder, published_at, *, kind):
    content = {"schema_version": 1, "kind": kind, "published_at_utc": published_at, "files": inventory(folder)}
    (folder / "manifest.json").write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def verify_manifest(folder, kind):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (manifest["schema_version"] != 1 or manifest["kind"] != kind or not manifest["files"]
            or manifest["files"] != inventory(folder)):
        raise ValueError("The dashboard snapshot does not match its file manifest.")
    if datetime.fromisoformat(manifest["published_at_utc"]).tzinfo is None:
        raise ValueError("The dashboard snapshot has no publication timezone.")
    return manifest
