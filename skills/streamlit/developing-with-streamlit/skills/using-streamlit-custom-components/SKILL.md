---
name: using-streamlit-custom-components
description: >-
  Use when Streamlit's core API seems to lack a feature and a third-party community component might fill the gap — first checking for a native replacement, then finding, vetting, installing, and wiring up a community component.
version: "2.0.0"
license: Apache-2.0
source: "https://github.com/streamlit/streamlit"
attribution: "streamlit/streamlit by Streamlit"
---

> **Attribution:** Sourced from [streamlit/agent-skills](https://github.com/streamlit/agent-skills) and the [`developing-with-streamlit` skill bundled with Streamlit 1.67.0](https://github.com/streamlit/streamlit/tree/1.67.0/lib/streamlit/.agents/skills/developing-with-streamlit) by [Streamlit](https://streamlit.io), licensed Apache-2.0. Modified for this collection.

# Streamlit custom components

## When to Use

- A request mentions a community package (aggrid, folium, option-menu, keyup, echarts, extras)
- Modernizing an app that uses components Streamlit now replaces natively
- Evaluating whether a component is maintained and safe to adopt

Custom components are Python packages, mostly from the community, that add UI Streamlit does not ship.

## Prefer a native equivalent

Most community components are not maintained by Streamlit. They can break on Streamlit upgrades and often miss theming, accessibility, and performance work that ships in core. Do not add one, and do not build a custom component, to recreate a native command.

| Instead of | Use |
| --- | --- |
| `streamlit-autorefresh` (`st_autorefresh`) | `@st.fragment(run_every=...)` on the section that should refresh. That reruns only the fragment, not the whole app. Do not loop the script. |
| `streamlit-aggrid` | `st.dataframe` for sorting, search, and formatting, or `st.data_editor` for editing. `column_config` sets formats and editors. See `skills/displaying-streamlit-data/SKILL.md`. |
| `streamlit-folium` (`st_folium`) | `st.map` for latitude/longitude points, or `st.pydeck_chart` for deck.gl maps. |
| `streamlit-option-menu` | `st.navigation` when the menu switches app sections; `st.segmented_control` when it switches views within one page. |
| `extra-streamlit-components` (`CookieManager`) | `st.context.cookies` to read the initial request. `st.App` middleware can set a cookie on an HTTP response, not after a widget interaction. See `skills/configuring-streamlit-server/SKILL.md`. |
| `streamlit-searchbox` | `st.selectbox` to pick from a known list of moderate size (see High-cardinality options (`skills/choosing-streamlit-selection-widgets/SKILL.md`, section "high cardinality options")); `st.text_input(..., type="search", live=True)` to filter results rendered below it. Put the text input in a `@st.fragment` when the rest of the page should stay put. |
| `streamlit-echarts` | `st.echarts_chart` for a JSON-compatible option, JSON string, or `pyecharts` chart. See `skills/displaying-streamlit-data/references/charts.md` (section "apache echarts"). |
| `streamlit-keyup` (`st_keyup`) | `st.text_input(..., live=True)`, inside a `@st.fragment` when the rest of the page should stay put. |
| `streamlit-bokeh` | A Vega-based chart or `st.echarts_chart` for a new chart. Keep `streamlit-bokeh` for an existing Bokeh figure. |

Use the package only when the native command does not cover the behavior:

- **AgGrid** — per-column filter menus, row grouping, or custom cell renderers that `column_config` cannot express. Search and lazy-loading limits are in `skills/displaying-streamlit-data/SKILL.md`. When hiding non-matching rows is enough, filter in Python with separate widgets. For pivot tables, use `streamlit-pivot-table`.
- **Folium** — a Folium map or Leaflet behavior that `st.map` and `st.pydeck_chart` do not provide.
- **Cookies** — `st.context.cookies` is read-only and reflects the initial request. `st.App` middleware can set cookies on HTTP responses, not after a widget interaction. Use a cookie component only when the script must read or change cookies after the page loads; for sign-in, prefer `st.login`.
- **Search suggestions** — a dropdown of suggestions computed in Python as the user types (`streamlit-searchbox`). `st.text_input` returns the typed text and has no suggestion list.
- **ECharts** — JavaScript callbacks (`JsCode`, `formatter` functions, `custom` series), GeoJSON map registration, or ECharts GL / 3D charts. `st.echarts_chart` accepts JSON-compatible options only. See `skills/displaying-streamlit-data/references/charts.md` (section "apache echarts").
- **Bokeh** — an existing Bokeh figure. No native command renders a Bokeh object.

## Installation

Install using the PyPI package name (not the repo name—they can differ):

```bash
uv add <pypi-package-name>
```

Then import according to the component's documentation. The import name often differs from the package name too.

## Before adopting a component

- **Check maintenance** — recent commits and a current release
- **Check compatibility** — it works with the app's Streamlit version
- **Check popularity** — downloads and community usage
- **Confirm the gap** — no native command in [the mapping](#prefer-a-native-equivalent) covers the behavior

## When a component still fits

### streamlit-pivot-table

Interactive pivot tables with drag-and-drop dimensions, aggregation, and drill-down.

- **Repo:** https://github.com/streamlit/streamlit-pivot-table
- **Docs:** https://pypi.org/project/streamlit-pivot/

```bash
uv add streamlit-pivot
```

```python
import pandas as pd
from streamlit_pivot import st_pivot_table

df = pd.read_csv("sales.csv")
result = st_pivot_table(
    df,
    key="my_pivot",
    rows=["Region"],
    columns=["Year"],
    values=["Revenue"],
    aggregation={"Revenue": "sum"},
    show_totals=True,
)
```

### streamlit-extras

A collection of community utilities. Cherry-pick what you need.

- **Repo:** https://github.com/arnaudmiribel/streamlit-extras
- **Docs:** https://extras.streamlit.app/

```bash
uv add streamlit-extras
```

For pagination, use the native `st.pagination` widget instead of `streamlit_extras.pagination`.

```python
from annotated_text import annotated_text

annotated_text(
    "This ",
    ("is", "verb", "#8ef"),
    " some ",
    ("annotated", "adj", "#faa"),
    ("text", "noun", "#afa"),
)
```

### streamlit-aggrid

Per-column filter menus, row grouping, and custom cell renderers beyond `column_config`. Use `streamlit-pivot-table` for pivot tables. Sorting, search, and formatting belong on `st.dataframe`. Editing belongs on `st.data_editor`.

- **Repo:** https://github.com/PablocFonseca/streamlit-aggrid
- **Docs:** https://pypi.org/project/streamlit-aggrid/

```bash
uv add streamlit-aggrid
```

### streamlit-folium

Folium and Leaflet behavior that `st.map` and `st.pydeck_chart` do not provide.

- **Repo:** https://github.com/randyzwitch/streamlit-folium
- **Docs:** https://folium.streamlit.app/

```bash
uv add streamlit-folium
```

## Discover more

Browse the custom component gallery: https://streamlit.io/components

Filter by category, popularity, and recency to find custom components for your use case.

## What are custom components?

Custom components are standalone Python libraries that add features not in Streamlit's core API. They're built by the community and can be installed like any Python package.

## Use with caution

Components are not maintained by Streamlit. Before adopting:

- **Check maintenance** - Is it actively maintained? Recent commits?
- **Check compatibility** - Does it work with your Streamlit version?
- **Check popularity** - GitHub stars, downloads, community usage
- **Consider alternatives** - Can you achieve this with core Streamlit?

Custom components can break when Streamlit updates, so prefer core features when possible.

## More community components

These entries come from the earlier edition of this skill. Check the native-equivalent table above first: several packages here are only needed on older Streamlit versions.

### streamlit-keyup

> **Streamlit 1.64+:** use `st.text_input(..., live=True)` instead. Keep `streamlit-keyup` only for apps pinned below 1.64.

Text input that fires on every keystroke instead of waiting for enter/blur. Useful for live search.

- **Repo:** https://github.com/blackary/streamlit-keyup
- **Docs:** https://pypi.org/project/streamlit-keyup/

```bash
uv add streamlit-keyup
```

```python
from st_keyup import st_keyup

query = st_keyup("Search", debounce=300)  # 300ms debounce
filtered = df[df["name"].str.contains(query, case=False)]
st.dataframe(filtered)
```

### streamlit-bokeh

Official replacement for `st.bokeh_chart` (removed from Streamlit API). Maintained by Streamlit.

- **Repo:** https://github.com/streamlit/streamlit-bokeh
- **Docs:** https://pypi.org/project/streamlit-bokeh/

```bash
uv add streamlit-bokeh
```

```python
from bokeh.plotting import figure
from streamlit_bokeh import streamlit_bokeh

p = figure(title="Simple Line", x_axis_label="x", y_axis_label="y")
p.line([1, 2, 3, 4, 5], [6, 7, 2, 4, 5], line_width=2)
streamlit_bokeh(p)
```

### pygwalker

Tableau-like drag-and-drop data exploration.

- **Repo:** https://github.com/Kanaries/pygwalker
- **Docs:** https://docs.kanaries.net/pygwalker

```bash
uv add pygwalker
```

```python
import pygwalker as pyg

pyg.walk(df, env="Streamlit")
```

### More streamlit-extras examples

A collection of community utilities. Cherry-pick what you need.

- **Repo:** https://github.com/arnaudmiribel/streamlit-extras
- **Docs:** https://extras.streamlit.app/

```bash
uv add streamlit-extras
```

```python
from streamlit_extras.image_selector import image_selector

# Let users click on regions of an image
selection = image_selector(image, selections=["Region A", "Region B"])
```

```python
from streamlit_extras.vertical_slider import vertical_slider

# A vertical slider widget
value = vertical_slider("Volume", min_value=0, max_value=100, default_value=50)
```

## References

- [Components Gallery](https://streamlit.io/components)
- [Build a custom component](https://docs.streamlit.io/develop/concepts/custom-components)
