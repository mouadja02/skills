# Streamlit theme templates

Ready-to-use theme templates for Streamlit apps. Each theme directory holds a demo app, and each file in
`_configs/` is a complete theme block — paste it into your app's `.streamlit/config.toml`, or adapt it into a
shared brand file and point each app's `theme.base` at it.

## Pick a theme

When several apps share a brand, put cross-app brand keys (colors, fonts, radii, borders, chart and dataframe
palettes) in one `theme.base` file and override per app. Keep app-specific layout tweaks (padding, a denser
sidebar, a one-off primary) in each app's `config.toml`. Streamlit resolves a relative `theme.base` path from the
`streamlit run` working directory, not from `config.toml`. Use dual mode only when users should control
appearance; other single-mode themes are aesthetic variants.

| Goal | Approach |
|------|----------|
| Same brand across many apps | Shared TOML/URL via `theme.base`; tweak in each app's `config.toml` |
| Locked single look | `shadcn` (light) or `vscode` (dark) |
| User can toggle light/dark | `shadcn-dual` (general) or `dense-dashboard` (compact KPI padding) |
| Snowflake-branded app | `snowflake` |

## Dual-mode themes (appearance toggle stays available)

Added from the Streamlit 1.67.0 bundled templates. They use `[theme.light]` / `[theme.dark]` sections and need
Streamlit 1.66+ (`paddingTop`, `paddingBottom`, `dataframeHeaderTextColor`).

| Theme | Modes | Primary | Notes |
|-------|-------|---------|-------|
| **shadcn-dual** | Light + dark | `#18181B` / `#71717A` | Neutral brand look with per-mode sidebars |
| **dense-dashboard** | Light + dark | `#1D4ED8` / `#2563EB` | Compact `paddingTop`/`paddingBottom` for KPI dashboards |

## Single-mode themes (locked appearance)

| Theme | Base | Primary color | Fonts |
|-------|------|---------------|-------|
| **snowflake** | Light | `#29B5E8` (cyan) | Inter, JetBrains Mono |
| **dracula** | Dark | `#BD93F9` (purple) | Fira Sans, JetBrains Mono |
| **nord** | Dark | `#88C0D0` (frost blue) | Inter, JetBrains Mono |
| **stripe** | Light | `#635BFF` (indigo) | Inter, Source Code Pro |
| **solarized-light** | Light | `#268BD2` (blue) | Source Sans 3, Source Code Pro |
| **spotify** | Dark | `#1DB954` (green) | Inter, Fira Code |
| **github** | Light | `#0969DA` (blue) | Inter, JetBrains Mono |
| **minimal** | Dark | `#6366f1` (indigo) | Inter, JetBrains Mono |
| **financial-dashboard** | Dark | `#60A5FA` (blue) | Inter, JetBrains Mono |
| **fluent** | Light | `#0078D4` (blue) | Segoe UI, Cascadia Code |
| **jupyter** | Light | `#F37626` (orange) | Source Sans 3, Source Code Pro |
| **material-ui** | Light | `#6750A4` (violet) | Roboto, Roboto Mono |
| **one-dark-pro** | Dark | `#61AFEF` (blue) | IBM Plex Sans, JetBrains Mono |
| **shadcn** | Light | `#18181B` (zinc) | Inter, JetBrains Mono |
| **ubuntu** | Light | `#E95420` (orange) | Ubuntu, Ubuntu Mono |
| **vscode** | Dark | `#0078D4` (blue) | Segoe UI, Fira Code |

The themes added from Streamlit 1.67.0 load [Google Fonts](https://fonts.google.com/) through the
`font = "<family>:<stylesheet_url>"` syntax, so they need no local font files (use self-hosted `fontFaces` where
remote fetches are blocked, as described below).

## Quick start

```bash
# Run a theme locally
cd templates/themes/spotify
uv sync
uv run streamlit run streamlit_app.py
```

## Deploying to Snowflake

Before deploying, update `snowflake.yml` with your account-specific resources:

```yaml
# Find available compute pools
SHOW COMPUTE POOLS;

# Find available external access integrations  
SHOW EXTERNAL ACCESS INTEGRATIONS;
```

Then edit `snowflake.yml` to replace the placeholders:
- `<YOUR_COMPUTE_POOL>` → e.g., `STREAMLIT_DEDICATED_POOL`
- `<YOUR_PYPI_INTEGRATION>` → e.g., `PYPI_ACCESS_INTEGRATION`
- `<FROM_CONNECTION>` values are filled from your active connection

Deploy with:
```bash
snow streamlit deploy --replace
```

## How Streamlit theming works

A custom theme requires two things:

### 1. Theme configuration in `.streamlit/config.toml`

```toml
[theme]
base = "dark"                      # "dark" or "light"
primaryColor = "#1DB954"           # Buttons, links, highlights
backgroundColor = "#121212"        # Main background
secondaryBackgroundColor = "#181818"  # Sidebar, cards
textColor = "#FFFFFF"              # Main text color
font = "Inter"                     # Body font
codeFont = "FiraCode"              # Code blocks
```

### 2. For Snowflake deployment: local font files

Snowflake doesn't allow remote URL fetches, so fonts must be bundled locally:

```toml
[server]
enableStaticServing = true         # Required for static files

[[theme.fontFaces]]
family = "Inter"
url = "app/static/Inter-Regular.ttf"   # Note: app/ prefix required
weight = 400

[[theme.fontFaces]]
family = "Inter"
url = "app/static/Inter-Bold.ttf"
weight = 700
```

Font files go in `static/` directory and are referenced with `app/static/` prefix.

### Sidebar theming (optional)

```toml
[theme.sidebar]
backgroundColor = "#181818"
secondaryBackgroundColor = "#121212"
borderColor = "#282828"
```

## Theme file structure

Each theme directory contains:

```
{theme}/
├── .streamlit/config.toml   # Theme colors and fonts
├── streamlit_app.py         # Demo app showing the theme
├── pyproject.toml           # Dependencies
├── snowflake.yml            # Snowflake deployment config
└── static/                  # Bundled font files (*.ttf)
```

## Dependencies

All themes require Python >=3.11 and use:
- `snowflake-connector-python>=3.3.0` (required — `streamlit[snowflake]` silently skips this on Python 3.12+)
- `streamlit[snowflake]>=1.54.0`
- `altair>=5.5.0`
- `pandas>=2.2.3`

## Font licensing

All bundled fonts are licensed under the [SIL Open Font License 1.1](https://openfontlicense.org/), which permits free use, redistribution, and modification:

| Font | Used by | Source |
|------|---------|--------|
| Inter | snowflake, nord, spotify, github, minimal, stripe | [github.com/rsms/inter](https://github.com/rsms/inter) |
| JetBrains Mono | snowflake, dracula, nord, github, minimal | [github.com/JetBrains/JetBrainsMono](https://github.com/JetBrains/JetBrainsMono) |
| Fira Sans | dracula | [github.com/mozilla/Fira](https://github.com/mozilla/Fira) |
| Fira Code | spotify | [github.com/tonsky/FiraCode](https://github.com/tonsky/FiraCode) |
| Source Sans 3 | solarized-light | [github.com/adobe-fonts/source-sans](https://github.com/adobe-fonts/source-sans) |
| Source Code Pro | solarized-light, stripe | [github.com/adobe-fonts/source-code-pro](https://github.com/adobe-fonts/source-code-pro) |
