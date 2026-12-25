# docs/site/gen

| File | What it does |
|---|---|
| `generate.py` | Builds every page in every language into `build/site/` (`--wiki`, `--out`, `--offline`, `--url`) |
| `pages.py` | The HTML of each page |
| `download.py` | The download page: a button for each system, checksums, how to run it, requirements |
| `home.py` | The sections of the home page |
| `chrome.py` | The header with its drop-down menus and the footer, shared by every page |
| `wiki.py` | The wiki as pages, without anything on game files |
| `mods.py` | The GameBanana mod list: names and links, no pictures |
| `seo.py` | Canonical links, share card tags, structured data and the sitemap |
| `icons.py` | The inline icons (Windows, Tux, Discord, GitHub, arrow, tick) |
| `sources.py` | Reads `CHANGELOG.md`, `docs/project/` (roadmap, performance), the wiki and the latest release |
| `inner.py` | The help, issues, changelog, how it works and contribute pages |
