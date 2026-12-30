"""Regenerate coverage from the Git index after staging any new runtime files."""
from verify import git, included, ROOT, SERVICES
import json
from verify import calculated
release = {}

for component in SERVICES:
    names = sorted(x[len(component)+1:] for x in git('ls-files','--',component).splitlines()
                   if included(component, x[len(component)+1:]))
    if not names:
        raise SystemExit('Stage the source before generating the list.')
    (ROOT/component/'source-files.json').write_text(json.dumps(names,indent=2)+'\n')
    release[component] = dict(files=len(names), source_sha256=calculated(component, names))
(ROOT/'RELEASE.json').write_text(json.dumps(release,indent=2)+'\n')
