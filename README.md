# DataVault

A role-aware analytics system over fictional HR + sales data, built to demonstrate
**enforced** (not just documented) data governance: row-level security, column-level
masking, and a full audit trail — using Python and Postgres/Supabase.

> **Quick orientation:** three database roles (`hr_analyst`, `sales_analyst`,
> `executive`) each see a deliberately different slice of the same two tables. A
> `sales_analyst` cannot see raw salaries even with direct database access, because
> the database itself refuses — not because an application happens to hide a column.
> See `/docs/DATA-GOVERNANCE.md` for the full access matrix and rationale.

---

## What's in this repo

```
databench-analytics/
├── README.md                      <- you are here
├── requirements.txt                <- pinned Python dependencies
├── setup.sh                        <- one-command local setup (see below)
├── data/
│   ├── employees.csv                <- 500 Faker-generated employee records
│   └── sales_transactions.csv       <- 1000 Faker-generated sales transactions
├── queries/
│   ├── 01_schema_and_roles.sql      <- tables, roles, RLS policies, masking views
│   ├── 02_seed_check.sql            <- optional post-seed sanity checks
│   └── exploration.sql              <- all 10 analysis queries, commented
├── scripts/
│   ├── seed_data.py                 <- generates the dataset with Faker, loads it
│   ├── analytics.py                 <- the role-aware query layer (this is the core deliverable)
│   └── test_analytics.py            <- standalone enforcement test suite (18 checks)
├── notebooks/
│   ├── build_notebook.py            <- generates the notebook (for reproducibility/review)
│   └── databench_analysis.ipynb     <- the executed, rendered notebook
├── docs/
│   └── DATA-GOVERNANCE.md           <- access matrix, RLS rationale, masking spec
└── logs/
    └── audit_log.csv                <- generated at runtime by analytics.py
```

---

## Setup (under 10 minutes)

You need: **Python 3.10+** and **PostgreSQL** installed locally. (This project uses
local Postgres as a stand-in for Supabase during development — see "Connecting to a
real Supabase project" below for why that's a drop-in swap, not a different design.)

### Option A — one command

```bash
git clone https://github.com/<your-username>/databench-analytics.git
cd databench-analytics
./setup.sh
```

This installs Python dependencies, starts Postgres if needed, creates the `databench`
database, applies the schema/roles/RLS policies, generates and loads the seed data, and
runs the sanity checks. Takes about 1–2 minutes on a typical machine, most of it spent
on `pip install`.

### Option B — step by step (if you want to see what's happening)

```bash
# 1. Python dependencies
pip install -r requirements.txt

# 2. Make sure Postgres is running, then create the database
sudo service postgresql start          # Linux; on macOS this is usually already running
sudo -u postgres psql -c "CREATE DATABASE databench;"
sudo -u postgres psql -c "ALTER USER postgres PASSWORD 'postgres';"

# 3. Apply schema, roles, RLS policies, and masking views
sudo -u postgres psql -d databench -f queries/01_schema_and_roles.sql

# 4. Generate and load the seed data (500 employees, 1000 sales transactions)
python3 scripts/seed_data.py

# 5. Confirm everything looks right
sudo -u postgres psql -d databench -f queries/02_seed_check.sql
```

### Verify it worked

```bash
python3 scripts/test_analytics.py
```

You should see `18/18 checks passed`. This is the proof that `sales_analyst` genuinely
cannot see salaries and `executive` genuinely cannot see individual rows — each check
connects to Postgres **as that role's own login**, not as an admin pretending.

### Explore

- **Notebook:** `jupyter notebook notebooks/databench_analysis.ipynb` — run all cells,
  or just read it; it's already fully executed with outputs and charts rendered.
- **SQL directly:** `queries/exploration.sql` has all 10 queries, individually
  commented, runnable via `psql -d databench -f queries/exploration.sql`.
- **Governance docs:** `docs/DATA-GOVERNANCE.md`.

---

## The three roles, in one paragraph each

- **`hr_analyst`** sees everything in the employee table (raw salary, raw performance
  score, full name, raw email) and all sales data. This is the only role with
  unrestricted access to compensation data.
- **`sales_analyst`** sees all sales data and a column-masked view of employee data:
  email becomes `j***@company.com`, salary becomes a `salary_band` bucket like
  `60K-80K`, and `performance_score`/`full_name` aren't exposed at all. This is enforced
  by Postgres `GRANT`s and a dedicated view (`employees_masked_for_sales`) — this role's
  database login has no permission on the raw `employees` table whatsoever.
- **`executive`** sees only `exec_department_summary`, a materialized view of
  department-level aggregates (headcount, avg salary, avg performance, total/avg sales).
  No individual row, in either table, is reachable by this role under any query.

Full rationale, the exact masking specification, and the RLS policy design are in
`docs/DATA-GOVERNANCE.md`.

---

## Using the Python query layer

```python
from scripts.analytics import DataVaultClient

with DataVaultClient(role="sales_analyst") as client:
    df = client.get_employees(limit=10)   # masked automatically
    sales = client.get_sales(limit=10)

with DataVaultClient(role="hr_analyst") as client:
    raw_df = client.get_employees(limit=10)  # full salary + performance_score

with DataVaultClient(role="executive") as client:
    summary = client.get_executive_summary()  # the only thing this role can fetch
```

Every `.query()` call (including the convenience methods above, which call `.query()`
internally) is logged to `logs/audit_log.csv` with timestamp, role, query type, rows
returned, and which columns (if any) were masked by the Python defense-in-depth layer.

---

## Connecting to a real Supabase project

Everything in `/queries/01_schema_and_roles.sql` is standard PostgreSQL and Supabase
*is* Postgres underneath — so the same file runs unmodified in the Supabase SQL editor.
To move from this local setup to a real Supabase project:

1. Create a free project at [supabase.com](https://supabase.com).
2. Open the SQL editor in your Supabase dashboard, paste in
   `queries/01_schema_and_roles.sql`, and run it.
3. Run `scripts/seed_data.py` after pointing `DB_CONFIG` (top of that file) at your
   Supabase connection string — Supabase shows this under Project Settings → Database.
4. Update `DB_HOST`/`DB_PORT`/`DB_NAME` in `scripts/analytics.py` (or set the
   `DATAVAULT_DB_HOST` etc. environment variables) the same way.

The one thing that genuinely changes is *how a role is identified* — this project uses
native Postgres roles (`CREATE ROLE hr_analyst LOGIN ...`), while a production Supabase
app fronted by Supabase Auth would instead check a `role` column against `auth.uid()`
in each RLS policy. Both enforce identical rules; `docs/DATA-GOVERNANCE.md` (Section 8)
shows the JWT-claim version of the policies side-by-side with what's here.

---

## Notes on the dataset

Generated with [Faker](https://faker.readthedocs.io/), seeded (`SEED = 42` in
`seed_data.py`) for reproducibility — re-running the seed script regenerates the exact
same 500 employees and 1000 sales transactions. All names, emails, and companies are
synthetic. Salaries are randomized within realistic bands per job title/seniority level
rather than drawn from any real compensation data.
