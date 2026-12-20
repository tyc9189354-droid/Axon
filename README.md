# Axon

Local-first desktop AI studio with a modular multi-agent core and explicitly activated skills.

**Status:** specification and development governance only. No runnable application exists yet.

## Start here

- [Product specification v1.6](docs/spec.md) — authoritative requirements.
- [Agent collaboration rules](AGENTS.md) — responsibilities, handoffs and integration.
- [Architecture](docs/ARCHITECTURE.md) — target boundaries and dependencies.
- [Task board](docs/TASKS.md) — work queue, owners and acceptance criteria.
- [Decision records](docs/DECISIONS.md) — approved baseline and proposed changes.
- [Changelog](docs/CHANGELOG.md) — changes, not a release announcement.
- [CI plan](docs/CI.md) — current and future quality gates.

Run the initial documentation check from the repository root:

```sh
python3 scripts/check_governance.py
```

The check verifies required files, local links in governance documents and task dependencies. It does not test the application.
