# 0002 — SQLite over Postgres

**Decision.** One SQLite file (`SQLITE_PATH`, `/data/app.db` in the container) holds conversations,
messages, the timeline, NDR events and token usage.

**Why.** The state that has to survive a restart is one desk's conversations — hundreds of rows, not
millions. SQLite gives NFR-7 (persistence) with no server to run, no credentials to leak, and a file
the console can be pointed at for a demo. It also makes the tests trivial: every test builds its own
in-memory store.

**Rejected.** Postgres: a second container, a password, a migration story — for a workload that
comfortably fits in one file. An in-memory dict: violates NFR-7, a restart mid-conversation would
lose the pending proposal and the caller's TMS key.

**Accepted cost.** Write concurrency is one connection guarded by a lock, and filters added late need
their own columns plus a migration path (`_migrate`, which is exercised by an upgrade test in
`tests/test_concurrency.py`). Tenant scoping had to be added after the fact too; legacy rows that
cannot be attributed are quarantined rather than guessed.
