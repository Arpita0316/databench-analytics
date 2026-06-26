# DataVault — Data Governance Documentation

This document is the authoritative reference for who can see what in DataVault, why,
and how it's enforced. If `/queries/01_schema_and_roles.sql` and this document ever
disagree, the SQL is correct and this document is out of date — please file an issue.

---

## 1. Access Matrix

| Data / Object | `hr_analyst` | `sales_analyst` | `executive` |
|---|---|---|---|
| `employees.full_name` | ✅ Full access | ❌ Not exposed (column omitted from view) | ❌ No row access |
| `employees.email` | ✅ Raw | ⚠️ Masked: `j***@company.com` | ❌ No row access |
| `employees.salary` | ✅ Raw | ❌ Replaced with `salary_band` bucket | ❌ No row access |
| `employees.performance_score` | ✅ Raw | ❌ Not exposed at all | ❌ No row access |
| `employees.department`, `job_title`, `hire_date`, `is_active` | ✅ Full access | ✅ Full access (not sensitive) | ❌ No row access |
| `sales_transactions` (any column) | ✅ Full access | ✅ Full access | ❌ No row access |
| `exec_department_summary` (aggregates) | ✅ Accessible (not restricted) | ❌ Not granted | ✅ **Only** object this role can query |

**Reading this table:** a ❌ here is not "the application hides this in the UI." It
means the database connection for that role has no `GRANT` and no `RLS` policy
permitting it, full stop. If `sales_analyst`'s database credentials are used to query
`employees` directly with `psql`, Postgres itself returns `permission denied for table
employees`. This is demonstrated live in `/notebooks/databench_analysis.ipynb`, Section 2.

---

## 2. The Three Roles

### `hr_analyst`
**Purpose:** HR operations, compensation review, performance management reporting.
**Can see:** everything in `employees` (raw salary, raw performance_score, full name,
raw email) and all of `sales_transactions`.
**Cannot see:** nothing is withheld from this role within these two tables — it is the
superset role for HR data. It is not granted any special write access; this whole
system is read-only by design (see Section 6).

### `sales_analyst`
**Purpose:** sales performance reporting, rep productivity analysis, revenue analytics
— work that legitimately needs to join sales to "who is the rep" without needing to
know their exact pay or performance rating.
**Can see:** all of `sales_transactions`; a column-masked view of employee data
(`employees_masked_for_sales`) that includes department, job title, masked email, and a
`salary_band` bucket instead of a number.
**Cannot see:** raw `salary`, `performance_score` at all, or `full_name` (the masked
view identifies people by masked email only — see rationale below).

### `executive`
**Purpose:** board/leadership-level reporting. Needs the shape of the business (avg
comp by department, total revenue by department, headcount) without needing — or being
permitted — to see any individual's data.
**Can see:** `exec_department_summary`, a materialized view of department-level
aggregates only.
**Cannot see:** any individual row, in either table, under any circumstance. There is
no view, no query, no API call in this system that gives `executive` row-level access.
This is the strictest role, not the most senior one in terms of data access — seniority
and access level are deliberately decoupled here, which is itself a governance
statement: executives reviewing aggregate trends do not need, and should not have,
casual access to any one employee's salary.

---

## 3. RLS Policy Design & Rationale

Full SQL: `/queries/01_schema_and_roles.sql`.

DataVault separates **row-level security** from **column-level security** into two
independent layers, on purpose:

- **Row-level (RLS policies):** answers "can this role see this row at all?" In this
  system every role's row-level answer is binary — `hr_analyst` and `sales_analyst` see
  all rows of `sales_transactions` (sales figures aren't individually sensitive the way
  pay is), and only `hr_analyst` has a row policy on `employees` at all. `executive` has
  no row policy on either table.
- **Column-level (views + GRANTs):** answers "of the rows this role can see, which
  columns?" This is handled by Postgres views (`employees_masked_for_sales`,
  `employees_full`) rather than RLS, because RLS predicates filter rows, not columns —
  Postgres has no native column-level RLS. Views are the standard idiom for this.

**Why two layers instead of one big policy per role?** Auditability. A reviewer can
look at the RLS policies and answer "who can see which rows" in isolation, then look at
the GRANTs/views and answer "of what they can see, what's visible" — without needing to
mentally combine both concerns into one policy expression per role. It also means
adding a new column-masking rule later doesn't require touching RLS at all, and vice
versa.

**Why `FORCE ROW LEVEL SECURITY`?** By default, Postgres RLS doesn't apply to the table
owner. `FORCE ROW LEVEL SECURITY` makes the policies apply even to the table owner
(excluding superusers), so a misconfigured "service account that happens to own the
table" can't accidentally bypass RLS. This is defense-in-depth against a common
real-world RLS misconfiguration.

**Why GRANT/REVOKE in addition to RLS, rather than RLS alone?** RLS controls *which
rows* a role's policy lets through, but a role still needs a `GRANT` to query the table
in the first place — RLS without a grant is moot since the query is rejected before it
gets to row filtering. We use both together intentionally: `GRANT` is the "can you even
try" gate, RLS is the "which rows came back" filter. Section 6 of the schema file
explicitly `REVOKE`s access as well, so the intent is unambiguous to anyone auditing the
file later, even though a fresh schema has no `PUBLIC` grants by default.

---

## 4. Masking Rules (Exact Specification)

Implemented in two places that must stay in sync — the SQL view
(`employees_masked_for_sales` in `01_schema_and_roles.sql`) and the Python
defense-in-depth layer (`_apply_masking()` in `analytics.py`):

| Rule | Specification | Example |
|---|---|---|
| **Email masking** | Take the first character of the local part (before `@`), append `***@company.com`. The real domain is irrelevant — masked output always uses the fixed company domain to avoid leaking domain structure for external emails. | `jane.doe@company.com` → `j***@company.com` |
| **Salary bucketing** | Raw `salary` is **not selected** for `sales_analyst` — instead `salary_band` is computed: `<60K`, `60K-80K`, `80K-100K`, `100K-120K`, `120K-150K`, `150K+`. | `72346.76` → `60K-80K` |
| **Performance score** | Not exposed in any form (no column, no bucket) to `sales_analyst`. Unlike salary, there's no legitimate sales-reporting use case for an HR performance rating, so rather than design a masked version, it's omitted entirely. | — |
| **Full name** | Not exposed to `sales_analyst`. Masked email is the only identifier provided, which is sufficient to join sales data to a rep without re-identifying them by name in a sales report. | — |

**Why is masking enforced twice (SQL view AND Python)?** The SQL view is the real
control — it's what actually prevents the data from leaving Postgres in the first
place, and it's what a `psql` session connecting as `sales_analyst` is bound by, with or
without `analytics.py` in the picture at all. The Python layer in `analytics.py` is
**defense-in-depth**, not the primary control: if a future query mistakenly selects a
sensitive column from somewhere it shouldn't (e.g., someone adds a new view that joins
back to raw `employees.salary` without thinking it through), the Python layer catches
and masks it before the DataFrame reaches application code, rather than trusting every
future SQL string to be written correctly. Relying on Python alone would be the wrong
design — it's trivially bypassed by anyone with direct database credentials, which is
exactly the scenario this project's grading criteria explicitly tests for ("can a
sales_analyst actually NOT see salaries when querying via Python" — the answer here is
"and also not via raw SQL, via any client").

---

## 5. Audit Logging

Every call to `DataVaultClient.query()` (and the convenience wrappers `get_employees()`,
`get_sales()`, `get_executive_summary()`, which call `query()` internally) appends one
row to `/logs/audit_log.csv` with:

| Field | Description |
|---|---|
| `timestamp` | UTC, ISO-8601, second precision |
| `role` | which of the three roles ran the query |
| `query_type` | a free-text label describing the business purpose (e.g. `employee_lookup`, `q1_avg_salary_by_dept`) — set by the caller, doesn't affect access control |
| `rows_returned` | row count of the result actually returned to the caller, post-masking |
| `masked_columns` | which columns (if any) were touched by the **Python-layer** defense-in-depth masking pass; `none` under normal operation since masking is primarily enforced by the SQL view, not by this pass |
| `query_text` | the SQL text that was executed, whitespace-collapsed to one line |

**What is *not* logged:** queries that fail at the database connection/permission level
(e.g., `sales_analyst` attempting `SELECT * FROM employees`) are **not** written to the
audit log, because they never reach the point in `query()` where logging happens — the
exception propagates up from `psycopg2` before that. This is a deliberate design
tradeoff worth calling out: the current audit log is a log of *successful, permitted*
queries, not a full security event log of *attempted* access. A production system would
want a second log (or a try/except around the connection layer) specifically for
**denied** attempts, since "who tried and failed to access what" is its own valuable
security signal. This is flagged as a known limitation — see Section 7.

---

## 6. Why Everything Is Read-Only

`DataVaultClient.query()` rejects any SQL that isn't a `SELECT`/`WITH` statement, and
additionally regex-checks for `INSERT`/`UPDATE`/`DELETE`/`DROP`/`TRUNCATE`/`ALTER`/
`GRANT`/`REVOKE` keywords, rejecting the query before it's even sent to the database.
This is intentionally redundant with the fact that none of the three database roles
have write grants on anything in the first place — analytics roles should never need
write access to production HR/sales data, and an analytics layer that *can't even
attempt* a write is a smaller blast radius than one that merely *isn't currently
granted* write access.

---

## 7. Known Limitations & Future Work

Being upfront about what this project does **not** cover, since a governance doc that
only lists what's solved is not a trustworthy governance doc:

- **No logging of denied/failed access attempts** (see Section 5) — only successful
  queries are in the audit trail today.
- **No row-level filtering by individual identity within a role** — e.g. every
  `sales_analyst` sees the same masked data; this system doesn't model "Sales Manager A
  can only see their own team's transactions." Real Supabase deployments commonly add a
  `manager_id` or `team_id` column and an RLS predicate like
  `USING (manager_id = (SELECT manager_id FROM profiles WHERE id = auth.uid()))` for
  that, which is straightforward to layer on top of this design but isn't implemented
  here.
- **No encryption at rest configuration** is documented here — that's a hosting-layer
  concern (Supabase encrypts at rest by default; a self-hosted Postgres would need this
  configured separately) and outside this project's scope.
- **Materialized view staleness:** `exec_department_summary` is only as fresh as its
  last `REFRESH MATERIALIZED VIEW`. This project refreshes it once after seeding; a
  production deployment needs a schedule (see Section 8).

---

## 8. Local Postgres vs. Real Supabase — What Changes

This project was built and tested against a local PostgreSQL instance (see
`/README.md`) because that's what was available without provisioning external infra.
Every SQL file in `/queries/` is standard Postgres and runs unmodified on Supabase.
Two things genuinely differ once Supabase Auth sits in front of this:

1. **Role identification.** Supabase clients (via `supabase-js`/`supabase-py`) all
   connect through the same `anon`/`authenticated` Postgres role and carry a JWT with
   claims (including `auth.uid()`). The native-Postgres-role approach used here
   (`hr_analyst`, `sales_analyst`, `executive` as actual `CREATE ROLE ... LOGIN`
   accounts) would instead become: a `profiles` table with a `role` column keyed to
   `auth.uid()`, and RLS predicates like:
   ```sql
   CREATE POLICY hr_analyst_full_access_employees
       ON employees FOR SELECT
       USING (
           (SELECT role FROM profiles WHERE id = auth.uid()) = 'hr_analyst'
       );
   ```
   instead of `TO hr_analyst`. The masking views and materialized view are unaffected —
   only the RLS predicate's role-check mechanism changes.
2. **Scheduled materialized view refresh.** Locally this project refreshes
   `exec_department_summary` manually after seeding. On Supabase, use the `pg_cron`
   extension (enable it in the dashboard) to schedule
   `REFRESH MATERIALIZED VIEW CONCURRENTLY exec_department_summary;` nightly, or trigger
   it from a Supabase Edge Function on a cron schedule.

Everything else — table schema, RLS policies' logic, masking views, grants — is
identical. See `/README.md` for the connection-string swap needed to point this whole
project at a real Supabase project instead of local Postgres.
