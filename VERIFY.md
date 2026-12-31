# Which source is running?

You can check three pieces of evidence separately. GitHub identifies a specific revision. The two services report hashes of the files they read. Seven public resources can also be compared byte for byte without trusting those reports.

## Check without installing the Swarm

Open the [research service report](https://mcp.longevityswarm.com/version) and the [website report](https://longevityswarm.com/version). Check each hash against [RELEASE.json](RELEASE.json). The expected commit is the release revision unless the component lists a specific `source_commit`. For example, a website update can leave the research service running its previous revision. The verifier checks that the entire component directory is identical at both revisions and that the live report names the exact expected commit.

For an independent calculation, use a full Git clone of this repository, check out the reviewed revision and run the following from the root. The verifier needs Git and Python 3.12. It uses no login or API key.

```sh
git rev-parse HEAD
python3 -B tools/verify.py
```

The command checks the local inventory and both live reports, then downloads the public protocol, starting credits, icon, homepage, security page, data model, stylesheet and landing script. It compares their actual bytes with your checkout. It also checks the live ChatGPT setup image against the digest in media.json, even if you have no local copy. Any disagreement exits with an error. A rollout can temporarily serve different releases. Investigate a persistent mismatch before relying on the result.

For local calculations alone use `python3 -B tools/verify.py --offline`. To reproduce the hashes yourself, read each component’s source-files.json in that component’s directory. For each relative path calculate SHA-256 of the raw file bytes in lowercase hexadecimal. Serialize the mapping of relative paths to digests as sorted, compact JSON with commas and colons, no spaces or final newline. Hash those bytes with SHA-256.

## Coverage

The inventory covers all tracked files in service/ and website/ except the inventory lists themselves, the website tests, its README, .dockerignore and two example settings files. The verifier reconstructs each list from Git and rejects missing or additional entries.

## Limits

The comparison establishes agreement with your checkout. It cannot certify a running process. A compromised server could report a different revision or serve expected files only to a reviewer. The checks do not inspect the host, runtime memory, extra files, settings, secrets, database, logs, installed dependencies, compiled binaries or other separately fetched media.

Render builds the two services separately from private deployment branches that add host settings and release metadata. The optional `render_commit` is the deployment repository revision supplied by [Render](https://render.com/docs/environment-variables). The public `commit` identifies this source distribution. They have separate histories. The hosting account can corroborate the deployment revision and build log. A public reader has no independent access to that account.
