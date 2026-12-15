"""Package only the source needed for local MIMIC preparation and scripted review."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
MODULES = """
__init__ agent api_smoke app benchmark_reader capabilities chart_operations clinical_time clinical_views consolidate convert events
evidence fhir_access followup gemma_output graph_runner harness mcp_client mcp_server
mimic mimic_extract mimic_quality mimic_pipeline mimic_smoke navigation navigation_script offline_reader provenance rendering review_access
snapshot speech task_skills trace_review observation_search view_access view_eval working_memory
""".split()
FILES = """
requirements.lock.txt requirements-mimic.txt config/compact.json config/focused.json
config/shared-views.json config/mimic/infection-v1.json tests/test_mimic_pipeline.py tests/test_clinical_time.py tests/test_mimic_quality.py tests/test_benchmark_reader.py
scripts/fetch_validator.py scripts/fetch_hapi_server.py scripts/ValidateR4.java
scripts/run_fhir_server.sh clinical_sim/static/app.js clinical_sim/static/index.html
clinical_sim/static/markdown-it.LICENSE clinical_sim/static/markdown-it.min.js
clinical_sim/static/review_notes.js clinical_sim/static/benchmark_reader.html clinical_sim/static/benchmark_reader.js docs/BENCHMARK_READER.md
clinical_sim/static/series.js clinical_sim/static/style.css clinical_sim/static/voice.js docs/MIMIC_PIPELINE.md docs/CLINICAL_DATA_CONTRACT.md
""".split()


def package(destination):
    design = 'config/evals/v2/design.json'
    tasks = json.loads((ROOT / design).read_text())
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(destination, 'x', ZIP_DEFLATED) as archive:
        for name in FILES + [f'clinical_sim/{module}.py' for module in MODULES]:
            archive.write(ROOT / name, name)
        prompts = {k: tasks[k] for k in ('presentation', 'medication_administration')}
        archive.writestr(design, json.dumps(prompts, indent=2))
        archive.writestr('README.md', 'See [local setup and usage](docs/MIMIC_PIPELINE.md).\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    package(parser.parse_args().destination)
