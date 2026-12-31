"""Compare a clean checkout with both live source reports. No package install."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"service": "https://mcp.longevityswarm.com", "website": "https://longevityswarm.com"}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def included(component, rel):
    if rel == "source-files.json":
        return False  # Measured indirectly by recomputing the whole list.
    if component == "website":
        return not (rel.startswith("tests/") or rel in {
            ".dockerignore", "README.md", "deployment.example.json"
        })
    return True


def calculated(component, paths):
    root = ROOT/component
    files = {}
    for path in paths:
        p = root/path
        if p.is_symlink() or root not in p.resolve().parents:
            raise ValueError(path)
        files[path] = sha256(p.read_bytes()).hexdigest()
    return sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def release_commit(component, head, pin):
    """An unchanged component may still run its last public release."""
    if pin is None:
        return head
    if not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{40}", pin):
        raise SystemExit("Invalid component revision for " + component)
    try:
        if git("rev-parse", pin + ":" + component) == git("rev-parse", head + ":" + component):
            return pin
    except subprocess.CalledProcessError:
        raise SystemExit("Missing release history. Use a full clone.")
    raise SystemExit("Different source at the pinned revision for " + component)


def check(row, component, commit, digest, count):
    expected = dict(schema=1, component=component, commit=commit, source_sha256=digest, files=count)
    for field, value in expected.items():
        if row.get(field) != value:
            raise SystemExit(f'{component} mismatch for {field}. Expected {value}, received {row.get(field)}')


def check_setup_image(origin):
    # Independent reviewers do not need to download the optional media first.
    url = origin + "/chatgpt.png"
    expected = json.loads((ROOT / "media.json").read_text())["service/foundation/chatgpt.png"]
    with urlopen(url, timeout=25) as response:
        if (response.geturl() != url or response.headers.get_content_type() != "image/png"
                or sha256(response.read()).hexdigest() != expected):
            raise SystemExit("Live setup image differs at " + url)
    print("  Matched ChatGPT setup image against media.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true', help='only compute local source hashes')
    args = parser.parse_args()
    commit = git('rev-parse', 'HEAD')
    if git('status', '--porcelain', '--untracked-files=all'):
        raise SystemExit('Use a clean checkout of the release.')
    print('Local commit', commit)
    release = json.loads((ROOT / "RELEASE.json").read_text())
    public = {
        "service": {"/credits-v1.json":"foundation/credits-v1.json",
                    "/swarm-protocol.txt":"foundation/swarm-protocol.txt",
                    "/swarm-icon.png":"foundation/swarm-icon.png"},
        "website": {"/":"www/index.html", "/security":"www/security.html",
                    "/data-model":"www/data-model.html", "/security.css":"www/security.css", "/landing.js":"www/landing.js"}
    }
    for component, origin in SERVICES.items():
        listed = json.loads((ROOT/component/'source-files.json').read_text())
        paths = sorted(x[len(component)+1:] for x in git('ls-files','--',component).splitlines()
                       if included(component, x[len(component)+1:]))
        if not paths or listed != paths:
            raise SystemExit('Incomplete source list for '+component)
        digest = calculated(component, paths)
        entry = release[component].copy()
        revision = release_commit(component, commit, entry.pop("source_commit", None))
        if entry != dict(files=len(paths),source_sha256=digest):
            raise SystemExit("Source differs from RELEASE.json for "+component)
        print(component, len(paths), digest, 'public revision', revision)
        if not args.offline:
            with urlopen(origin+'/version', timeout=20) as response:
                if response.geturl() != origin+'/version':
                    raise SystemExit('Unexpected redirect')
                report = json.load(response)
            check(report, component, revision, digest, len(paths))
            if component == "service":
                check_setup_image(origin)
            for url, file in public[component].items():
                with urlopen(origin+url, timeout=25) as response:
                    if response.geturl() != origin+url or response.read() != (ROOT/component/file).read_bytes():
                        raise SystemExit("Live bytes differ at "+origin+url)
            print('  Matched live source report.', 'Render revision:', report.get('render_commit','not supplied'))
    if not args.offline:
        print('Both reports match. A server can misreport its own code. See VERIFY.md.')


if __name__ == '__main__':
    main()
