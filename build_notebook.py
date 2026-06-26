"""
build_notebook.py
==================
Programmatically constructs notebooks/databench_analysis.ipynb using
nbformat, then this file is executed by run_notebook.py with nbconvert so
the committed .ipynb has real, rendered outputs (no cleared cells).
"""

import nbformat as nbf

nb = nbf.v4.new_notebook()
cells = []

def md(text):
    cells.append(nbf.v4.new_markdown_cell(text))

def code(text):
    cells.append(nbf.v4.new_code_cell(text))


# =============================================================================
# Title & intro
# =============================================================================
md("""\
# DataVault: Analytics Foundations & Data Engineering Mindset

**A role-aware analytics system over fictional HR + sales data, with enforced
row/column-level security.**

This notebook is the executable companion to the DataVault project. It:

1. Seeds and inspects a realistic dataset (500 employees, 1000 sales transactions)
2. Demonstrates that **role-based access control is enforced by the database itself**
   (Postgres RLS + GRANTs — the same mechanism Supabase uses), not just by application code
3. Runs and visualizes all 10 queries from `/queries/exploration.sql`
4. Shows the masking layer in action: email redaction and salary banding for `sales_analyst`
5. Reviews the security audit log produced by every query run through `analytics.py`

> **Note on infrastructure:** this notebook runs against a local Postgres instance that
> stands in for Supabase during development (see `/README.md`). The SQL — schema, RLS
> policies, roles, views — is identical to what you'd run on a real Supabase project; only
> the connection string changes. See `/docs/DATA-GOVERNANCE.md` for the one-line note on
> what differs once Supabase Auth sits in front of this.
""")

# =============================================================================
# Section 1: Setup
# =============================================================================
md("""\
## 1. Setup

Import the query layer and confirm we can connect as each of the three roles.
""")

code("""\
import sys
sys.path.append('../scripts')

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

from analytics import DataVaultClient, AccessDeniedError, read_audit_log

pd.set_option('display.max_columns', None)
plt.rcParams['figure.dpi'] = 100
plt.rcParams['axes.spines.top'] = False
plt.rcParams['axes.spines.right'] = False

print("Connecting as each role to confirm credentials work...")
for role in ["hr_analyst", "sales_analyst", "executive"]:
    with DataVaultClient(role=role) as client:
        print(f"  {role}: connected OK")
""")

code("""\
def coerce_numeric(df, columns):
    \"\"\"Postgres NUMERIC columns arrive via psycopg2 as Decimal objects, so
    pandas stores them as dtype=object. Matplotlib's bar/plot calls float()
    on each value internally and tolerate that fine, but a few chart types
    (imshow, stacked-bar arithmetic) need a real float dtype up front. This
    is purely a charting convenience — it doesn't touch what the database
    returned or what was logged to the audit log.\"\"\"
    df = df.copy()
    for c in columns:
        if c in df.columns:
            df[c] = df[c].astype(float)
    return df
""")

code("""\
# Quick look at the raw seeded data sizes
import csv

with open('../data/employees.csv') as f:
    n_employees = sum(1 for _ in csv.reader(f)) - 1
with open('../data/sales_transactions.csv') as f:
    n_sales = sum(1 for _ in csv.reader(f)) - 1

print(f"employees.csv:          {n_employees} rows")
print(f"sales_transactions.csv: {n_sales} rows")
""")

# =============================================================================
# Section 2: RLS Enforcement Demo
# =============================================================================
md("""\
## 2. Proving Role-Based Access Control Actually Works

The most important claim this project makes is: **a `sales_analyst` cannot see
salaries, even by accident.** This isn't a rule we just *document* — it's enforced by
PostgreSQL `GRANT`/`REVOKE` and Row-Level Security, and `analytics.py` connects to the
database **as that role's own login**, so the database itself refuses the data.

We demonstrate this three ways below: what each role's `get_employees()` call actually
returns, what happens when `sales_analyst` tries to bypass the masked view and query the
raw `employees` table directly, and what `executive` can and cannot touch at all.
""")

code("""\
# --- hr_analyst: full, unmasked employee data -------------------------------
with DataVaultClient(role="hr_analyst") as hr:
    hr_view = hr.get_employees(limit=5)

print("hr_analyst.get_employees() — full access, raw salary & performance_score:")
hr_view
""")

code("""\
# --- sales_analyst: masked employee data ------------------------------------
with DataVaultClient(role="sales_analyst") as sa:
    sa_view = sa.get_employees(limit=5)

print("sales_analyst.get_employees() — masked email, salary_band instead of salary,")
print("performance_score not present at all:")
sa_view
""")

code("""\
assert "salary" not in sa_view.columns, "sales_analyst should never see a raw 'salary' column"
assert "performance_score" not in sa_view.columns, "sales_analyst should never see performance_score"
assert "salary_band" in sa_view.columns
assert sa_view["email"].astype(str).str.match(r"^.\\*\\*\\*@company\\.com$").all(), "emails must be masked"
print("Confirmed: sales_analyst result has no salary, no performance_score, masked emails.")
""")

code("""\
# --- sales_analyst attempts to bypass the masked view and query the RAW table directly
print("sales_analyst attempting: SELECT * FROM employees  (the raw, unmasked table)\\n")
try:
    with DataVaultClient(role="sales_analyst") as sa:
        sa.query("SELECT * FROM employees LIMIT 5", query_type="unauthorized_attempt")
    print("!! THIS SHOULD NOT HAVE SUCCEEDED !!")
except Exception as e:
    print(f"BLOCKED by the database itself, not by Python:\\n  {e}".strip())
""")

md("""\
That error — `permission denied for table employees` — comes straight from PostgreSQL.
There is no Python `if role == "sales_analyst": hide_salary()` check it could route
around; `sales_analyst`'s database login simply has no `SELECT` grant on that table at
all. This is the same enforcement model Supabase RLS uses in production.
""")

code("""\
# --- executive: no individual rows at all, only the aggregated materialized view
print("executive.get_executive_summary():\\n")
with DataVaultClient(role="executive") as ex:
    exec_summary = ex.get_executive_summary()
display(exec_summary)

print("\\nexecutive attempting get_employees() (should be refused before even hitting the DB):")
try:
    with DataVaultClient(role="executive") as ex:
        ex.get_employees()
except AccessDeniedError as e:
    print(f"  Blocked: {e}")

print("\\nexecutive attempting to query the raw `employees` table directly:")
try:
    with DataVaultClient(role="executive") as ex:
        ex.query("SELECT * FROM employees LIMIT 1", query_type="unauthorized_attempt")
except Exception as e:
    print(f"  Blocked by database: {e}".strip())
""")

md("""\
`executive` has **zero** row-level grants on either base table — confirmed above both at
the Python convenience-method layer and directly against the database. The only object
it can read is `exec_department_summary`, a materialized view of department aggregates
with no employee_id, name, or email column to be found.
""")

# =============================================================================
# Section 3: The 10 exploration queries
# =============================================================================
md("""\
## 3. Exploration Queries (with charts)

All 10 queries below are also saved, individually commented, in
`/queries/exploration.sql`. Here we run each one live and visualize the result. Queries
that touch raw salary or performance data are run as `hr_analyst`; queries that only need
sales data are run as `sales_analyst` to show that role doing its job normally.
""")

# --- Q1 ---
md("### Q1 — Average salary & headcount by department")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q1 = hr.query('''
        SELECT department, COUNT(*) AS headcount,
               ROUND(AVG(salary), 2) AS avg_salary,
               ROUND(MIN(salary), 2) AS min_salary,
               ROUND(MAX(salary), 2) AS max_salary
        FROM employees
        GROUP BY department
        ORDER BY avg_salary DESC
    ''', query_type="q1_avg_salary_by_dept")
q1
""")
code("""\
q1 = coerce_numeric(q1, ["avg_salary", "min_salary", "max_salary"])
fig, ax = plt.subplots(figsize=(9, 5))
ax.barh(q1["department"], q1["avg_salary"], color="#4C72B0")
ax.set_xlabel("Average Salary (USD)")
ax.set_title("Q1 — Average Salary by Department (highest paid first)")
ax.invert_yaxis()
ax.xaxis.set_major_formatter(mticker.StrMethodFormatter('${x:,.0f}'))
plt.tight_layout()
plt.show()
""")

# --- Q2 ---
md("### Q2 — Top 10 sales reps by total revenue")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q2 = hr.query('''
        SELECT e.employee_id, e.full_name,
               COUNT(s.transaction_id) AS num_sales,
               ROUND(SUM(s.sale_amount), 2) AS total_revenue
        FROM sales_transactions s
        JOIN employees e ON e.employee_id = s.employee_id
        GROUP BY e.employee_id, e.full_name
        ORDER BY total_revenue DESC
        LIMIT 10
    ''', query_type="q2_top_reps_by_revenue")
q2
""")
code("""\
q2 = coerce_numeric(q2, ["total_revenue"])
fig, ax = plt.subplots(figsize=(9, 5))
ax.barh(q2["full_name"], q2["total_revenue"], color="#55A868")
ax.set_xlabel("Total Revenue (USD)")
ax.set_title("Q2 — Top 10 Sales Reps by Total Revenue")
ax.invert_yaxis()
ax.xaxis.set_major_formatter(mticker.StrMethodFormatter('${x:,.0f}'))
plt.tight_layout()
plt.show()
""")

# --- Q3 ---
md("### Q3 — Performance tier vs. average salary")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q3 = hr.query('''
        SELECT
            CASE
                WHEN performance_score < 2.5 THEN 'Low (1.0-2.4)'
                WHEN performance_score < 3.5 THEN 'Mid (2.5-3.4)'
                WHEN performance_score < 4.5 THEN 'High (3.5-4.4)'
                ELSE 'Top (4.5-5.0)'
            END AS performance_tier,
            COUNT(*) AS headcount,
            ROUND(AVG(salary), 2) AS avg_salary
        FROM employees
        GROUP BY performance_tier
        ORDER BY MIN(performance_score)
    ''', query_type="q3_performance_vs_salary")
q3
""")
code("""\
q3 = coerce_numeric(q3, ["avg_salary"])
fig, ax = plt.subplots(figsize=(8, 5))
ax.bar(q3["performance_tier"], q3["avg_salary"], color="#C44E52")
ax.set_ylabel("Average Salary (USD)")
ax.set_title("Q3 — Average Salary by Performance Tier")
ax.yaxis.set_major_formatter(mticker.StrMethodFormatter('${x:,.0f}'))
plt.tight_layout()
plt.show()

print("Note: in this synthetic dataset, salary is generated independently of performance")
print("score, so we'd expect roughly flat bars here — which is a useful sanity check that")
print("the seed data isn't accidentally encoding spurious correlations.")
""")

# --- Q4 ---
md("### Q4 — Monthly sales revenue trend (last 12 months)")
code("""\
with DataVaultClient(role="sales_analyst") as sa:
    q4 = sa.query('''
        SELECT DATE_TRUNC('month', sale_date)::date AS month,
               COUNT(*) AS num_transactions,
               ROUND(SUM(sale_amount), 2) AS revenue
        FROM sales_transactions
        WHERE sale_date >= (SELECT MAX(sale_date) FROM sales_transactions) - INTERVAL '12 months'
        GROUP BY month
        ORDER BY month
    ''', query_type="q4_monthly_revenue_trend")
q4
""")
code("""\
q4 = coerce_numeric(q4, ["revenue"])
fig, ax = plt.subplots(figsize=(10, 5))
ax.plot(q4["month"], q4["revenue"], marker="o", color="#8172B2")
ax.set_ylabel("Revenue (USD)")
ax.set_title("Q4 — Monthly Sales Revenue, Trailing 12 Months")
ax.yaxis.set_major_formatter(mticker.StrMethodFormatter('${x:,.0f}'))
fig.autofmt_xdate(rotation=45)
plt.tight_layout()
plt.show()
""")

# --- Q5 ---
md("### Q5 — Revenue by region and product category")
code("""\
with DataVaultClient(role="sales_analyst") as sa:
    q5 = sa.query('''
        SELECT region, product_category,
               COUNT(*) AS num_transactions,
               ROUND(SUM(sale_amount), 2) AS revenue
        FROM sales_transactions
        GROUP BY region, product_category
        ORDER BY region, revenue DESC
    ''', query_type="q5_revenue_region_category")
q5.head(10)
""")
code("""\
# Postgres NUMERIC columns come back via psycopg2 as Decimal objects, so pandas
# stores them as dtype=object. coerce_numeric() casts to float before charting.
q5 = coerce_numeric(q5, ["revenue"])
pivot = q5.pivot(index="product_category", columns="region", values="revenue")

fig, ax = plt.subplots(figsize=(9, 6))
im = ax.imshow(pivot.values, aspect="auto", cmap="YlGnBu")
ax.set_xticks(range(len(pivot.columns)))
ax.set_xticklabels(pivot.columns, rotation=30, ha="right")
ax.set_yticks(range(len(pivot.index)))
ax.set_yticklabels(pivot.index)
ax.set_title("Q5 — Revenue Heatmap: Region x Product Category")
fig.colorbar(im, ax=ax, label="Revenue (USD)")
plt.tight_layout()
plt.show()
""")

# --- Q6 ---
md("### Q6 — Employees earning above their department's average salary")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q6 = hr.query('''
        SELECT employee_id, full_name, department, salary, dept_avg_salary
        FROM (
            SELECT employee_id, full_name, department, salary,
                   ROUND(AVG(salary) OVER (PARTITION BY department), 2) AS dept_avg_salary
            FROM employees
        ) ranked
        WHERE salary > dept_avg_salary
        ORDER BY department, salary DESC
    ''', query_type="q6_above_dept_avg")

print(f"{len(q6)} employees earn above their own department's average salary "
      f"(out of {n_employees} total).")
q6.head(10)
""")
code("""\
q6 = coerce_numeric(q6, ["salary", "dept_avg_salary"])
above_avg_counts = q6.groupby("department").size().sort_values(ascending=False)

fig, ax = plt.subplots(figsize=(9, 5))
ax.bar(above_avg_counts.index, above_avg_counts.values, color="#937860")
ax.set_ylabel("Number of Employees")
ax.set_title("Q6 — Employees Paid Above Their Department's Average Salary")
plt.xticks(rotation=30, ha="right")
plt.tight_layout()
plt.show()
""")

# --- Q7 ---
md("### Q7 — Tenure vs. average performance score")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q7 = hr.query('''
        SELECT
            CASE
                WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '1 year' THEN '< 1 year'
                WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '3 years' THEN '1-3 years'
                WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '6 years' THEN '3-6 years'
                ELSE '6+ years'
            END AS tenure_bucket,
            COUNT(*) AS headcount,
            ROUND(AVG(performance_score), 2) AS avg_performance_score
        FROM employees
        WHERE is_active = TRUE
        GROUP BY tenure_bucket
        ORDER BY MIN(AGE(CURRENT_DATE, hire_date))
    ''', query_type="q7_tenure_vs_performance")
q7
""")
code("""\
q7 = coerce_numeric(q7, ["avg_performance_score"])
fig, ax = plt.subplots(figsize=(8, 5))
order = ["< 1 year", "1-3 years", "3-6 years", "6+ years"]
q7_ordered = q7.set_index("tenure_bucket").loc[order].reset_index()
ax.bar(q7_ordered["tenure_bucket"], q7_ordered["avg_performance_score"], color="#64B5CD")
ax.set_ylabel("Average Performance Score (1-5)")
ax.set_title("Q7 — Average Performance Score by Tenure Bucket (active employees)")
ax.set_ylim(0, 5)
plt.tight_layout()
plt.show()
""")

# --- Q8 ---
md("### Q8 — Salary distribution by job title within Sales")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    q8 = hr.query('''
        SELECT job_title, COUNT(*) AS headcount,
               ROUND(AVG(salary), 2) AS avg_salary,
               ROUND(MIN(salary), 2) AS min_salary,
               ROUND(MAX(salary), 2) AS max_salary
        FROM employees
        WHERE department = 'Sales'
        GROUP BY job_title
        ORDER BY avg_salary DESC
    ''', query_type="q8_sales_salary_by_title")
q8
""")
code("""\
q8 = coerce_numeric(q8, ["avg_salary", "min_salary", "max_salary"])
fig, ax = plt.subplots(figsize=(8, 5))
ax.bar(q8["job_title"], q8["avg_salary"], yerr=[
    q8["avg_salary"] - q8["min_salary"],
    q8["max_salary"] - q8["avg_salary"],
], capsize=5, color="#DA8BC3")
ax.set_ylabel("Salary (USD)")
ax.set_title("Q8 — Sales Department Salary by Title (avg, with min/max range)")
ax.yaxis.set_major_formatter(mticker.StrMethodFormatter('${x:,.0f}'))
plt.xticks(rotation=20, ha="right")
plt.tight_layout()
plt.show()
""")

# --- Q9 ---
md("""\
### Q9 — Salary BAND distribution (the `sales_analyst`-safe version of pay data)

This is the masking-aware counterpart to Q1/Q8. It's run **as `sales_analyst`**, against
`employees_masked_for_sales`, to demonstrate that compensation *shape* is still visible
for legitimate business analysis (e.g. "is Engineering top-heavy on pay?") without ever
exposing a single exact salary figure.
""")
code("""\
with DataVaultClient(role="sales_analyst") as sa:
    q9 = sa.query('''
        SELECT department, salary_band, COUNT(*) AS headcount
        FROM employees_masked_for_sales
        GROUP BY department, salary_band
        ORDER BY department,
                 CASE salary_band
                     WHEN 'Under 60K' THEN 1 WHEN '60K-80K' THEN 2
                     WHEN '80K-100K' THEN 3 WHEN '100K-120K' THEN 4
                     WHEN '120K-150K' THEN 5 WHEN '150K+' THEN 6
                 END
    ''', query_type="q9_salary_band_distribution")
q9.head(10)
""")
code("""\
band_order = ["Under 60K", "60K-80K", "80K-100K", "100K-120K", "120K-150K", "150K+"]
q9 = coerce_numeric(q9, ["headcount"])
pivot9 = q9.pivot(index="department", columns="salary_band", values="headcount").fillna(0)
pivot9 = pivot9[[b for b in band_order if b in pivot9.columns]]

fig, ax = plt.subplots(figsize=(10, 6))
bottom = pd.Series(0, index=pivot9.index)
colors = plt.cm.viridis([i / max(len(pivot9.columns) - 1, 1) for i in range(len(pivot9.columns))])
for band, color in zip(pivot9.columns, colors):
    ax.bar(pivot9.index, pivot9[band], bottom=bottom, label=band, color=color)
    bottom += pivot9[band]

ax.set_ylabel("Headcount")
ax.set_title("Q9 — Salary Band Distribution by Department (sales_analyst view — no raw salaries)")
ax.legend(title="Salary Band", bbox_to_anchor=(1.02, 1), loc="upper left")
plt.xticks(rotation=30, ha="right")
plt.tight_layout()
plt.show()
""")

# --- Q10 ---
md("""\
### Q10 — Top sales reps by revenue, masked-view version

Same business question as Q2 — "who are our top reps?" — but run as `sales_analyst`
against the masked view, joined to `sales_transactions`. Confirms masking survives a join:
the rep is identified by masked email + salary band rather than full name + raw salary,
and the revenue ranking is **identical** to Q2's.
""")
code("""\
with DataVaultClient(role="sales_analyst") as sa:
    q10 = sa.query('''
        SELECT s.employee_id, m.email AS rep_email_masked, m.department, m.salary_band,
               COUNT(s.transaction_id) AS num_sales,
               ROUND(SUM(s.sale_amount), 2) AS total_revenue
        FROM sales_transactions s
        JOIN employees_masked_for_sales m ON m.employee_id = s.employee_id
        GROUP BY s.employee_id, m.email, m.department, m.salary_band
        ORDER BY total_revenue DESC
        LIMIT 10
    ''', query_type="q10_top_reps_masked")
q10
""")
code("""\
# Sanity check: same employee_ids and revenue figures as Q2, just identified
# by masked email + salary_band instead of full_name + raw salary.
# (Both total_revenue columns are coerced to float here for the comparison —
# q2's was already cast to float for its chart above, q10's is still a
# Decimal from Postgres, and comparing float to Decimal directly can trip
# on binary floating-point precision even when the underlying values match.)
comparison = q2[["employee_id", "full_name", "total_revenue"]].merge(
    q10[["employee_id", "rep_email_masked", "salary_band", "total_revenue"]],
    on="employee_id", suffixes=("_q2", "_q10")
)
comparison["total_revenue_q2"] = comparison["total_revenue_q2"].astype(float)
comparison["total_revenue_q10"] = comparison["total_revenue_q10"].astype(float)
assert (abs(comparison["total_revenue_q2"] - comparison["total_revenue_q10"]) < 0.01).all()
print("Confirmed: Q2 (full identity) and Q10 (masked identity) agree on revenue ranking")
print("and totals for every rep — masking changes WHO they're labeled as, not WHAT the")
print("numbers are.\\n")
comparison
""")

# =============================================================================
# Section 4: Masking deep-dive
# =============================================================================
md("""\
## 4. Masking Rules — Direct Before/After Comparison

To make the masking rule completely unambiguous, here's the same five employees fetched
as `hr_analyst` (raw) and as `sales_analyst` (masked), side by side.
""")
code("""\
with DataVaultClient(role="hr_analyst") as hr:
    raw = hr.query("SELECT employee_id, full_name, email, salary FROM employees ORDER BY employee_id LIMIT 5",
                    query_type="masking_demo_raw")

with DataVaultClient(role="sales_analyst") as sa:
    masked = sa.query("SELECT employee_id, email, salary_band FROM employees_masked_for_sales ORDER BY employee_id LIMIT 5",
                       query_type="masking_demo_masked")

side_by_side = raw.merge(masked, on="employee_id", suffixes=("_raw", "_masked"))
side_by_side = side_by_side[["employee_id", "full_name", "email_raw", "email_masked", "salary", "salary_band"]]
side_by_side.columns = ["employee_id", "full_name (hr_analyst only)", "email (raw)",
                         "email (sales_analyst sees)", "salary (raw)", "salary_band (sales_analyst sees)"]
side_by_side
""")

md("""\
**Masking rules applied, summarized:**

| Field | hr_analyst | sales_analyst | executive |
|---|---|---|---|
| `full_name` | visible | **not selected at all** | not visible (no row access) |
| `email` | visible, raw | `j***@company.com` (first char + fixed domain) | not visible |
| `salary` | visible, raw | **not selected at all** — replaced by `salary_band` | not visible |
| `performance_score` | visible, raw | **not selected at all** | not visible |

The key design choice: for `sales_analyst`, sensitive columns aren't just *displayed*
differently — they are **absent from the underlying SQL view** (`employees_masked_for_sales`)
and ungranted on the base table. `analytics.py` adds a second, redundant masking pass in
Python (see `_apply_masking()`) purely as defense-in-depth, in case a future query mistake
ever selects a sensitive column — but the real enforcement is the database grant.
""")

# =============================================================================
# Section 5: Audit log
# =============================================================================
md("""\
## 5. Security Audit Log

Every call to `DataVaultClient.query()` (and the convenience wrappers built on it) is
logged to `/logs/audit_log.csv` with timestamp, role, query_type, rows returned, and which
columns were masked. Let's review everything logged during this notebook run.
""")
code("""\
audit = read_audit_log()
print(f"{len(audit)} queries logged so far in this run.")
audit
""")
code("""\
print("Query counts by role:")
print(audit.groupby("role").size().to_string())
print()
print("Query counts by query_type:")
print(audit.groupby("query_type").size().to_string())
print()
print("Rows returned, summed by role (rough proxy for data volume accessed per role):")
print(audit.groupby("role")["rows_returned"].sum().to_string())
""")
code("""\
fig, ax = plt.subplots(figsize=(8, 5))
by_role = audit.groupby("role").size().sort_values(ascending=False)
ax.bar(by_role.index, by_role.values, color="#E8A33D")
ax.set_ylabel("Number of Queries Logged")
ax.set_title("Queries Run This Session, by Role")
plt.tight_layout()
plt.show()
""")

md("""\
## 6. Summary

- All 10 queries in `/queries/exploration.sql` ran successfully against the seeded data and
  match the results shown above.
- `sales_analyst` was confirmed — against the live database, not just by reading the
  policy — unable to see raw salaries or full names, and unable to bypass masking by
  querying the raw table directly (the database itself returns `permission denied`).
- `executive` was confirmed to have no row-level access to either base table; the only
  object it can query is the `exec_department_summary` materialized view.
- Every query above was logged to `/logs/audit_log.csv` with role, query type, row count,
  and masked columns.

See `/docs/DATA-GOVERNANCE.md` for the full access matrix, RLS policy rationale, and
masking specification this notebook demonstrates.
""")

nb['cells'] = cells
nb['metadata'] = {
    "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
    "language_info": {"name": "python", "version": "3.12"},
}

with open("databench_analysis.ipynb", "w") as f:
    nbf.write(nb, f)

print("Notebook written.")
