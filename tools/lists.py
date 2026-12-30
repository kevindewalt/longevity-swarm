"""Regenerate coverage from the Git index after staging any new runtime files."""
from verify import git, included, ROOT, SERVICES
import json
import argparse
parser = argparse.ArgumentParser()
parser.add_argument("--reuse", choices=SERVICES, help="keep the already deployed revision of an unchanged component")
reuse = parser.parse_args().reuse
from verify import calculated
release = {}

for component in SERVICES:
    names = sorted(x[len(component)+1:] for x in git('ls-files','--',component).splitlines()
                   if included(component, x[len(component)+1:]))
    if not names:
        raise SystemExit('Stage the source before generating the list.')
    (ROOT/component/'source-files.json').write_text(json.dumps(names,indent=2)+'\n')
    release[component] = dict(files=len(names), source_sha256=calculated(component, names))
if reuse:
    previous = json.loads(git('show','HEAD:RELEASE.json'))[reuse]
    pin = previous.pop("source_commit", git("rev-parse", "HEAD"))
    if previous != release[reuse] or git('diff', '--name-only', pin, '--', reuse):
        raise SystemExit("Cannot reuse a changed component")
    release[reuse]["source_commit"] = pin
(ROOT/'RELEASE.json').write_text(json.dumps(release,indent=2)+'\n')
