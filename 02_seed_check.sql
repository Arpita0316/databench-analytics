-- =============================================================================
-- DataVault: Post-Seed Sanity Checks
-- =============================================================================
-- Optional. Run after seed_data.py to quickly confirm the seeded data and
-- access controls look right before diving into exploration.sql or the
-- notebook. Every check below should return a non-zero/expected result;
-- anything returning 0 rows or an unexpected count suggests seeding or
-- permissions didn't apply correctly.
-- =============================================================================

-- 1. Row counts match the assignment spec (500 employees, 1000 sales)
SELECT 'employees' AS table_name, COUNT(*) AS row_count FROM employees
UNION ALL
SELECT 'sales_transactions', COUNT(*) FROM sales_transactions;

-- 2. No NULLs in required sensitive columns (data quality check)
SELECT
    COUNT(*) FILTER (WHERE salary IS NULL)             AS null_salaries,
    COUNT(*) FILTER (WHERE performance_score IS NULL)  AS null_performance_scores,
    COUNT(*) FILTER (WHERE email IS NULL)               AS null_emails
FROM employees;

-- 3. Every sales transaction's employee_id resolves to a real employee
--    (referential integrity beyond just the FK constraint -- confirms no
--    orphaned rows slipped in before the FK was added)
SELECT COUNT(*) AS orphaned_sales
FROM sales_transactions s
LEFT JOIN employees e ON e.employee_id = s.employee_id
WHERE e.employee_id IS NULL;

-- 4. Materialized view is populated and roughly sane (headcounts sum to total)
SELECT SUM(headcount) AS total_headcount_in_summary FROM exec_department_summary;
-- Should equal the employees row_count from check #1.

-- 5. Masked view never contains an unmasked email (defense check on the SQL
--    masking rule itself, independent of the Python layer)
SELECT COUNT(*) AS unmasked_emails_found
FROM employees_masked_for_sales
WHERE email NOT LIKE '%***@company.com';
-- Should be 0.

-- 6. Masked view never exposes a 'salary' or 'performance_score' column at
--    all -- this is a metadata check, not a data check, run from psql:
--    \d employees_masked_for_sales
-- (Cannot be expressed as a SELECT; left as a manual psql command.)
