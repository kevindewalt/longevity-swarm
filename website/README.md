# Website

The public site handles the film, early access, media, security plan and service monitoring. It also includes the older GitHub pilot. Current chat participation runs in the separate service directory.

For a local preview run `python3 -m http.server 8000 --bind 127.0.0.1 --directory www`. This static preview has no signup processing. Links to production and external sources are live. Keep personal information out of tests.

The gateway uses its own storage and pilot configuration. Use disposable storage and the simulated provider in the tests. Never copy a live installation into an example. The legacy engine carries its own MIT license.
