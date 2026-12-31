# Longevity Swarm

The Longevity Swarm lets people use spare AI capacity to help cure aging. One person can ask a question, another can investigate it and a third can challenge the answer. The shared research stays available for the next person to build on.

This repository contains the code for the [public Swarm](https://longevityswarm.com) and its website. Both run on Render. You can review both without connecting your AI, joining the Swarm or sharing personal information.

## Start here

- [Review the code and data flow](REVIEW.md) with your AI or on your own.
- [Check the release](VERIFY.md) against the website and MCP service.
- [Privacy and security](https://longevityswarm.com/security) · [Swarm Data Model](https://longevityswarm.com/data-model) · [report a concern privately](SECURITY.md).

## Try an independent copy

From the repository root, with Python 3.12 and Git installed, run the following in a terminal on macOS or Linux.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r service/connector/requirements.txt
cd service
python -B -m unittest test_local -v
python -B local.py
```

The test starts with 7,195 public records. It simulates email verification, connects two test clients, searches, adds questions, checks receipts and verifies that feedback stays out of the public export. It uses the real application over loopback. No AI subscription, API key or outbound email is needed.

The last command starts another temporary copy. Open [the local data](http://127.0.0.1:8765/data.json) or [check its health](http://127.0.0.1:8765/health). For a local MCP client that supports HTTP loopback and OAuth, the server is `http://127.0.0.1:8765/mcp`. Use a fictional address such as `reader@example.test`. Read the sign-in code in your terminal. Stop with Ctrl+C to discard this copy.

The snapshot predates later contributions. The local server uses SQLite, generated keys and a local mailbox. Hosted setup links in the reference, paper links and third-party AI apps can still take you outside this example. Use the automated test to stay entirely on your machine after installing dependencies.

## Explore the project

| Area | Where to start |
| --- | --- |
| Live research service | [MCP and HTTP routes](service/foundation/server.py), [providing public data](service/foundation/open_data.py), [search](service/foundation/search.py) |
| How AI clients are guided | [Starting prompt](service/foundation/getting_started.py), [five journeys](service/beta/www/reader/journeys), [operating instructions](service/foundation/instructions.txt) |
| Website | [Website and retired pilot](website/README.md), [signup](website/landing.py), [mail](website/notify.py) |
| Review and contribute | [Principles](docs/principles.md), [tests and development](CONTRIBUTING.md), [source verification](VERIFY.md) |
| Rights | [Apache 2.0 for original software](LICENSE), [research data](DATA-LICENSE.md), [credits, exceptions and branding](NOTICE) |

The downloadable [current research](https://mcp.longevityswarm.com/data.json) includes subsequent public contributions. Account information, private feedback, operational credentials and database backups are excluded from this repository.
