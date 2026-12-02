# Streamlit UI/UX review checklist

Use this checklist to review or polish an existing Streamlit app. Work top to bottom: earlier sections change what the user understands and can do, later sections refine how it looks. Each item names the sub-skill that holds the fix. Report findings in this order: issues that block a task, issues that slow the user down, then polish.

## 1. Purpose and first impression

- [ ] The first screen says what the app is for in one line (title plus a `st.caption` or short sentence), not a paragraph of instructions.
- [ ] `st.set_page_config` sets a specific `page_title`, a Material `page_icon`, and `layout="wide"` only when the content needs width (dashboards, wide tables). → [improving-streamlit-design](../skills/improving-streamlit-design/SKILL.md)
- [ ] The app opens on useful defaults (a sensible date range, the most common filter, sample data) instead of an empty page that waits for input.
- [ ] Empty states explain what to do next: "Upload a CSV to start" with the uploader right there, or a short list of suggestions (chat apps show suggestion chips before the first message). → [building-streamlit-chat-ui](../skills/building-streamlit-chat-ui/SKILL.md)

## 2. Information hierarchy

- [ ] One `st.title` per page; sections use `st.header`/`st.subheader` in order, without skipped levels.
- [ ] The most important numbers come first: a KPI row with `st.metric(..., border=True)` above charts, charts above detail tables. → [building-streamlit-dashboards](../skills/building-streamlit-dashboards/SKILL.md)
- [ ] Secondary details live in progressive disclosure: `st.expander`, `st.popover`, a side-drawer `st.dialog(position="right")`, or a "details" tab, not on the main surface. → [using-streamlit-layouts](../skills/using-streamlit-layouts/SKILL.md)
- [ ] The sidebar holds navigation and global filters only; results stay in the main area.

## 3. Inputs and controls

- [ ] Each choice uses the right widget for its option count: segmented control or pills for about 2–5 options, selectbox or multiselect for more, toggle for settings that apply immediately, checkbox inside forms. → [choosing-streamlit-selection-widgets](../skills/choosing-streamlit-selection-widgets/SKILL.md)
- [ ] Inputs that feed expensive work are batched in an `st.form`, or use `on_change="ignore"` where dependent options must still update.
- [ ] Every input has a real, sentence-case label (hide it visually with `label_visibility="collapsed"` when needed, never pass an empty string). → [making-streamlit-apps-accessible](../skills/making-streamlit-apps-accessible/SKILL.md)
- [ ] Required fields use `required=True` and invalid input is caught with widget validation (`type=`, `validate=`, `min_value`/`max_value`) rather than an error after submit.
- [ ] Short action lists use `st.menu_button`; row actions in a table use `st.column_config.ButtonColumn`.
- [ ] Filters or views that people share are synced to the URL with `bind="query-params"` (never for sensitive values). → [using-streamlit-session-state](../skills/using-streamlit-session-state/SKILL.md)

## 4. Feedback and system status

- [ ] Slow work never leaves a blank or jumping page: titles and filters render first, `st.skeleton` reserves the space of slow elements, and independent slow sections load in `@st.fragment(parallel=True)`. → [optimizing-streamlit-performance](../skills/optimizing-streamlit-performance/SKILL.md)
- [ ] Long multi-step work shows progress with `st.status` (or `type="step"` timelines for agent steps) or `st.progress`, not a frozen spinner.
- [ ] Confirmations use the lightest element that fits: `st.toast` for "Saved", `st.success` only when the result must stay visible, `st.caption` for metadata such as "Updated 5 minutes ago".
- [ ] Errors say what happened and what to do next ("Could not reach the warehouse. Check the connection in Settings and retry."), use `st.error(..., title=...)`, and never dump a raw traceback to end users (`client.showErrorDetails`).
- [ ] Destructive actions ask for confirmation in an `st.dialog`, and the dialog closes with `st.rerun()` after the action.

## 5. Layout and spacing

- [ ] Rows of related elements use `st.container(horizontal=True)`; repeated tiles use `st.grid`; fixed proportions use `st.columns` (at most about four content columns). → [using-streamlit-layouts](../skills/using-streamlit-layouts/SKILL.md)
- [ ] Side-by-side elements line up: `vertical_alignment="bottom"` for inputs next to buttons, and sibling cards with matching content or `height="stretch"`.
- [ ] Bordered containers group related content into cards; heavy `st.divider()` lines are removed unless they separate genuinely unrelated sections.
- [ ] The page works on a narrow screen: columns stack or use `wrap=False` deliberately, and wide tables scroll inside their container.

## 6. Visual language

- [ ] Colors, fonts, radii, and chart palettes come from `.streamlit/config.toml`, not injected CSS. → [creating-streamlit-themes](../skills/creating-streamlit-themes/SKILL.md)
- [ ] Material Symbols icons are used consistently for navigation, buttons, and section headers; emojis are rare.
- [ ] Charts on one page use one charting library and one palette, with readable axis titles and units. → [displaying-streamlit-data](../skills/displaying-streamlit-data/SKILL.md)
- [ ] Status is shown with badges (`st.badge` or `:green-badge[...]`) rather than colored paragraphs.
- [ ] Copy uses sentence case, short labels, and consistent terminology across pages.

## 7. Accessibility and inclusion

- [ ] Charts, images, maps, media, tables, and dataframes have a short keyword-only `alt=` stating the takeaway.
- [ ] Text and primary buttons meet contrast (about 4.5:1 for body text) in every appearance the app offers.
- [ ] Information is never conveyed by color alone (pair color with a label, icon, or delta sign).
- [ ] Run the full checklist in [making-streamlit-apps-accessible](../skills/making-streamlit-apps-accessible/SKILL.md) before reporting the review as done.

## 8. Trust and robustness

- [ ] Credentials come from `st.secrets`; sign-in uses `st.login`; per-user data is never stored in module-level variables.
- [ ] UI limits (max length, hidden columns, disabled widgets) are not the only protection for data; filter sensitive columns before display.
- [ ] Every page loads without exceptions and the console shows no new warnings (verify with [testing-streamlit-apps](../skills/testing-streamlit-apps/SKILL.md)).

## Sources

- [Streamlit design best practices](https://docs.streamlit.io/develop/concepts/design/best-practices)
- [App design concepts and considerations](https://docs.streamlit.io/develop/concepts/design)
- The sub-skills linked above, from the Streamlit 1.67.0 bundled skill
