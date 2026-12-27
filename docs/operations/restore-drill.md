# Backup, restore drill & migration verification

Recorded drill: **2026-12-23** on the local demo workspace (PostgreSQL 18 container, cleanly seeded demo data: 1 organization, 11 assets, 7 contracts, 16 runs, 7 incidents, 0 channels, 15 outbox events). The compressed custom-format dump was 104 KB.

## Procedure & recorded evidence

The reproducible script creates a compressed `pg_dump -Fc` inside the Compose Postgres container, restores it into a fresh `datasentinel_restore_drill` database with `--no-owner`, compares core row counts, checks `alembic_version` and public table count, then removes the scratch database and dump:

```bash
scripts/backup_restore_drill.sh
# backup=104.0K source_counts=1,11,7,16,7,0,15 restored_counts=1,11,7,16,7,0,15 alembic=d9a1e6c4f2b7 public_tables=26
# backup_restore_drill=PASS
```

Verification results:

| Check | Result |
| --- | --- |
| Restore exit code | `0` into scratch database `datasentinel_restore_drill` with `--no-owner` |
| `alembic_version` in restored database | `d9a1e6c4f2b7` (head) |
| Row counts after restore | Source `1,11,7,16,7,0,15` = restored `1,11,7,16,7,0,15` (`organizations, data_assets, contracts, runs, incidents, notification_channels, outbox_events`) |
| Public tables in restored database | `26` (25 domain tables + `alembic_version`) |
| Cleanup | `datasentinel_restore_drill` and dump removed by script trap |

Operational notes:
- No source credentials or raw source rows are copied from sources; only encrypted metadata/secrets in `data_sources` / `notification_channels`. Keep `DATASENTINEL_ENCRYPTION_KEY` in a separate secret manager alongside the backup — without it, encrypted secrets cannot be restored and must be re-entered.
- The automated drill is read-only against the restore target and does not attach a worker/beat. For a full restore rehearsal, point `DATABASE_URL` at the restored database, start API/worker/beat, verify `/health/ready`, sign in, check overview counts and trigger a validation run (see the backup/restore checklist in [`runbook.md`](runbook.md)).
- Production rollback policy remains forward-only migrations + restore from backup.

## Migration round-trip on a fresh database

Also verified on 2026-12-23 against a brand-new scratch database `datasentinel_migtest`:

- `alembic upgrade head`: applied `1e8dfd68fd38` → `7f3a9c1e5b20` → `b4d7e2f8a1c9` → `c7e1a4b2d9f0` → `d9a1e6c4f2b7`; public tables: `26` (25 domain tables + `alembic_version`); enum check constraints: `22`.
- `alembic downgrade base`: downgraded all five revisions cleanly; public tables: `1` (`alembic_version` only).
- `alembic upgrade head` again: public tables: `26`; check constraints: `22`; `alembic_version = d9a1e6c4f2b7`; `migration_roundtrip=PASS`.

`datasentinel_migtest` was dropped after verification. `.venv/bin/alembic check` against the seeded metadata database reports `No new upgrade operations detected.` Production rollback policy remains forward-only migrations + restore from backup (see [`runbook.md`](runbook.md)).
