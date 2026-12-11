"""Apply benchmark-specific coding repairs to a separate AU Core assessment copy.

No identity substitution, numeric conversion, profile declaration or task input.
The inverse ledger reconstructs the parsed source.
"""

from copy import deepcopy

UCUM = "http://unitsofmeasure.org"
LOINC = "http://loinc.org"
CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"
EXACT_UNITS = frozenset(
    {
        "mg/dL",
        "g/dL",
        "g/L",
        "mg/L",
        "mmol/L",
        "mol/L",
        "umol/L",
        "ng/mL",
        "pg/mL",
        "mmol/mol",
        "mm[Hg]",
        "Cel",
        "/min",
        "kg",
        "cm",
        "kg/m2",
    }
)


LOCAL = "https://example.org/fhir/CodeSystem/medagentbench-local"


def repairs(record):
    if record["resourceType"] != "Observation":
        return
    q = record.get("valueQuantity", {})
    unit = q.get("unit")
    if unit in EXACT_UNITS and "system" not in q and "code" not in q:
        yield "exact_ucum", ["valueQuantity", "system"], UCUM
        yield "exact_ucum", ["valueQuantity", "code"], unit

    # Restrict corrections to the observed release signature. Other records
    # retain source coding until a separate mapping has been reviewed.
    concept = record.get("code", {})
    token = concept.get("text")
    if token not in ("MG", "GLU", "HEARTRATE") or concept.get("coding") != [
        {"system": LOINC, "code": token, "display": token}
    ]:
        return
    yield "local_namespace", ["code", "coding", 0, "system"], LOCAL
    lab = {"system": CATEGORY, "code": "laboratory", "display": "Laboratory"}
    if (
        token == "HEARTRATE"
        and record.get("category") == [{"coding": [lab]}]
        and q.get("system") == UCUM
        and q.get("unit") == q.get("code") == "bpm"
    ):
        yield "heart_rate", ["code", "coding", 1], {"system": LOINC, "code": "8867-4"}
        # AU Core 2.0.0 Observation.code.coding:snomedHeartRateCode
        yield (
            "heart_rate",
            ["code", "coding", 2],
            {"system": "http://snomed.info/sct", "code": "364075005"},
        )
        yield "heart_rate", ["category", 0, "coding", 0, "code"], "vital-signs"
        yield "heart_rate", ["category", 0, "coding", 0, "display"], "Vital Signs"
        yield "heart_rate", ["valueQuantity", "code"], "/min"


def adapt(bundle):
    mapped = deepcopy(bundle)
    ledger = []
    for index, entry in enumerate(mapped["entry"]):
        record = entry["resource"]
        for rule, path, value in list(repairs(record)):
            parent = record
            for key in path[:-1]:
                parent = parent[key]
            key = path[-1]
            previous = {}
            if isinstance(parent, list) and key == len(parent):
                parent.append(value)
            else:
                if key in parent:
                    previous["before"] = parent[key]
                parent[key] = value
            ledger.append(
                {
                    **previous,
                    "index": index,
                    "reference": record["resourceType"] + "/" + record["id"],
                    "rule": rule,
                    "path": path,
                    "value": value,
                }
            )
    restored = deepcopy(mapped)
    for change in reversed(ledger):
        parent = restored["entry"][change["index"]]["resource"]
        for key in change["path"][:-1]:
            parent = parent[key]
        key = change["path"][-1]
        if parent[key] != change["value"]:
            raise ValueError("Mapping ledger differs from derived data")
        if "before" in change:
            parent[key] = change["before"]
        else:
            parent.pop(key)
    if restored != bundle:
        raise ValueError("Mapping failed the source preservation check")
    return mapped, ledger
