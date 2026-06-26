-- =============================================================================
-- DataVault: Schema, Roles, RLS Policies, Masking Views
-- =============================================================================
-- This file is written for Supabase (hosted Postgres + RLS + auth.uid()).
-- It also runs unmodified on plain Postgres, which is how it was developed
-- and tested for this assignment (see /docs/DATA-GOVERNANCE.md, "Local vs
-- Supabase" section, for the two small differences that only matter once
-- you connect Supabase Auth).
--
-- Run order: this file first, then 02_seed_check.sql (optional sanity check),
-- then exploration.sql for the 10 analysis queries.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 0. Clean slate (safe to re-run during development)
-- -----------------------------------------------------------------------------
DROP MATERIALIZED VIEW IF EXISTS exec_department_summary CASCADE;
DROP VIEW IF EXISTS employees_masked_for_sales CASCADE;
DROP VIEW IF EXISTS employees_full CASCADE;
DROP TABLE IF EXISTS sales_transactions CASCADE;
DROP TABLE IF EXISTS employees CASCADE;

-- -----------------------------------------------------------------------------
-- 1. Core tables
-- -----------------------------------------------------------------------------

CREATE TABLE employees (
    employee_id     SERIAL PRIMARY KEY,
    full_name       TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE,
    department      TEXT NOT NULL,
    job_title       TEXT NOT NULL,
    salary          NUMERIC(10, 2) NOT NULL,       -- sensitive: HR-only
    performance_score NUMERIC(3, 1) NOT NULL,      -- sensitive: HR-only (1.0 - 5.0)
    hire_date       DATE NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE sales_transactions (
    transaction_id  SERIAL PRIMARY KEY,
    employee_id     INTEGER REFERENCES employees(employee_id),  -- sales rep who made the sale
    customer_name   TEXT NOT NULL,
    product_category TEXT NOT NULL,
    sale_amount     NUMERIC(10, 2) NOT NULL,
    sale_date       DATE NOT NULL,
    region          TEXT NOT NULL,
    quantity        INTEGER NOT NULL
);

CREATE INDEX idx_employees_department ON employees(department);
CREATE INDEX idx_sales_employee_id ON sales_transactions(employee_id);
CREATE INDEX idx_sales_date ON sales_transactions(sale_date);
CREATE INDEX idx_sales_region ON sales_transactions(region);

COMMENT ON TABLE employees IS 'Sensitive HR data. salary and performance_score must never be exposed to sales_analyst role.';
COMMENT ON TABLE sales_transactions IS 'Sales data. Joinable to employees via employee_id to attribute sales to reps.';

-- -----------------------------------------------------------------------------
-- 2. Database roles
-- -----------------------------------------------------------------------------
-- Three roles matching the assignment's access matrix:
--   hr_analyst      -> full read on employees (incl. salary/performance), read on sales
--   sales_analyst   -> full read on sales, NO access to salary/performance (masked view only)
--   executive       -> NO raw table access at all; aggregates-only via materialized view
--
-- NOTE on Supabase: in a hosted Supabase project these roles are normally
-- modeled as a `role` column on a `profiles` table linked to `auth.uid()`,
-- with RLS policies that check current_setting() or a helper function
-- against that column -- rather than native Postgres roles -- because
-- Supabase clients all connect through the same `anon`/`authenticated`
-- Postgres role and differentiate via JWT claims. We use native Postgres
-- roles here because this project runs against local Postgres without
-- Supabase Auth in front of it. Both approaches enforce identical access
-- rules; see DATA-GOVERNANCE.md for the JWT-claim version of these policies.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hr_analyst') THEN
        CREATE ROLE hr_analyst LOGIN PASSWORD 'hr_analyst_pw';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sales_analyst') THEN
        CREATE ROLE sales_analyst LOGIN PASSWORD 'sales_analyst_pw';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'executive') THEN
        CREATE ROLE executive LOGIN PASSWORD 'executive_pw';
    END IF;
END
$$;

GRANT CONNECT ON DATABASE databench TO hr_analyst, sales_analyst, executive;
GRANT USAGE ON SCHEMA public TO hr_analyst, sales_analyst, executive;

-- -----------------------------------------------------------------------------
-- 3. Row-Level Security
-- -----------------------------------------------------------------------------
-- RLS is enabled on both base tables. Because every role in this system gets
-- either "see everything" or "see nothing" at the ROW level (the masking is
-- at the COLUMN level, handled by views in section 4), the row-level
-- policies here are intentionally simple allow/deny gates per role. This
-- keeps row security and column security as two independently auditable
-- layers, which is the pattern documented in DATA-GOVERNANCE.md.

ALTER TABLE employees ENABLE ROW LEVEL SECURITY;
ALTER TABLE sales_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE employees FORCE ROW LEVEL SECURITY;
ALTER TABLE sales_transactions FORCE ROW LEVEL SECURITY;

-- employees table: only hr_analyst may touch the base table directly.
-- sales_analyst is deliberately given NO policy (and no GRANT, see below) on
-- employees -- it must go through employees_masked_for_sales instead.
-- executive has no policy on either base table -- it must go through the
-- materialized view exec_department_summary.

CREATE POLICY hr_analyst_full_access_employees
    ON employees
    FOR SELECT
    TO hr_analyst
    USING (true);

-- sales_transactions table: hr_analyst and sales_analyst can both read sales
-- rows (sales figures are not sensitive in the same way salary is). No row
-- filtering needed -- both roles see all sales rows; what's restricted is
-- whether they can join out to salary, which is a column-level concern
-- handled by which employees view they're granted.

CREATE POLICY hr_analyst_read_sales
    ON sales_transactions
    FOR SELECT
    TO hr_analyst
    USING (true);

CREATE POLICY sales_analyst_read_sales
    ON sales_transactions
    FOR SELECT
    TO sales_analyst
    USING (true);

-- -----------------------------------------------------------------------------
-- 4. Column-level masking views
-- -----------------------------------------------------------------------------

-- Full, unmasked view -- convenience alias for hr_analyst / admin use.
CREATE VIEW employees_full AS
SELECT employee_id, full_name, email, department, job_title,
       salary, performance_score, hire_date, is_active
FROM employees;

-- Masked view for sales_analyst:
--   - email is redacted to "j***@company.com" style (first letter + mask)
--   - salary is replaced entirely by a salary_band bucket; raw salary column
--     is NOT selected at all (not just hidden -- absent from the view)
--   - performance_score is excluded entirely (sales_analyst has no
--     legitimate need for it, per the access matrix)
CREATE VIEW employees_masked_for_sales AS
SELECT
    employee_id,
    -- mask: first character of local-part + *** + fixed domain
    LEFT(SPLIT_PART(email, '@', 1), 1) || '***@company.com' AS email,
    department,
    job_title,
    CASE
        WHEN salary < 60000  THEN 'Under 60K'
        WHEN salary < 80000  THEN '60K-80K'
        WHEN salary < 100000 THEN '80K-100K'
        WHEN salary < 120000 THEN '100K-120K'
        WHEN salary < 150000 THEN '120K-150K'
        ELSE '150K+'
    END AS salary_band,
    hire_date,
    is_active
FROM employees;

COMMENT ON VIEW employees_masked_for_sales IS
    'Column-masked view for sales_analyst role: email redacted, salary bucketed into salary_band, performance_score and full_name omitted entirely.';

-- Grants: this is what actually enforces "sales_analyst cannot see salary"
-- at the database level, independent of any application code. sales_analyst
-- has NO grant on the employees base table -- only on the masked view.

GRANT SELECT ON employees TO hr_analyst;
GRANT SELECT ON employees_full TO hr_analyst;
GRANT SELECT ON sales_transactions TO hr_analyst, sales_analyst;
GRANT SELECT ON employees_masked_for_sales TO sales_analyst;
-- Deliberately NOT granting sales_analyst SELECT on `employees` directly.
-- Deliberately NOT granting executive SELECT on `employees` or
-- `sales_transactions` at all -- see section 5.

-- -----------------------------------------------------------------------------
-- 5. Executive: aggregates-only via materialized view
-- -----------------------------------------------------------------------------
-- The executive role gets NO row-level access to either base table. The only
-- thing it can query is a materialized view of pre-aggregated department-
-- level summaries. This is enforced two ways simultaneously:
--   (a) no GRANT on employees / sales_transactions for `executive`
--   (b) RLS is enabled+forced on both base tables with no policy defined
--       for `executive`, so even an accidental future GRANT would still
--       return zero rows for that role.

CREATE MATERIALIZED VIEW exec_department_summary AS
SELECT
    e.department,
    COUNT(DISTINCT e.employee_id)                       AS headcount,
    ROUND(AVG(e.salary), 2)                             AS avg_salary,
    ROUND(AVG(e.performance_score), 2)                  AS avg_performance_score,
    COUNT(DISTINCT s.transaction_id)                     AS total_sales_transactions,
    COALESCE(ROUND(SUM(s.sale_amount), 2), 0)            AS total_sales_revenue,
    COALESCE(ROUND(AVG(s.sale_amount), 2), 0)            AS avg_sale_amount
FROM employees e
LEFT JOIN sales_transactions s ON s.employee_id = e.employee_id
GROUP BY e.department
ORDER BY e.department;

CREATE UNIQUE INDEX idx_exec_summary_department ON exec_department_summary(department);

COMMENT ON MATERIALIZED VIEW exec_department_summary IS
    'Pre-aggregated, department-level only. No individual employee or transaction rows are derivable from this view. This is the ONLY object the executive role can query.';

GRANT SELECT ON exec_department_summary TO executive;

-- Refresh procedure -- materialized views go stale as base tables change.
-- In production this would run on a schedule (Supabase: pg_cron extension,
-- or a nightly Edge Function). Documented in DATA-GOVERNANCE.md.
-- Manual refresh:
--   REFRESH MATERIALIZED VIEW CONCURRENTLY exec_department_summary;
-- (CONCURRENTLY requires the unique index created above, and avoids locking
-- readers out while the refresh runs.)

-- -----------------------------------------------------------------------------
-- 6. Explicit revokes (defense in depth)
-- -----------------------------------------------------------------------------
-- Belt-and-suspenders: even though PUBLIC has no grants by default in a
-- fresh schema, explicitly revoke to make the intent unambiguous to anyone
-- auditing this file.
REVOKE ALL ON employees FROM PUBLIC;
REVOKE ALL ON sales_transactions FROM PUBLIC;
REVOKE ALL ON employees_masked_for_sales FROM PUBLIC;
REVOKE ALL ON exec_department_summary FROM PUBLIC;

REVOKE ALL ON employees FROM sales_analyst, executive;
REVOKE ALL ON sales_transactions FROM executive;
REVOKE ALL ON employees_masked_for_sales FROM hr_analyst, executive;
REVOKE ALL ON exec_department_summary FROM hr_analyst, sales_analyst;
