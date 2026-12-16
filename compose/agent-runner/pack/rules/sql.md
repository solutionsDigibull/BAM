# SQL rules (extends common.md)

For `state_queries.json` and every `state.read_rows(SQL, (param, ...))` call. Source: `in/INTERFACE.md` section 3
(INTERFACE.md wins) and the state-query checks of the build.

- `SQL` is constant: a string literal, or a module-level constant in the same module. Never build it with f-strings,
  `+`, `%` formatting, `.format` or `join`.
- One plain `SELECT` with exactly one `%s` per parameter. For `state_queries.json`, one entry per fresh-state
  parameter the manifest declares, keyed by the first input (`{}` when it declares none).
- Unqualified table names that exist in `in/schema.sql`; read only the columns it defines. No `WITH`, no set
  operations, no `SELECT INTO`, no locking clause.
- Allowed functions: `Count Sum Min Max Avg Coalesce Nullif Greatest Least Abs Round Lower Upper Length Trim Cast
  Case If`, plus `And Or Not Between`. No JSON functions, no `pg_*`, no system tables. `JOIN`, `WHERE`, `GROUP BY`,
  `ORDER BY`, `LIMIT` and `OFFSET` are fine.
- `%s IS NOT NULL` fails on PostgreSQL: write `CAST(%s AS TEXT) IS NOT NULL`.
- Never write to the database. The platform appends the handoff row from the fields you return. Do not put an SQL
  write verb next to a table name in any string, comment or docstring (the gate reads it as a write to the
  append-only handoff table): describe it in plain words.
- PostgreSQL 16 dialect.
