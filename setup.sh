#!/usr/bin/env bash
# =============================================================================
# DataVault setup script
# =============================================================================
# Bootstraps a local Postgres database that stands in for Supabase, applies
# the schema/roles/RLS policies, and seeds the dataset. Intended to get a new
# engineer from a fresh clone to a working, queryable database in well under
# 10 minutes on a machine that already has Python 3.10+ and PostgreSQL
# installed.
#
# Usage:
#   chmod +x setup.sh
#   ./setup.sh
#
# What this script assumes:
#   - PostgreSQL is installed and the `postgres` superuser exists.
#   - You can run commands as the `postgres` OS/DB user (this script uses
#     `sudo -u postgres` on Linux; on macOS with Postgres.app or Homebrew,
#     comment out the `sudo -u postgres` prefix and run the psql commands as
#     your own user instead, since those installs usually make YOU the
#     superuser already).
#   - Python 3.10+ and pip are available.
#
# If you already have a Supabase project instead of wanting a local stand-in,
# skip this script and see README.md "Connecting to real Supabase" instead --
# you'd run the same /queries/01_schema_and_roles.sql in the Supabase SQL
# editor, then point analytics.py's DB_HOST/credentials at your project.
# =============================================================================

set -euo pipefail

DB_NAME="databench"
PG_SUPERUSER_PASSWORD="postgres"

# Use sudo if available and we're not already root (covers most dev machines);
# if sudo isn't installed but we ARE root (e.g. some minimal containers), fall
# back to `su postgres`, preserving argument boundaries via printf %q.
if command -v sudo >/dev/null 2>&1 && [ "$(id -u)" -ne 0 ]; then
    run_as_postgres() { sudo -u postgres "$@"; }
elif [ "$(id -u)" -eq 0 ]; then
    run_as_postgres() {
        local quoted cmd=""
        for a in "$@"; do
            printf -v quoted '%q' "$a"
            cmd="${cmd}${cmd:+ }${quoted}"
        done
        su postgres -c "$cmd"
    }
else
    run_as_postgres() { "$@"; }
fi

echo "==> [1/5] Installing Python dependencies"
pip install -r requirements.txt --break-system-packages 2>/dev/null || pip install -r requirements.txt

echo "==> [2/5] Ensuring PostgreSQL is running"
if command -v pg_lsclusters >/dev/null 2>&1; then
    if command -v sudo >/dev/null 2>&1 && [ "$(id -u)" -ne 0 ]; then
        sudo service postgresql start || true
    else
        service postgresql start || true
    fi
fi

echo "==> [3/5] Creating database '${DB_NAME}' (skips if it already exists)"
run_as_postgres psql -tc "SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}'" | grep -q 1 \
    || run_as_postgres psql -c "CREATE DATABASE ${DB_NAME};"
run_as_postgres psql -c "ALTER USER postgres PASSWORD '${PG_SUPERUSER_PASSWORD}';"

echo "==> [4/5] Applying schema, roles, RLS policies, and views"
run_as_postgres psql -d "${DB_NAME}" -f queries/01_schema_and_roles.sql

echo "==> [5/5] Generating and loading seed data (500 employees, 1000 sales)"
python3 scripts/seed_data.py

echo ""
echo "Done. Sanity-checking the result:"
run_as_postgres psql -d "${DB_NAME}" -f queries/02_seed_check.sql

echo ""
echo "Setup complete. Next steps:"
echo "  - Run the enforcement test suite:  python3 scripts/test_analytics.py"
echo "  - Open the notebook:               jupyter notebook notebooks/databench_analysis.ipynb"
echo "  - Explore the 10 SQL queries:      queries/exploration.sql"
