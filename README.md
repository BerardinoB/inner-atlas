# Inner Atlas

A static site (GitHub Pages) where visitors ask questions about psychology and human behaviour.
Answers come from the psychology knowledge graph through a backend on olddad
(`psychat.service`, source in `~/Documents/youtube/knowledge-base/server/`), published with
Tailscale Funnel at `https://openclaw-server.tailc68924.ts.net/atlas` (set in `config.js`).

- `index.html`, `styles.css`, `app.js`: the page. No build step, no cookies, no storage.
- `data/atlas.json`: topics, the concept map and the counts, written by
  `knowledge-base/server/export_atlas.py` (rerun it after the knowledge base changes).
- `fonts/`: self-hosted Fraunces and Inter (SIL OFL).
