"""Stage pinned public comparison material outside the EHR. Never import or run it."""
from hashlib import sha256
import json
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def main():
    folder = ROOT / 'data/benchmarks'
    for name, item in json.loads((ROOT / 'config/view_sources.json').read_text()).items():
        path = folder / name
        if path.exists():
            content = path.read_bytes()
        else:
            with urlopen(item['url'], timeout=60) as response:
                content = response.read()
        if sha256(content).hexdigest() != item['sha256']:
            raise ValueError(f'Unexpected content for {name}. Existing files left unchanged.')
        if not path.exists():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open('xb') as out:
                out.write(content)
        print('Verified', name)


if __name__ == '__main__':
    main()
