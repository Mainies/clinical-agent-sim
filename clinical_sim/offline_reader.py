"""Render a self-contained private review file without network dependencies."""
import json
from pathlib import Path

STATIC = Path(__file__).parent / "static"


def html(suites, script="benchmark_reader.js"):
    data = json.dumps(suites, ensure_ascii=True, separators=(',', ':')).replace('<', r'\u003c')
    template = (STATIC / 'benchmark_reader.html').read_text()
    return (template.replace('/*LICENSE*/', '/*'+(STATIC / 'markdown-it.LICENSE').read_text()+'*/')
            .replace('/*MARKDOWN*/', (STATIC / 'markdown-it.min.js').read_text())
            .replace('/*READER*/', (STATIC / script).read_text() + '\n' + (STATIC / 'review_notes.js').read_text())
            .replace('/*DATA*/', data))
