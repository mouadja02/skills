# Streamlit version requirements (1.50 → 1.68)

The guidance in this package targets **Streamlit 1.67.0** (November 2026); the dashboard, loading-state, and chart guidance follows the **1.68.0** release (December 2026). Many apps run older versions: a pinned `requirements.txt`, a Streamlit in Snowflake warehouse runtime, or a shared platform image. Before using a feature below, check the version the app actually runs:

```bash
python -c "import streamlit; print(streamlit.__version__)"
```

If the feature is newer than the installed version, either ask the user to upgrade (see [setting-up-streamlit-environment](../skills/setting-up-streamlit-environment/SKILL.md)) or use the fallback in the last column. To confirm a signature on the installed version, run `streamlit docs st.<command>` (1.59+) or `python -c "import streamlit as st, inspect; print(inspect.signature(st.<command>))"`.

Versions come from the [official release notes](https://docs.streamlit.io/develop/quick-reference/release-notes). Every command, parameter, and config key named here was checked against the installed 1.67.0 package, and the boundaries for `st.echarts_chart`, `st.grid`, `st.skeleton`, `persist_state`, parallel and keyed fragments, `live=`, `alt=`, side-drawer dialogs, `refresh_mode`, `wrap=`, and `select_all` were confirmed against 1.58.0 and 1.63.0. The 1.68 rows were confirmed by installing 1.67.0 and 1.68.0 side by side: the `divider`, `gap`, and `icon_size` parameters exist only on 1.68.0, and a documented `with slot.skeleton():` probe places a bare `st.line_chart` outside the container on 1.67.0 and inside it on 1.68.0.

## Layout and containers

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| `st.space` | 1.51 | Default spacing, or an empty `st.container(height=...)` |
| `width="content"` on `st.container`, `st.dataframe`, `st.data_editor` | 1.52 | Fixed pixel `width` |
| `st.dialog(icon=...)` | 1.53 | Put the icon in the dialog title |
| `on_change=` on `st.tabs`, `st.expander`, `st.popover` (lazy bodies, programmatic open/close) | 1.55 | `st.segmented_control` or `st.toggle` with an `if` |
| `st.menu_button` | 1.56 | `st.popover` with buttons |
| `st.container(autoscroll=...)` | 1.56 | Fixed-height container |
| `st.bottom` (pinned to the bottom of the app) | 1.57 | Place content last in the script |
| `st.pagination` | 1.58 | `st.number_input` or `st.segmented_control` page picker |
| `type="compact"` on `st.expander` and `st.status` | 1.58 | Default style |
| `st.skeleton` | 1.59 | `st.empty()` placeholder or `st.spinner` |
| `st.set_page_config(initial_sidebar_state="locked")` | 1.59 | `"expanded"` |
| `st.tabs(height=...)`, integer `gap` on `st.columns` | 1.60 | Fixed-height containers inside tabs; keyword gaps |
| `wrap=` on columns, horizontal containers, buttons, checkbox, toggle, multiselect (more elements in 1.63) | 1.62 | Default wrapping |
| `type="step"` timelines on `st.expander` and `st.status` | 1.63 | Plain `st.status` with `st.write` lines |
| `st.dialog(position="left" / "right")` side drawers | 1.65 | Centered `st.dialog` |
| `st.grid` | 1.67 | `st.columns` rows or `st.container(horizontal=True)` |
| Integer pixel `width` on `st.dialog` | 1.67 | `"small"`, `"medium"`, or `"large"` |
| `with st.skeleton():` fills its slot (bare `st.*` calls inside a `with slot.skeleton():` block land in `slot`), labels a cached function's spinner text, and standalone skeletons keep the previous content mounted | 1.68 | Reserve `slot = st.container()` and write to it explicitly (`slot.line_chart(...)`) |
| `divider=` on `st.columns`, `gap=` on `st.divider`, `icon_size=` on `st.logo` | 1.68 | `st.divider()` between columns; default spacing and logo size |

## Widgets and input

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| `st.datetime_input` | 1.52 | `st.date_input` plus `st.time_input` |
| Callable `data` on `st.download_button` (generated on click) | 1.52 | Precompute the bytes |
| `st.chat_input(accept_audio=True)` | 1.52 | `st.audio_input` |
| `st.button(icon_position=...)` | 1.53 | Icon on the left |
| `bind="query-params"` on most non-trigger widgets | 1.55 | Read and write `st.query_params` by hand |
| `filter_mode=` on `st.selectbox` and `st.multiselect` | 1.56 | Default filtering |
| `required=` on `st.pills` and `st.segmented_control` | 1.56 | Validate `None` yourself |
| `st.link_button(on_click=...)` | 1.56 | Button callback plus `st.markdown` link |
| `st.chat_input(height=...)` | 1.56 | Default height |
| File-type shortcuts `"image"`, `"audio"`, `"video"`, `"document"` | 1.56 | Explicit extension lists |
| `persist_state=` (keep a widget's value when it is not rendered) | 1.59 | Copy the value into a non-widget Session State key |
| `st.chat_input(submit_mode=...)`, pasted files | 1.59 | Default submit behavior |
| `st.text_input(type=..., validate=...)` | 1.62 | Validate after submit |
| `on_change="ignore"` (update a widget without a rerun) | 1.63 (slider, text input); 1.64–1.66 (most other widgets) | `st.form` |
| `st.multiselect(select_all=...)` | 1.63 | Add an "All" option |
| `st.text_input(live=True)` (commit while typing) | 1.64 | `streamlit-keyup` component |
| `required=` on `st.text_input` and `st.number_input` | 1.65 | Validate in the form submit handler |
| `required=` on date, time, datetime, text area, and selectbox; `st.selectbox(icon=...)` | 1.67 | Validate in the submit handler |

## Data, charts, and media

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| `st.column_config.MultiselectColumn`, `st.bar_chart(sort=...)` | 1.50 | `ListColumn`; sort the dataframe |
| `st.metric(delta_arrow=...)`, `placeholder=` on dataframes | 1.52 | Default arrows; fill nulls before display |
| `st.metric(delta_description=...)` | 1.55 | Caption under the metric |
| `height`/`width` on `st.table` (1.55), `hide_index`/`hide_header` on `st.table` (1.56) | 1.55 / 1.56 | `st.dataframe` |
| `st.dataframe(selection_default=...)` programmatic selections, `"single-row-required"` mode, `AudioColumn`, `VideoColumn` | 1.56 | Selection events only |
| `st.column_config.ButtonColumn`, `MarkdownColumn`, `st.mermaid_chart` | 1.59 | Row selections; `TextColumn`; `st.graphviz_chart` |
| `st.dataframe(lazy=...)` and Polars `LazyFrame` | 1.61 | Paginate or sample before display |
| `st.metric(icon=...)` | 1.61 | Icon in the label (`:material/...:`) |
| `st.echarts_chart` | 1.64 | Built-in charts or `st.altair_chart` (see [charts fallbacks](../skills/displaying-streamlit-data/references/charts.md#fallbacks-for-streamlit--164-no-stecharts_chart)) |
| Keyword-only `alt=` on charts, images, media, dataframes, tables, iframes | 1.65 | Caption next to the element |
| `st.echarts_chart(on_select=...)`, `"duration"` format on `NumberColumn` | 1.67 | Altair selections; format strings |
| `client.disableDataExport` config | 1.60 | None |

## Text and Markdown

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| `text_alignment=` on text elements, `st.html(unsafe_allow_javascript=...)`, `st.badge(help=...)` | 1.52 | Default alignment |
| Arbitrary CSS colors in Markdown, `st.markdown(width="auto")` | 1.55 | Named palette colors |
| `st.iframe` (replaces `st.components.v1.html` / `iframe`) | 1.56 | `st.components.v1.iframe` on old versions only |
| `:shimmer[...]` directive, `title=` on `st.info` / `st.success` / `st.warning` / `st.error` | 1.57 | Bold first line |
| Mermaid in `st.markdown`, `st.markdown(anchors=...)` | 1.59 | `st.graphviz_chart` |
| `icon=` on `st.title`, `st.header`, `st.subheader` | 1.63 | `:material/...:` in the text |

## Navigation, state, and execution

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| Query parameters in `st.switch_page` and `st.page_link` | 1.52 | Set `st.query_params` after switching |
| Session-scoped caches, `st.cache_resource(on_release=...)` | 1.53 | Session State for per-session data |
| `st.Page(visibility=...)` (routable but hidden) | 1.55 | Conditional page list |
| External URLs in `st.Page`, `st.navigation(expanded=...)` | 1.56 | `st.page_link` to the URL |
| `@st.fragment(parallel=True)` | 1.58 | Sequential fragments |
| Fragments writing to containers defined outside them | 1.59 | Render inside the fragment |
| `refresh_mode="background"` on caches | 1.61 | Plain `ttl` |
| `@st.fragment(key=...)` with `st.rerun("name")`; `st.rerun()` / `st.switch_page()` inside callbacks | 1.63 | Full-app `st.rerun()` after the callback |
| `async def` app code and cached async functions | 1.64 | Run the coroutine with `asyncio.run` |
| `st.cache_data(max_size=...)`, `server.maxCacheDataSize` | 1.67 | `max_entries` |
| `help=` on `st.Page` | 1.67 | Caption on the page |

## Auth, server, testing, and tooling

| Feature | Since | Fallback on older versions |
|---------|-------|----------------------------|
| `st.user.tokens`, provider logout in `st.logout` | 1.53 | Read identity claims only |
| `st.App` ASGI entry point (experimental in 1.53, default Starlette/Uvicorn server in 1.57, `App.run()` in 1.59) | 1.53 / 1.57 / 1.59 | `streamlit run` with a separate API service |
| `streamlit skills` CLI | 1.58 | Install skills manually |
| `streamlit docs <command>` | 1.59 | `help(st.<command>)` |
| `server.enableAgentApi` (experimental HTTP/MCP agent access) | 1.67 | `st.testing.v1.AppTest` |
| `AppTest` support for forms, `data_editor`, `st.user`, `st.context` | 1.66–1.67 | Assert on Session State instead |

## Theming

| Feature | Since |
|---------|-------|
| Custom `[theme.light]` and `[theme.dark]` in one app, reusable `theme.base` files, `codeTextColor`, `linkColor` | 1.51 |
| `chartDivergingColors` | 1.54 |
| `metricValueFontSize`, `metricValueFontWeight`; light/dark toggle moved to the main menu | 1.55 |
| Separate chart palettes for light, dark, and sidebar; font weights in steps of 50 | 1.62 |
| `dataframeHeaderTextColor` | 1.65 |
| `paddingTop`, `paddingBottom` (with sidebar overrides) | 1.66 |
| Refreshed default light and dark themes (widget and sidebar borders on by default) | 1.67 |

## Removed or breaking (upgrade checklist)

When upgrading an older app, search for these and replace them:

| Removed or changed | Since | Replacement |
|--------------------|-------|-------------|
| Python 3.9 support | 1.51 | Python 3.10+ (3.11+ from 1.66) |
| `st.bokeh_chart` | 1.52 | `streamlit-bokeh` component |
| `st.experimental_get_query_params`, `st.experimental_set_query_params`, `st.experimental_user` | 1.54 | `st.query_params`, `st.user` |
| `use_container_width`, `spec`, `sharing` on `st.plotly_chart` / `st.vega_lite_chart`; `_get_websocket_headers` | 1.57 | `width="stretch"`; `st.context.headers` |
| `element.add_rows`, LangChain callback handler | 1.58 | Rebuild the element; your own streaming UI |
| Snowpark connection type | 1.59 | `st.connection("snowflake")` and `.session()` |
| `use_column_width` on `st.image` | 1.61 | `width=` |
| `st.cache`; `st.pyplot()` without a figure; `savefig` kwargs to `st.pyplot` | 1.62 | `st.cache_data` / `st.cache_resource`; pass the figure; `st.image` |
| `st.rerun()` / `st.switch_page()` were ignored in callbacks and now take effect | 1.63 | Remove workarounds that relied on the old behavior |
| `mapbox.token` config | 1.64 | `MAPBOX_API_KEY` environment variable |
| `AppTest.query_params` returns strings for single values | 1.65 | Compare with `"1"` instead of `["1"]` |
| Python 3.10 support; `section[data-testid="stMain"]` CSS selectors | 1.66 | Python 3.11+; drop the tag from custom selectors |
