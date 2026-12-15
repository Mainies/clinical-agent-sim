"""Measure native HAPI search behaviour on disposable synthetic R4 charts.

Run with Python 3.11+ after scripts/fetch_hapi_server.py. No running server,
dataset, model or application credentials are used. See docs/GB10_RETRIEVAL.md.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


WAR = Path(__file__).resolve().parents[1] / ".runtime/hapi-server/9.0.0-1/main.war"
JRE = "eclipse-temurin:21-jre"
JRE_PIN = WAR.with_name("study1-java.image")
START = datetime.fromisoformat("2026-12-15T06:00:00+11:00")
UCUM = "http://unitsofmeasure.org"
MED = "https://example.org/study1/med"
GRID = [(32, 4, "early"), (120, 4, "early"), (32, 24, "early"), (120, 24, "early"),
        (120, 81, "early"), (120, 81, "late"), (120, 81, "none")]


def stamp(minute):
    return (START + timedelta(minutes=minute)).isoformat()


TEMP = [("code", "http://loinc.org|8310-5")]
BOUNDS = [("date", "ge" + stamp(0)), ("date", "lt" + stamp(90))]
THRESHOLD = [("value-quantity", f"ge38|{UCUM}|Cel")]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _java_env():
    return {k: os.environ[k] for k in ("PATH", "JAVA_HOME", "LANG") if k in os.environ}


def _host_java():
    try:
        result = subprocess.run(["java", "-version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=_java_env(), text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    version = re.search(r'\bversion "(\d+)', result.stdout)
    return result.returncode == 0 and version is not None and int(version[1]) >= 17


def _java_image(*, setup=False):
    """Only setup can pull. Study runs always use the pinned local image ID."""
    if _host_java():
        return None
    if not sys.platform.startswith("linux"):
        raise RuntimeError("Install Java 17 or newer to run the disposable FHIR server.")
    image = JRE_PIN.read_text().strip() if JRE_PIN.is_file() else None
    if image is not None and not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise RuntimeError(f"Invalid local Java image ID in {JRE_PIN}")
    if setup:
        inspect = ["docker", "image", "inspect", "--format", "{{.Id}}"]
        local = subprocess.run([*inspect, image or JRE], text=True, capture_output=True)
        if local.returncode != 0:
            subprocess.run(["docker", "pull", JRE], check=True)
            image = subprocess.check_output([*inspect, JRE], text=True).strip()
        else:
            image = local.stdout.strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
            raise RuntimeError("Docker did not return a valid Java image ID.")
        JRE_PIN.parent.mkdir(parents=True, exist_ok=True)
        JRE_PIN.write_text(image + "\n")
    if not image:
        raise RuntimeError("Install Java 17+ or run the GB10 retrieval setup to pin a Java image.")
    return image


def prepare_java():
    """Select host Java 17+ or prepare a Linux Docker fallback without sudo."""
    image = _java_image(setup=True)
    print("HAPI runtime:", image or "host Java 17+")


def _published_port(cidfile):
    cid = cidfile.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", cid):
        raise RuntimeError("Invalid disposable HAPI container ID")
    address = subprocess.check_output(["docker", "port", cid, "8080/tcp"], text=True, timeout=10).strip()
    match = re.fullmatch(r"127\.0\.0\.1:([1-9][0-9]{0,4})", address)
    if not match or int(match[1]) > 65535:
        raise RuntimeError("Expected one loopback-only Docker port for disposable HAPI")
    return match[1]


@contextmanager
def disposable_server():
    """Only connect to the ephemeral port belonging to our own child."""
    if not WAR.is_file():
        raise RuntimeError("Missing local HAPI WAR. Run python3 scripts/fetch_hapi_server.py first.")
    with tempfile.TemporaryDirectory(prefix="study1-") as work:
        log = Path(work) / "startup.log"
        image = _java_image()
        cidfile = Path(work) / "container.id"
        java = ["java"]
        war = str(WAR)
        env = _java_env()
        address, port = "127.0.0.1", "0"
        if image:
            # Host account IDs can exceed Docker's subordinate UID/GID range.
            # The launcher uses umask 077, so make only a private copy of the
            # public WAR readable to the container. Never chmod the original.
            mount = WAR
            if not WAR.stat().st_mode & 0o004:
                mount = Path(work) / "main.war"
                shutil.copyfile(WAR, mount)
                mount.chmod(0o444)
            war = "/main.war"
            address, port = "0.0.0.0", "8080"
            java = ["docker", "run", "--rm", "--pull", "never", "--network", "bridge",
                    "--publish", "127.0.0.1::8080", "--cidfile", str(cidfile),
                    "--name", "clinical-agent-hapi-" + Path(work).name,
                    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--workdir", "/tmp", "-v", f"{mount}:{war}:ro", "--entrypoint", "java", image]
            env = None  # Use the host Docker CLI configuration without forwarding it to Java.
        cmd = [*java, "-Xms256m", "-Xmx1536m", "-jar", war,
               f"--server.address={address}", f"--server.port={port}",
               "--spring.datasource.url=jdbc:h2:mem:study1",
               "--spring.jpa.properties.hibernate.search.enabled=false",
               "--hapi.fhir.fhir_version=R4", "--spring.output.ansi.enabled=never"]
        with log.open("wb") as output:
            child = subprocess.Popen(cmd, cwd=work, stdout=output, stderr=subprocess.STDOUT, env=env)
        try:
            deadline = time.monotonic() + 120
            while child.poll() is None and time.monotonic() < deadline:
                match = re.search(r"Tomcat started on port (\d+)\b", log.read_text(errors="replace"))
                if match:
                    published = _published_port(cidfile) if image else match[1]
                    yield Server(f"http://127.0.0.1:{published}/fhir", child)
                    return
                time.sleep(0.5)
            raise RuntimeError("Disposable HAPI startup failed. " + log.read_text(errors="replace")[-1200:])
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            # Killing the attached Docker client alone may leave Java running.
            if image and cidfile.is_file():
                cid = cidfile.read_text().strip()
                if re.fullmatch(r"[0-9a-f]{64}", cid):
                    subprocess.run(["docker", "rm", "-f", cid], capture_output=True, timeout=30)


class Server:
    def __init__(self, base, child):
        self.base, self.child = base, child
        self.http = build_opener(NoRedirect, ProxyHandler({}))

    def request(self, url, bundle=None):
        if self.child.poll() is not None:
            raise RuntimeError("Disposable HAPI process exited")
        if url != self.base and not url.startswith((self.base + "?", self.base + "/")):
            raise RuntimeError("Continuation left the disposable FHIR base")
        request = Request(url, json.dumps(bundle).encode() if bundle else None, {
            "Content-Type": "application/fhir+json", "Accept": "application/fhir+json",
            "Prefer": "handling=strict",
        })
        with self.http.open(request, timeout=45) as response:
            return json.load(response)

    def publish(self, records):
        entries = [{"resource": r, "request": {"method": "PUT", "url": r["resourceType"] + "/" + r["id"]}}
                   for r in records]
        result = self.request(self.base, dict(resourceType="Bundle", type="transaction", entry=entries))
        if result.get("type") != "transaction-response" or len(result["entry"]) != len(entries) or any(
                not row["response"]["status"].startswith("20") for row in result["entry"]):
            raise RuntimeError("Incomplete synthetic fixture publication")

    def search(self, patient, params, resource="Observation", limit=10):
        query = urlencode([("patient", patient), ("_count", limit), *params])
        url = f"{self.base}/{resource}?{query}"
        pages, seen = [], set()
        while url:
            if url in seen or len(pages) >= 150:
                raise RuntimeError("Cyclic or excessive pagination")
            seen.add(url)
            start = time.perf_counter()
            bundle = self.request(url)
            elapsed = round(1000 * (time.perf_counter() - start), 2)
            if bundle.get("type") != "searchset":
                raise RuntimeError("Expected searchset")
            rows = [e["resource"] for e in bundle.get("entry", [])]
            if len(rows) > limit or any(r.get("resourceType") != resource or
                    r.get("subject", {}).get("reference") != "Patient/" + patient for r in rows):
                raise RuntimeError("Unexpected search row or page size")
            pages.append({"ids": [r["id"] for r in rows], "total": bundle.get("total"), "ms": elapsed})
            links = [link["url"] for link in bundle.get("link", []) if link["relation"] == "next"]
            if len(links) > 1:
                raise RuntimeError("Multiple next links")
            url = links[0] if links else None
        return pages


def concept(code, system="http://loinc.org"):
    return {"coding": [{"system": system, "code": code}]}


def fixture(patient, total, count, hit=None):
    """Clock minutes 0..count-1, two boundary controls, unrelated heart rates."""
    subject = {"reference": "Patient/" + patient}
    records = [dict(resourceType="Patient", id=patient)]

    def add(tag, minute, code, value, unit):
        records.append(dict(resourceType="Observation", id=f"{patient}-{tag}", subject=subject,
                            status="final", effectiveDateTime=stamp(minute), code=concept(code),
                            valueQuantity=dict(value=value, system=UCUM, code=unit)))

    for i in range(count):
        add(f"t{i}", i, "8310-5", 38.5 if i == hit else 37.1, "Cel")
    add("before", -1, "8310-5", 37.1, "Cel")
    add("end", 90, "8310-5", 37.1, "Cel")
    for i in range(total - count - 2):
        add(f"hr{i}", i, "8867-4", 80, "/min")
    return records


def challenges(patient):
    records = fixture(patient, 32, 23)
    observations = records[1:]
    observations[10]["effectiveDateTime"] = (START + timedelta(minutes=9)).astimezone(timezone.utc).isoformat()
    for record, value in zip(observations, (37.9, 37.99, 38, 38.1, 39, 38.2, 102.2, 39)):
        record["valueQuantity"]["value"] = value
    observations[4]["status"] = "preliminary"
    observations[5]["valueQuantity"]["comparator"] = "<"
    observations[6]["valueQuantity"]["code"] = "[degF]"
    observations[7]["status"] = "amended"
    records.append(dict(resourceType="Medication", id=patient + "-drug", code=concept("a", MED)))
    for i in range(5):
        row = dict(resourceType="MedicationAdministration", id=f"{patient}-m{i}",
                   subject={"reference": "Patient/" + patient}, effectiveDateTime=stamp(i),
                   status="not-done" if i == 1 else "completed")
        if i == 4:
            row["medicationReference"] = {"reference": "Medication/" + patient + "-drug"}
        else:
            row["medicationCodeableConcept"] = concept("b" if i == 2 else "a", MED)
        records.append(row)
    return records


def prefix_cost(pages, target):
    """Counterfactual first-hit prefix on the fully validated, uniquely timed grid."""
    rows = 0
    for index, page in enumerate(pages, 1):
        rows += len(page["ids"])
        if target is not None and target in page["ids"]:
            return index, rows
    return len(pages), rows


def audit(server):
    metadata = server.request(server.base + "/metadata")
    if metadata.get("fhirVersion") != "4.0.1" or metadata["software"]["name"] != "HAPI FHIR Server":
        raise RuntimeError("Expected the local HAPI R4 build")
    checks = []
    report = {"schema": 1, "software": metadata["software"], "fhir": metadata["fhirVersion"],
              "database": "in-memory H2", "checks": checks}

    def publish(records):
        random.Random(1701).shuffle(records)
        server.publish(records)

    def check(name, params, expected, *, resource="Observation", order=None, total=None, limit=10):
        row = dict(name=name, patient=patient, resource=resource, params=params, limit=limit)
        checks.append(row)
        try:
            pages = server.search(patient, params, resource, limit)
        except HTTPError as error:
            if error.code not in (400, 422):
                raise
            row.update(ok=False, rejection=error.code)
            return []
        ids = [i for page in pages for i in page["ids"]]
        expected_ids = [f"{patient}-{tag}" for tag in expected]
        ok = sorted(ids) == sorted(expected_ids)
        if ok and order:
            ok = [order(i) for i in ids] == [order(i) for i in expected_ids]
        if total is not None:
            ok &= pages[0]["total"] == total
        row.update(ok=ok, pages=pages, elapsed_ms=round(sum(page["ms"] for page in pages), 2))
        if not ok:
            row.update(expected=expected_ids, expected_total=total)
        return pages

    ascending = BOUNDS + [("_sort", "date")]
    for number, (volume, n, position) in enumerate(GRID):
        patient = f"grid{number}"
        hit = {"early": 1, "late": n - 1, "none": None}[position]
        publish(fixture(patient, volume, n, hit))
        targets = [] if hit is None else [f"t{hit}"]
        window = [f"t{i}" for i in range(n)]
        for strategy, params, expected in [
                ("upper-desc", [BOUNDS[1], ("_sort", "-date")], window[::-1] + ["before"]),
                ("bounded-asc", ascending, window), ("quantity", ascending + THRESHOLD, targets)]:
            pages = check(f"{volume}/{n}/{position} {strategy}", TEMP + params, expected, order=str)
            if checks[-1]["ok"]:
                target = None if strategy == "upper-desc" or not targets else f"{patient}-t{hit}"
                calls, rows = prefix_cost(pages, target)
                checks[-1].update(prefix_pages=calls, prefix_rows=rows)

    patient = "challenge"
    publish(challenges(patient))
    window = [f"t{i}" for i in range(23)]

    def time_key(identifier):
        minute = int(identifier.split("-t")[1])
        return 9 if minute == 10 else minute

    for direction in ("date", "date,_id", "-date"):
        for size in (5, 10):
            check(f"tie {direction} size {size}", TEMP + BOUNDS + [("_sort", direction)],
                  window[::-1] if direction.startswith("-") else window, order=time_key, limit=size)
    check("strict lower, inclusive upper", TEMP + [("date", "gt" + stamp(9)), ("date", "le" + stamp(12))],
          ["t11", "t12"])
    check("accurate total", TEMP + BOUNDS + [("_total", "accurate")], window, total=23)
    check("count only", TEMP + BOUNDS + [("_summary", "count")], [], total=23)
    check("numeric matches incl <38.2", TEMP + ascending + THRESHOLD + [("status", "final,amended,corrected")],
          ["t2", "t3", "t5", "t7"], order=str)
    admin = "MedicationAdministration"
    for key, expected in [("code", ["m0", "m3"]), ("medication.code", ["m4"])]:
        check("completed " + key, [(key, MED + "|a"), ("status", "completed")], expected, resource=admin)
    check("administration time", [("effective-time", "ge" + stamp(1)), ("effective-time", "lt" + stamp(4)),
                                  ("_sort", "effective-time")], ["m1", "m2", "m3"], resource=admin, order=str)

    patient = "precision"
    records = fixture(patient, 5, 3)
    records[2].pop("effectiveDateTime")
    records[3]["effectiveDateTime"] = START.date().isoformat()
    publish(records)
    check("missing event time", TEMP + [("date:missing", "true")], ["t1"])
    check("window includes day-only", TEMP + BOUNDS, ["t0", "t2"])
    return report


def summary(report):
    yield f"HAPI {report['software']['version']} / FHIR {report['fhir']} / {report['database']}"
    yield "Synthetic queries                  Prefix pages/rows    Full pages    Full HTTP ms"
    for row in report["checks"]:
        if row["ok"]:
            prefix = f"{row['prefix_pages']}/{row['prefix_rows']}" if "prefix_rows" in row else "-"
            yield f"{row['name']:<35} {prefix:>12} {len(row['pages']):>14} {row['elapsed_ms']:>15.2f}"
        else:
            yield f"{row['name']:<35} HTTP {row['rejection']}" if "rejection" in row else f"{row['name']} MISMATCH"
    yield "Prefixes simulate fixed search plans. Timings include all pages. Matches can include ambiguous values."
    yield f"{sum(row['ok'] for row in report['checks'])}/{len(report['checks'])} local behaviour checks matched."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print per-query parameters, IDs, totals and timings")
    args = parser.parse_args()
    try:
        with disposable_server() as server:
            report = audit(server)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Probe unavailable. {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else "\n".join(summary(report)))
    return 0 if all(row["ok"] for row in report["checks"]) else 1


if __name__ == "__main__":
    sys.exit(main())
