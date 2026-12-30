# Working on the Swarm

Use a branch and a pull request. Describe the problem for a participant, the change, and how you checked it. Use fictional accounts and disposable storage. Leave live credentials, production data and personal configuration out of commits. Contributions of original code are under [Apache 2.0](LICENSE). Keep third-party notices and research credits intact.

## Test locally

Activate the environment in the [quick start](README.md). The full suite uses Node.js, OpenSSL, and Rust 1.95.0 with Cargo for the website’s older pilot. Run from the repository root. The optional media download makes requests to the public Swarm hosts and verifies each file against [media.json](media.json). Review the [media terms](NOTICE) first.

```sh
python -B tools/assets.py
python -B -m unittest discover -s tools
(cd service && python -B -m unittest test_local && python -B -m unittest discover -s foundation && python -B -m unittest discover -s connector)
(cd website/engine/rust-api && cargo build --release --locked --bin shrincs-api)
export SHRINCS_BIN="$PWD/website/engine/rust-api/target/release/shrincs-api"
(cd website && python -B -m unittest discover -s tests)
for suite in website/tests/*.js; do node "$suite" || exit 1; done
```

The tests use loopback servers, a simulated mail transport and a simulated GitHub provider. The optional assets are excluded from Git. The local research test works without downloading them.

## Prepare a release

Stage reviewed code first. Run `python -B tools/lists.py` to refresh both source inventories and RELEASE.json. For a website-only release, use `python -B tools/lists.py --reuse service` to retain the unchanged service revision. Inspect and commit the changes. Check a clean clone with `python -B tools/verify.py --offline`. A deployment uses the corresponding service directory plus its deployment metadata. Keep host settings outside this repository. Review [what the verifier covers](VERIFY.md) before requesting an independent check.

Research donations happen through the Swarm. See [data rights](DATA-LICENSE.md) and use [private reporting](SECURITY.md) for security issues.
