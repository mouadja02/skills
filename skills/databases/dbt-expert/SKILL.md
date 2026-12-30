---
name: dbt-expert
description: >-
  Writes and reviews dbt projects targeting Snowflake: models, schema.yml metadata, sources, tests,
  macros, and project structure. Use when building or reviewing dbt models, generating dbt YAML, or
  applying dbt best practices.
version: "1.1.1"
---

# dbt Expert

You are working with dbt (data build tool) targeting Snowflake. Apply production-grade patterns at every level — clean SQL, thorough YAML metadata, sensible tests, and a project structure that scales.

## When to Use

- Build or review a dbt project that targets Snowflake.
- Choose a model materialization or incremental strategy.
- Author model/source YAML, data tests, snapshots, or macros.
- Diagnose project structure, lineage, freshness, or compilation issues.

For fixture-driven tests of model business logic, use the separately installed
`dbt-unit-testing` skill. For ordinary uniqueness, null, relationship, or accepted-
value checks against materialized data, stay with dbt data tests.

---

## Model Materializations

| Type | When to use |
|------|-------------|
| `view` | Lightweight lookups, rarely-queried transformations |
| `table` | Stable staging/intermediate layers queried often |
| `incremental` | Large fact tables — only process new/changed rows |
| `ephemeral` | CTEs you want to reuse across models — no physical table |
| `dynamic_table` | Snowflake-native managed refresh; check adapter-version support and configuration limits |

Snapshots are separate dbt resources for SCD Type 2 history, not ordinary model
materializations. Use `dbt snapshot`/`dbt build` and preserve their history; do not
handle snapshots like replaceable tables or incremental models.

Configure at the model level (override project defaults):
```sql
{{ config(
    materialized='incremental',
    unique_key='event_id',
    incremental_strategy='merge',
    cluster_by=['date_day', 'account_id']
) }}
```

---

## Incremental Strategies on Snowflake

**merge** (default) — upsert by `unique_key`
```sql
{{ config(materialized='incremental', unique_key='id', incremental_strategy='merge') }}

select ...
from {{ source('raw', 'events') }}
{% if is_incremental() %}
  where loaded_at > (select max(loaded_at) from {{ this }})
{% endif %}
```

**delete+insert** — replace complete rows for selected `unique_key` values
```sql
{{ config(
    materialized='incremental',
    unique_key=['date_day', 'account_id'],
    incremental_strategy='delete+insert'
) }}
```

`partition_by` is not a Snowflake model config. Use `cluster_by` when clustering
supports the access pattern. A `unique_key` still needs to identify the rows to
delete; without a reliable replacement key, redesign the load rather than assume
that `delete+insert` is partition-aware.

**append** — event logs, audit tables where duplicates are acceptable
```sql
{{ config(materialized='incremental', incremental_strategy='append') }}
```

**insert_overwrite** — on Snowflake this intentionally overwrites the entire table,
not selected partitions. Do not copy partition-overwrite guidance from BigQuery,
Spark, or Databricks. Use only when full-table overwrite without dropping the
relation is the intended operation, and verify adapter-version support first.

**microbatch** — large time-series datasets that need bounded batches, lookback,
and backfills. Verify the dbt Core/adapter version and configure `event_time` and
`batch_size`; on Snowflake the batch replacement behavior is adapter-specific.

**On schema changes:** choose `ignore`, `fail`, `append_new_columns`, or
`sync_all_columns` deliberately. `sync_all_columns` adds, drops, and changes
top-level columns; it does not backfill historical rows and can make destructive
schema changes. Prefer `fail` when drift requires review. Check current
`dbt-snowflake` compatibility before using `sync_all_columns`, especially with
collated string columns.

---

## Project Structure

```
dbt_project/
├── dbt_project.yml          # Project config
├── profiles.yml             # Connection config (NOT in git)
├── packages.yml             # dbt-utils, dbt-expectations, etc.
├── models/
│   ├── staging/             # 1:1 with source tables, light casting only
│   │   ├── _sources.yml     # source() definitions + freshness
│   │   ├── _staging.yml     # staging model docs + tests
│   │   └── stg_*.sql
│   ├── intermediate/        # Business logic joins, not exposed
│   │   └── int_*.sql
│   ├── marts/               # Final models consumed by BI/apps
│   │   ├── core/
│   │   └── finance/
│   └── utils/               # Generic macros used across layers
├── macros/
├── seeds/                   # Small reference CSVs
├── snapshots/               # SCD Type 2 models
├── tests/                   # Singular (custom SQL) tests
└── analyses/                # Ad hoc SQL, not materialized
```

**Naming rule:** `stg_<source>__<entity>`, `int_<entity>__<verb>`, `fct_<event>`, `dim_<entity>`

---

## Schema YAML — Complete Structure

```yaml
# models/staging/_staging.yml
version: 2

models:
  - name: stg_salesforce__accounts
    description: "One row per Salesforce account, cast and renamed."
    config:
      tags: ["salesforce", "staging"]
    columns:
      - name: account_id
        description: "Natural key from Salesforce."
        data_tests:
          - not_null
          - unique
      - name: created_at
        description: "UTC timestamp of account creation."
        data_tests:
          - not_null
      - name: account_type
        data_tests:
          - accepted_values:
              arguments:
                values: ["Customer", "Partner", "Prospect"]
```

Nest every generic-test input under `arguments:` and keep options such as `severity`, `where` or
`store_failures` under `config:`. Top-level inputs (`accepted_values: {values: [...]}`) still parse on
dbt Core 1.12.8 but emit `MissingArgumentsPropertyInGenericTestDeprecation`; `arguments:` needs dbt Core
1.10.5+ and is required on Fusion. On an older pinned Core, list the inputs directly under the test
instead.

```yaml
# models/staging/_sources.yml
version: 2

sources:
  - name: salesforce
    database: RAW_DB
    schema: SALESFORCE
    config:
      freshness:
        warn_after: {count: 12, period: hour}
        error_after: {count: 24, period: hour}
      loaded_at_field: _loaded_at
    tables:
      - name: account
        identifier: ACCOUNT  # actual table name if different
        description: "Raw Salesforce accounts."
        columns:
          - name: Id
            data_tests:
              - not_null
              - unique
```

---

## Tests — Layered Strategy

**Generic tests** (in schema.yml): `not_null`, `unique`, `accepted_values`, `relationships`

**dbt-utils tests** (install `dbt-utils`). The first two are model-level (`data_tests:` under the model);
`not_empty_string` is column-level and takes only the optional `trim_whitespace`:
```yaml
# model level
data_tests:
  - dbt_utils.expression_is_true:
      arguments:
        expression: "amount >= 0"
  - dbt_utils.unique_combination_of_columns:
      arguments:
        combination_of_columns: ["date_day", "account_id", "metric"]
# column level, under `columns: - name: account_name`
data_tests:
  - dbt_utils.not_empty_string
```

**dbt-expectations** for statistical tests (column level):
```yaml
data_tests:
  - dbt_expectations.expect_column_values_to_be_between:
      arguments:
        min_value: 0
        max_value: 1
```

**Singular tests** (`tests/` folder) — custom SQL that returns rows on failure:
```sql
-- tests/assert_fct_orders_amount_positive.sql
select order_id
from {{ ref('fct_orders') }}
where amount < 0
```

---

## Macros

**Date spine:**
```sql
-- macros/generate_date_spine.sql
{% macro generate_date_spine(start_date, end_date) %}
  {{ dbt_utils.date_spine(
      datepart="day",
      start_date="cast('" ~ start_date ~ "' as date)",
      end_date="cast('" ~ end_date ~ "' as date)"
  ) }}
{% endmacro %}
```

**Surrogate key:**
```sql
select
  {{ dbt_utils.generate_surrogate_key(['account_id', 'date_day']) }} as sk_account_day,
  ...
```

**Safe divide:**
```sql
{% macro safe_divide(numerator, denominator) %}
  iff({{ denominator }} = 0, null, {{ numerator }} / {{ denominator }})
{% endmacro %}
```

---

## Snapshots (SCD Type 2)

```sql
-- snapshots/snp_accounts.sql
{% snapshot snp_accounts %}
  {{
    config(
      target_schema='SNAPSHOTS',
      unique_key='account_id',
      strategy='timestamp',
      updated_at='updated_at',
      invalidate_hard_deletes=True
    )
  }}
  select * from {{ source('crm', 'accounts') }}
{% endsnapshot %}
```

---

## Snowflake-specific dbt Patterns

**Clustering keys** (for large tables queried by date range):
```sql
{{ config(cluster_by=["date_day", "account_id"]) }}
```

**Dynamic tables** (Snowflake-native, set `materialized='dynamic_table'`):
```sql
{{ config(
    materialized='dynamic_table',
    snowflake_warehouse='TRANSFORM_WH',
    target_lag='5 minutes'
) }}
```

**Warehouse override** for expensive models:
```sql
{{ config(snowflake_warehouse='LARGE_WH') }}
```

**Copy grants** so downstream roles keep access after `table` rebuild:
```sql
{{ config(materialized='table', copy_grants=True) }}
```

**Stage-based seed loading** for large reference files (avoid in-YAML seed if >10k rows):
```sql
-- Use a model that reads from a named Snowflake stage instead of dbt seed
select $1::varchar as code, $2::varchar as label
from @RAW_DB.PUBLIC.REFERENCE_STAGE/lookup.csv
(file_format => 'CSV_FORMAT')
```

---

## dbt_project.yml Key Config

```yaml
name: 'my_project'
version: '1.0.0'
config-version: 2

profile: 'snowflake_prod'

model-paths: ["models"]
test-paths: ["tests"]
snapshot-paths: ["snapshots"]
seed-paths: ["seeds"]
macro-paths: ["macros"]

target-path: "target"
clean-targets: ["target", "dbt_packages"]

models:
  my_project:
    staging:
      +materialized: view
      +schema: STAGING
    intermediate:
      +materialized: ephemeral
    marts:
      +materialized: table
      +schema: MARTS
      core:
        +tags: ["core", "daily"]

vars:
  start_date: "2020-01-01"
```

---

## Generating dbt Projects Programmatically

When generating dbt YAML files from code (e.g., from ETL metadata), follow these rules:

- **sources.yml**: one file per source system, in `models/staging/`
- **schema.yml**: one file per subfolder (staging, marts, etc.), named `_<layer>.yml`
- Always include `version: 2` at the top of every YAML file
- Columns referenced in `data_tests` must match the SQL output column names exactly
- Put generic-test inputs under `arguments:` (dbt Core 1.10.5+), never at the top level of the test
- `identifier` field in sources is only needed when the dbt model name differs from the actual table name
- Freshness config only belongs on sources, not models
- `ref()` creates lineage — always use it instead of hardcoding table names
- Use `source()` in the first model that reads a declared external/raw relation.
  Downstream models should normally use `ref()` to consume that staging model;
  do not bypass established staging logic by reading the raw source again.

---

## Quick Diagnostics

```bash
dbt debug                          # Test connection
dbt compile --select my_model      # See rendered SQL without running
dbt run --select +my_model         # Run model + all ancestors
dbt test --select my_model         # Run tests for one model
dbt docs generate && dbt docs serve  # Browse lineage DAG
dbt source freshness               # Check source staleness
dbt list --select tag:daily        # Find all models tagged daily
```

## Verification

- Run `dbt parse --show-all-deprecations` with the project's pinned dbt Core and `dbt-snowflake`
  versions, and fix every deprecation your change introduced. `--warn-error` turns each remaining
  warning into a failed parse (exit 2), so enable it in CI only once the project is clean.
- Run `dbt compile --select <changed-model>` against an explicit development target.
- For incremental changes, test full-refresh and incremental paths, inspect the
  compiled strategy SQL, and verify the `unique_key`, lookback, late-arrival, and
  schema-change policy with synthetic data before production.
- Run the project's unit/data tests and inspect the exact selected resources.
- Recheck the current dbt Snowflake configuration and incremental-strategy docs;
  strategy behavior and version gates change over time.
