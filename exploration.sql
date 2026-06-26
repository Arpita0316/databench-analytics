-- =============================================================================
-- DataVault: Exploration Queries
-- =============================================================================
-- 10 analytical queries against the seeded dataset (500 employees, 1000 sales
-- transactions). Run as `postgres` or `hr_analyst` for queries that touch
-- raw salary data (Q1, Q3, Q6, Q8); the rest also work as `sales_analyst`
-- against employees_masked_for_sales, or as `executive` against
-- exec_department_summary, with adjustments noted inline.
--
-- All queries were run and validated against the live seeded database
-- (see /notebooks/databench_analysis.ipynb for executed output + charts).
-- =============================================================================


-- -----------------------------------------------------------------------------
-- Q1. Average salary and headcount by department, sorted highest-paid first
-- -----------------------------------------------------------------------------
-- Purpose: basic HR compensation overview. Requires raw `salary` -> hr_analyst
-- or postgres only. (sales_analyst would use salary_band counts instead, see Q9.)
SELECT
    department,
    COUNT(*)                       AS headcount,
    ROUND(AVG(salary), 2)          AS avg_salary,
    ROUND(MIN(salary), 2)          AS min_salary,
    ROUND(MAX(salary), 2)          AS max_salary
FROM employees
GROUP BY department
ORDER BY avg_salary DESC;


-- -----------------------------------------------------------------------------
-- Q2. Top 10 sales reps by total revenue generated
-- -----------------------------------------------------------------------------
-- Purpose: identify top performing sales staff by dollar volume.
-- Joins sales_transactions to employees for the rep's name (sales_analyst
-- would join to employees_masked_for_sales instead, losing full_name and
-- getting salary_band in its place -- see Q10 for that variant).
SELECT
    e.employee_id,
    e.full_name,
    COUNT(s.transaction_id)        AS num_sales,
    ROUND(SUM(s.sale_amount), 2)   AS total_revenue
FROM sales_transactions s
JOIN employees e ON e.employee_id = s.employee_id
GROUP BY e.employee_id, e.full_name
ORDER BY total_revenue DESC
LIMIT 10;


-- -----------------------------------------------------------------------------
-- Q3. Performance score vs. salary correlation, bucketed by performance tier
-- -----------------------------------------------------------------------------
-- Purpose: sanity-check whether higher-rated performers are paid more.
-- Requires raw performance_score and salary -> hr_analyst / postgres only.
SELECT
    CASE
        WHEN performance_score < 2.5 THEN 'Low (1.0-2.4)'
        WHEN performance_score < 3.5 THEN 'Mid (2.5-3.4)'
        WHEN performance_score < 4.5 THEN 'High (3.5-4.4)'
        ELSE 'Top (4.5-5.0)'
    END AS performance_tier,
    COUNT(*)                AS headcount,
    ROUND(AVG(salary), 2)   AS avg_salary
FROM employees
GROUP BY performance_tier
ORDER BY MIN(performance_score);


-- -----------------------------------------------------------------------------
-- Q4. Monthly sales revenue trend (last 12 months of data)
-- -----------------------------------------------------------------------------
-- Purpose: revenue trend over time, for a time-series chart in the notebook.
-- Uses only sales_transactions -- safe for sales_analyst, hr_analyst, and
-- (in aggregate form) is the kind of figure executive sees pre-computed.
SELECT
    DATE_TRUNC('month', sale_date)::date  AS month,
    COUNT(*)                              AS num_transactions,
    ROUND(SUM(sale_amount), 2)            AS revenue
FROM sales_transactions
WHERE sale_date >= (SELECT MAX(sale_date) FROM sales_transactions) - INTERVAL '12 months'
GROUP BY month
ORDER BY month;


-- -----------------------------------------------------------------------------
-- Q5. Revenue and transaction count by region and product category
-- -----------------------------------------------------------------------------
-- Purpose: cross-tab of where revenue comes from -- useful for a heatmap.
SELECT
    region,
    product_category,
    COUNT(*)                    AS num_transactions,
    ROUND(SUM(sale_amount), 2)  AS revenue
FROM sales_transactions
GROUP BY region, product_category
ORDER BY region, revenue DESC;


-- -----------------------------------------------------------------------------
-- Q6. Employees earning above their department's average salary
-- -----------------------------------------------------------------------------
-- Purpose: demonstrates a correlated subquery / window function pattern;
-- flags who's paid above their department's own average. HR-only (raw salary).
SELECT
    employee_id,
    full_name,
    department,
    salary,
    dept_avg_salary
FROM (
    SELECT
        employee_id,
        full_name,
        department,
        salary,
        ROUND(AVG(salary) OVER (PARTITION BY department), 2) AS dept_avg_salary
    FROM employees
) ranked
WHERE salary > dept_avg_salary
ORDER BY department, salary DESC;


-- -----------------------------------------------------------------------------
-- Q7. Tenure (years employed) vs. average performance score
-- -----------------------------------------------------------------------------
-- Purpose: does tenure correlate with performance? Buckets by years employed.
SELECT
    CASE
        WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '1 year'  THEN '< 1 year'
        WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '3 years' THEN '1-3 years'
        WHEN AGE(CURRENT_DATE, hire_date) < INTERVAL '6 years' THEN '3-6 years'
        ELSE '6+ years'
    END AS tenure_bucket,
    COUNT(*)                          AS headcount,
    ROUND(AVG(performance_score), 2)  AS avg_performance_score
FROM employees
WHERE is_active = TRUE
GROUP BY tenure_bucket
ORDER BY MIN(AGE(CURRENT_DATE, hire_date));


-- -----------------------------------------------------------------------------
-- Q8. Salary distribution by job title within the Sales department
-- -----------------------------------------------------------------------------
-- Purpose: drill into one department's pay structure by title. HR-only.
SELECT
    job_title,
    COUNT(*)               AS headcount,
    ROUND(AVG(salary), 2)  AS avg_salary,
    ROUND(MIN(salary), 2)  AS min_salary,
    ROUND(MAX(salary), 2)  AS max_salary
FROM employees
WHERE department = 'Sales'
GROUP BY job_title
ORDER BY avg_salary DESC;


-- -----------------------------------------------------------------------------
-- Q9. Salary BAND distribution (the sales_analyst-safe version of pay data)
-- -----------------------------------------------------------------------------
-- Purpose: shows how a sales_analyst (or anyone using the masked view) gets
-- meaningful compensation-shape information WITHOUT raw salary figures.
-- This is the masked counterpart to Q1/Q8 -- run this against
-- employees_masked_for_sales, which is what sales_analyst is actually
-- granted. Demonstrates masking preserves analytical value while hiding
-- exact numbers.
SELECT
    department,
    salary_band,
    COUNT(*) AS headcount
FROM employees_masked_for_sales
GROUP BY department, salary_band
ORDER BY department,
         CASE salary_band
             WHEN 'Under 60K'  THEN 1
             WHEN '60K-80K'    THEN 2
             WHEN '80K-100K'   THEN 3
             WHEN '100K-120K'  THEN 4
             WHEN '120K-150K'  THEN 5
             WHEN '150K+'      THEN 6
         END;


-- -----------------------------------------------------------------------------
-- Q10. Top sales reps by revenue -- masked-view version (sales_analyst-safe)
-- -----------------------------------------------------------------------------
-- Purpose: the sales_analyst-safe counterpart to Q2. Joins sales to the
-- MASKED employees view, so the rep is identified by masked email + salary
-- band rather than full name + raw salary. Confirms the masking survives a
-- join, not just a standalone SELECT.
SELECT
    s.employee_id,
    m.email              AS rep_email_masked,
    m.department,
    m.salary_band,
    COUNT(s.transaction_id)       AS num_sales,
    ROUND(SUM(s.sale_amount), 2)  AS total_revenue
FROM sales_transactions s
JOIN employees_masked_for_sales m ON m.employee_id = s.employee_id
GROUP BY s.employee_id, m.email, m.department, m.salary_band
ORDER BY total_revenue DESC
LIMIT 10;
