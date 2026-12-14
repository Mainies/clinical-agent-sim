"""Compare AU Core actor declarations with HAPI metadata and the scoped chart client."""

import argparse
import hashlib
import json
import tarfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from clinical_sim.fhir_access import SEARCH_PARAMS, get_json
from scripts.fetch_au_core import PACKAGES, verify_packages

VERSION = "2.0.0"
EXT = "http://hl7.org/fhir/StructureDefinition/capabilitystatement-"


def expectation(item):
    return next(
        (
            e["valueCode"]
            for e in item.get("extension", [])
            if e["url"] == EXT + "expectation"
        ),
        "unspecified",
    )


def combinations(resource, names):
    for ext in resource.get("extension", []):
        if ext["url"] == EXT + "search-parameter-combination":
            fields = {
                key: [e["valueString"] for e in ext["extension"] if e["url"] == key]
                for key in ("required", "optional")
            }
            yield dict(
                expectation=expectation(ext),
                **fields,
                missing_names=sorted(set(fields["required"]) - names),
            )


def actor_definitions(directory):
    packages = verify_packages(directory)
    core = next(
        path for path in packages if path.name == f"hl7.fhir.au.core#{VERSION}.tgz"
    )
    with tarfile.open(core) as archive:
        for role in ("requester", "responder"):
            name = f"package/CapabilityStatement-au-core-{role}.json"
            statement = json.load(archive.extractfile(name))
            if statement["version"] != VERSION:
                raise ValueError("Unexpected AU Core actor version")
            yield role, statement


def server_resources(metadata):
    if (
        metadata.get("resourceType") != "CapabilityStatement"
        or metadata.get("fhirVersion") != "4.0.1"
    ):
        raise ValueError("Expected an R4 CapabilityStatement")
    servers = [part for part in metadata.get("rest", []) if part["mode"] == "server"]
    if len(servers) != 1:
        raise ValueError("Expected one REST server declaration")
    server = servers[0]
    common = {param["name"] for param in server.get("searchParam", [])}
    return {item["type"]: item for item in server.get("resource", [])}, common


def compare(role, statement, metadata):
    """Match names only. Preserve actor expectations and combinations for review."""
    resources, common = server_resources(metadata)
    rows = []
    for expected in statement["rest"][0]["resource"]:
        kind = expected["type"]
        actual = resources.get(kind, {})
        if role == "requester":
            # The scoped client can read allowlisted IDs even for types without search.
            names = SEARCH_PARAMS.get(kind, set())
            interactions = {"read"}
            if names:
                interactions.add("search-type")
            scope = ("_id" if kind == "Patient" else "patient") if names else None
        else:
            names = (
                common | {p["name"] for p in actual.get("searchParam", [])}
                if actual
                else set()
            )
            interactions = {i["code"] for i in actual.get("interaction", [])}
            scope = None
        params = expected.get("searchParam", [])
        required = {p["name"] for p in params if expectation(p) == "SHALL"}
        actions = {
            i["code"]
            for i in expected.get("interaction", [])
            if expectation(i) == "SHALL"
        }
        profiles = [expected.get("profile"), *expected.get("supportedProfile", [])]
        advertised = [actual.get("profile"), *actual.get("supportedProfile", [])]
        rows.append(
            {
                "resource": kind,
                "resource_expectation": expectation(expected),
                "scope_filter": scope,
                "access": (
                    f"scoped read, search by {scope}" if scope else "scoped read only"
                )
                if role == "requester"
                else ("advertised" if actual else "absent"),
                "missing_shall_interactions": sorted(actions - interactions),
                "missing_shall_search_names": sorted(required - names),
                "search": {
                    p["name"]: {
                        "expectation": expectation(p),
                        "present": p["name"] in names,
                    }
                    for p in params
                },
                "combinations_to_test": list(combinations(expected, names)),
                "expected_profiles": [p for p in profiles if p],
                "server_advertised_profiles": [p for p in advertised if p]
                if role == "responder"
                else None,
            }
        )
    return rows


def probe_queries(statement):
    """Exercise patient-filtered SHALL combinations using a fresh nonexistent ID."""
    patient = uuid4().hex
    yield "Patient", {"identifier": patient}
    values = {
        "patient": "Patient/" + patient,
        "date": "ge2000-01-01",
        "code": "1234",
        "clinical-status": "active",
        "category": "laboratory",
        "status": "active",
    }
    for resource in statement["rest"][0]["resource"]:
        kind = resource["type"]
        for combo in combinations(resource, set()):
            keys = combo["required"]
            if combo["expectation"] != "SHALL" or "patient" not in keys:
                continue
            query = {key: values[key] for key in keys}
            if kind == "Immunization":
                query["status"] = "completed"
            if kind == "Condition" and "category" in query:
                query["category"] = "encounter-diagnosis"
            yield kind, query


def read_server(base, statement):
    parsed = urlsplit(base)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1"}
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Use a loopback FHIR base or supply saved metadata")
    base = base.rstrip("/")
    status, metadata = get_json(base + "/metadata")
    if status != 200:
        raise RuntimeError(f"Metadata request returned HTTP {status}")
    server_resources(metadata)
    probes = []
    for kind, query in probe_queries(statement):
        url = f"{base}/{kind}?" + urlencode(dict(query, _count=1))
        status, result = get_json(url)
        empty = (
            status == 200
            and result.get("resourceType") == "Bundle"
            and result.get("type") == "searchset"
            and result.get("total", 0) == 0
            and not result.get("entry")
            and not any(
                link.get("relation") == "next" for link in result.get("link", [])
            )
        )
        probes.append(
            {
                "resource": kind,
                "parameters": sorted(query),
                "http_status": status,
                "returned_empty_searchset": empty,
            }
        )
    return metadata, probes


def declarations(metadata, canonical):
    matches = []
    for url in metadata.get("instantiates", []):
        base, _, version = url.partition("|")
        if base == canonical:
            status = (
                "exact"
                if version == VERSION
                else "other version"
                if version
                else "unversioned"
            )
            matches.append({"url": url, "status": status})
    return matches


def markdown(report):
    probes = report["probe"]
    probe_summary = "Offline review. No live probes ran."
    if probes:
        empty = sum(row["returned_empty_searchset"] for row in probes)
        probe_summary = (
            f"{empty}/{len(probes)} queries with a random identifier or patient "
            "reference returned an empty search set. Positive matches and filter semantics need separate tests."
        )
    lines = [
        "# AU Core 2.0.0 interaction inventory",
        "",
        "Requester compares the scoped assistant gateway. Responder compares server metadata.",
        (
            "Each row lists missing SHALL names conditional on supporting that resource. "
            "A dash means no missing names. Query combinations, modifiers, returned content, "
            "terminology and actor obligations require further testing."
        ),
        "",
        "AU Core Responder declarations — "
        + (
            ", ".join(
                f"{d['url']} ({d['status']})" for d in report["responder_declarations"]
            )
            or "none"
        )
        + ".",
        probe_summary,
        "",
    ]
    for role, rows in report["actors"].items():
        lines.extend(
            [
                f"## {role.title()}",
                "",
                "| Resource | Expectation | Access | Missing interactions | Missing search names |",
                "|---|---|---|---|---|",
            ]
        )
        for row in rows:
            missing = [
                ", ".join(row[key]) or "—"
                for key in ("missing_shall_interactions", "missing_shall_search_names")
            ]
            lines.append(
                "| "
                + " | ".join(
                    [
                        row["resource"],
                        row["resource_expectation"],
                        row["access"],
                        *missing,
                    ]
                )
                + " |"
            )
        required = [
            (row["resource"], combo)
            for row in rows
            for combo in row["combinations_to_test"]
            if combo["expectation"] == "SHALL"
        ]
        lines.extend(
            [
                "",
                "### Required combinations for supported resources",
                "",
                "| Resource | Parameters | Missing names |",
                "|---|---|---|",
            ]
        )
        for kind, combo in required:
            lines.append(
                f"| {kind} | {', '.join(combo['required'])} | {', '.join(combo['missing_names']) or '—'} |"
            )
        lines.append("")
    if probes:
        lines.extend(
            [
                "## Live probes",
                "",
                "| Resource | Parameters | HTTP | Empty search set |",
                "|---|---|---|---|",
            ]
        )
        for probe in probes:
            lines.append(
                f"| {probe['resource']} | {', '.join(probe['parameters'])} | {probe['http_status']} | {probe['returned_empty_searchset']} |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base")
    source.add_argument("--metadata", type=Path)
    parser.add_argument("--packages", type=Path, default=PACKAGES)
    parser.add_argument(
        "--out", type=Path, required=True, help="Fresh report directory"
    )
    args = parser.parse_args()
    actors = dict(actor_definitions(args.packages))
    metadata, probe = (
        read_server(args.base, actors["responder"])
        if args.base
        else (json.loads(args.metadata.read_bytes()), None)
    )
    report = {
        "guide": "hl7.fhir.au.core#" + VERSION,
        "metadata_sha256": hashlib.sha256(
            json.dumps(metadata, sort_keys=True).encode()
        ).hexdigest(),
        "server_software": metadata.get("software", {}),
        "responder_declarations": declarations(metadata, actors["responder"]["url"]),
        "probe": probe,
        "actors": {
            role: compare(role, statement, metadata)
            for role, statement in actors.items()
        },
    }
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    (args.out / "capabilities.json").write_text(json.dumps(report, indent=2) + "\n")
    (args.out / "capabilities.md").write_text(markdown(report))
    print(args.out / "capabilities.md")


if __name__ == "__main__":
    main()
