# Continuing the PoC locally

Open this repository on branch main. Read git status and git log before editing. Uncommitted files may contain work in progress from another session. Coordinate before writing to those files.

The approved scope is tickets/ with shared definitions in contracts/. Keep the paid pilot, training and timed campaign deferred. Prioritize a complete offline recorded demo. A live result needs a verified provider and an authenticated call.

On this Windows machine the adjacent cascade_engine worktree has a Python 3.12 environment. Run its python.exe with -m pytest from this repository. For the PostgreSQL checks use a disposable PostgreSQL 16 database, set CASCADE_TEST_DSN, then set EVAL_TEST_DSN to the migrated test database. For frontend checks see web_app/package.json. Never include credentials in a commit.

At takeover, compare each module to its ticket, run the combined tests, then check one research question through the controller and browser. Mark provider and deployment checks separately from fixture tests.
