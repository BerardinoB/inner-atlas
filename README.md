# Inner Atlas

A static site where visitors ask questions about psychology and human behaviour, in English or
Italian. Live at **https://berardinobarile.it/inner-atlas/** (`?lang=it` / `?lang=en`).
Answers come from the psychology knowledge graph through a backend on olddad
(`psychat.service`, source in `~/Documents/youtube/knowledge-base/server/`), published with
Tailscale Funnel at `https://openclaw-server.tailc68924.ts.net/atlas` (set in `config.js`).

- `index.html`, `styles.css`, `app.js`, `i18n.js` (all page text in EN and IT): the page. No build
  step, no cookies, no storage.
- `data/atlas.json` and `data/atlas.it.json`: topics, the concept map and the counts, written by
  `knowledge-base/server/export_atlas.py` and `translate_it.py`.
- `fonts/`: self-hosted Fraunces and Inter (SIL OFL).

## Publishing

`bash publish.sh "message"` copies the page into the `inner-atlas/` folder of the
berardinobarile.it site (checkout `Website/animated_website/.tmp/pages-site`, repo
`BerardinoB/berardinobarile-site`) and pushes it; live in about a minute. Commit and push this
repo too, as the source. The old address https://berardinob.github.io/inner-atlas/ is served from
this repo's `gh-pages` branch, which only redirects to the new address (keeping `?lang=`).
