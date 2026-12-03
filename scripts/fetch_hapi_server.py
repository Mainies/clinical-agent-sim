"""Fetch the Java WAR from a pinned official HAPI image without requiring Docker.

Only the application layer is downloaded. Its registry SHA-256 is verified and
only app/main.war is extracted; no container filesystem or startup scripts run.
"""
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / ".runtime" / "hapi-server" / "9.0.0-1"
IMAGE = "hapiproject/hapi"
MANIFEST = "sha256:7462b2c2a0576f4b5fd55848b61b00635bfefa1fd5cfdd787cab5f8f1aea8a43"
LAYER = "sha256:2c2a636f6f8d9d8033bfe9ca120d79ac68b86138e7a0ceacac2016e7d2f76b5a"


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    token_url = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{IMAGE}:pull"
    with urllib.request.urlopen(token_url, timeout=30) as response:
        token = json.load(response)["token"]

    def fetch(path):
        req = urllib.request.Request(f"https://registry-1.docker.io/v2/{IMAGE}/{path}",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.oci.image.manifest.v1+json"})
        return urllib.request.urlopen(req, timeout=60)

    with fetch(f"manifests/{MANIFEST}") as response:
        manifest_bytes = response.read()
    assert hashlib.sha256(manifest_bytes).hexdigest() == MANIFEST.split(":")[1]
    manifest = json.loads(manifest_bytes)
    assert LAYER in {layer["digest"] for layer in manifest["layers"]}
    archive = DEST / "application-layer.tar.gz"
    if not archive.exists():
        partial = archive.with_suffix(".partial")
        with fetch(f"blobs/{LAYER}") as response, partial.open("wb") as output:
            shutil.copyfileobj(response, output)
        partial.rename(archive)
    with archive.open("rb") as downloaded:
        digest = hashlib.file_digest(downloaded, "sha256").hexdigest()
    if digest != LAYER.split(":")[1]:
        raise ValueError("Downloaded layer digest mismatch")
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.getmember("app/main.war")
        if not member.isfile():
            raise ValueError("WAR must be a regular file")
        with tar.extractfile(member) as source, (DEST / "main.war").open("wb") as output:
            shutil.copyfileobj(source, output)
    with (DEST / "main.war").open("rb") as war:
        war_hash = hashlib.file_digest(war, "sha256").hexdigest()
    record = {"image": IMAGE, "release_tag": "v9.0.0-1", "manifest": MANIFEST,
              "application_layer": LAYER, "war_sha256": war_hash,
              "execution": "Java WAR on host; not container execution"}
    (DEST / "download-manifest.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
