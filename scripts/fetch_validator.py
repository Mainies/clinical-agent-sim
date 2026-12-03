"""Download the pinned official HAPI CLI jar used as the validator classpath."""
import hashlib
from pathlib import Path
import shutil
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1] / ".runtime" / "hapi"
SHA256 = "6b01d731840b53e374894c19c122f832e8c47a964c334708ffd417afca37ba6e"
URL = "https://github.com/hapifhir/hapi-fhir/releases/download/v9.0.0/hapi-fhir-9.0.0-cli.zip"


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    archive = ROOT / "hapi-fhir-9.0.0-cli.zip"
    if not archive.exists():
        partial = archive.with_suffix(".partial")
        with urllib.request.urlopen(URL, timeout=60) as response, partial.open("wb") as output:
            shutil.copyfileobj(response, output)
        partial.rename(archive)
    with archive.open("rb") as downloaded:
        if hashlib.file_digest(downloaded, "sha256").hexdigest() != SHA256:
            raise ValueError("Validator release digest mismatch")
    destination = ROOT / "9.0.0"
    destination.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        with zipped.open("hapi-fhir-cli.jar") as source, (destination / "hapi-fhir-cli.jar").open("wb") as output:
            shutil.copyfileobj(source, output)
    print("Verified and installed HAPI FHIR 9.0.0 validator jar locally.")


if __name__ == "__main__":
    main()
