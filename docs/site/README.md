# docs/site

The project's website, served by GitHub Pages. It is generated, not written: the changelog, the roadmap, the
performance tables and the wiki are read as they are, so a release does not leave the site behind.

| Folder | What it holds |
|---|---|
| [gen/](gen/README.md) | The generator: `uv run docs/site/gen/generate.py` writes `build/site/` |
| [assets/](assets/README.md) | Style sheet, scripts and fonts |
| [shots/](shots/README.md) | Screenshots of the start screen, per language |
| [i18n/](i18n/README.md) | Every sentence of the site, one file per language |
| [data/](data/README.md) | The release the site shows when GitHub does not answer |

To see it locally:

```sh
git clone --depth 1 https://github.com/adriadam10/mkw-recomp.wiki.git build/wiki
uv run docs/site/gen/generate.py --wiki build/wiki
python3 -m http.server -d build/site
```

Publishing is `.github/workflows/pages.yml`. It needs Settings > Pages > Source set to "GitHub Actions" once; a fork
also sets the repository variable `PUBLISH_SITE` to `true`. The workflow passes the Pages address to the generator, so
a domain of its own needs no change here. For search engines, add the site in Google Search Console and submit
`sitemap.xml`.

What the site does not show: the game, anything of it, or how to get or prepare a copy.
