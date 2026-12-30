"""Fetch optional media from the official site, checking each file before writing."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='check local files only')
    args = parser.parse_args()
    assets = json.loads((ROOT/'media.json').read_text())
    for name, expected in assets.items():
        dest = ROOT/name
        if ROOT not in dest.resolve().parents or dest.is_symlink():
            raise ValueError(name)
        if dest.exists() or args.check:
            data = dest.read_bytes()
        else:
            if name.startswith("website/www/"):
                url = 'https://longevityswarm.com/' + name.removeprefix('website/www/')
            elif name == 'service/foundation/chatgpt.png':
                url = 'https://mcp.longevityswarm.com/chatgpt.png'
            else:
                raise ValueError(name)
            with urlopen(url, timeout=40) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Media differs from the release: '+name)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as target:
                target.write(data)
    print(f"Checked {len(assets)} media files")


if __name__ == '__main__':
    main()
