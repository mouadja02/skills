<!-- Modified from skills/okf-generate/references/templates.md in open-knowledge-format/open-knowledge-format
at dfef2d1572ab. Copyright Google LLC, Apache-2.0. Changes: table template for any warehouse, template for a metric without an approved definition, pinned links. -->

# OKF v0.3 templates

Copy a template, replace each `<placeholder>`, and delete each line that you cannot fill from a source. The templates follow the v0.3 examples: timestamps and actors are quoted, path fields start with `/`, and links in the body are relative to the file.

## Concept that describes an asset

````markdown
---
type: Table
title: <Display name>
description: <One sentence that states what one row represents.>
x-okfdocs-table: "<schema>.<table>"
tags: [<tag>, <tag>]
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
sources:
  - id: <table-schema>
    resource: column export of schema <schema>, <YYYY-MM-DD>
    title: Column export
---

<One to three paragraphs: the grain (one row per X), the time range, how people use the table, and caveats such as sampling.>[^<source>]

# Schema

| Column | Type | Description |
|---|---|---|
| `<column>` | <TYPE from the export> | <What the column holds.>[^<source>] |
| `<column>` | <TYPE from the export> | Meaning not documented. |

[^<table-schema>]: Column export
````

## Concept that describes an idea

````markdown
---
type: Metric
title: <Metric name>
description: <One sentence that defines the metric.>
tags: [<tag>]
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
sources:
  - id: <policy>
    resource: /policies/<policy>.md
    title: <Document title>
---

# Definition

<What the metric measures, and the rules that define it.>[^<policy>]

The sanctioned computation is [<computation title>](../computations/<name>.md). Use it instead of a new query.

[^<policy>]: <Document title>
````

## Metric without an approved definition

Use this template when sources disagree, or when nobody approved the only definition. State each rule in words. Do not include the queries.

````markdown
---
type: Metric
title: <Metric name>
description: "<Metric name>: no approved definition, <number> definitions in use."
status: draft
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
sources:
  - id: <source-a>
    resource: <URL of the first definition>
    title: <Title>
  - id: <source-b>
    resource: <URL of the second definition>
    title: <Title>
---

# Definition

No definition is approved. Do not compute this metric until one is.

- <Team A> counts <rule in words>.[^<source-a>]
- <Team B> counts <rule in words>.[^<source-b>]

They differ in <tax, refunds, filters, time window>. <Who must decide, if a source names them.>

[^<source-a>]: <Title>
[^<source-b>]: <Title>
````

## Attested Computation

Use this template only with a computation from a sanctioned source.

````markdown
---
type: Attested Computation
title: <The value that the computation produces>
description: <One sentence.>
tags: [<tag>]
runtime: bigquery
parameters:
  - { name: <name>, type: integer, required: true }
executor:
  resource: /references/skills/<run-on-bq>.md
  receipt: [job_id, executed_sql, result]
attester:
  resource: /references/attesters/<sql-equality>.py
stale_after: "<YYYY-MM-DD at the end of the review cycle>"
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
sources:
  - id: <sanctioned-source>
    resource: <URL or /path of the approved query, model, or policy>
    title: <Title>
---

# Computation

```sql
<The sanctioned computation, copied exactly from its source. Each parameter is a bind variable such as @year.>
```

<The rules that the computation implements.>[^<sanctioned-source>]

[^<sanctioned-source>]: <Title>
````

For a working executor and attester, see `run-on-bq.md` and `sql_equality.py` in the [acme_retail sample](https://github.com/open-knowledge-format/open-knowledge-format/tree/dfef2d1572aba0f9a1b7d305f6cf02836b62cce1/bundles/acme_retail). Review that code before you use it. An attester returns a mapping with `ok` and an optional `reason`.

## Deprecated concept

Use this template to retire a concept, or to keep a short concept at the old path after a move.

````markdown
---
type: Metric
title: <Old name>
description: <One sentence that says the concept is retired and what replaces it.>
status: deprecated
superseded_by: /metrics/<replacement>.md
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
---

This concept is retired. Use [<replacement title>](<replacement>.md). <The reason for the change.>
````

## Procedure

````markdown
---
type: Playbook
title: "<Task>: <situation>"
description: <One sentence that states when to use this playbook.>
tags: [<tag>]
generated: { by: "<tool>/<model>", at: "<YYYY-MM-DDTHH:MM:SSZ>" }
---

# Trigger

<The event or condition that starts the procedure.>

# Steps

1. <Step.>
2. <Step.>
````

## Root index

````markdown
---
okf_version: "0.3"
title: <Bundle name>
description: <One sentence that states the scope of the bundle and when to use it.>
license: <SPDX expression, such as CC-BY-4.0>
---

# <Bundle name>

* [Tables](tables/index.md) - <What the directory holds.>
* [Metrics](metrics/index.md) - <What the directory holds.>
````

## Directory index

An `index.md` below the bundle root has no frontmatter.

````markdown
# Tables

* [Orders](orders.md) - One row per completed customer order.
````

## Log

A `log.md` has no frontmatter.

````markdown
# Bundle history

## <YYYY-MM-DD>

* **Creation**: Added [Orders](tables/orders.md) from the column export.
````
