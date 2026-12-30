#!/usr/bin/env python3
"""Local editor for Inner Atlas articles. Runs only on this Mac.

It serves the inner-atlas folder on http://127.0.0.1:8770 and adds an editing toolbar to the
article pages (never to the public site). "Save" writes the edited article back into its .html
file; "Publish" commits and pushes it to both repos and waits until the public page shows it.

Start/stop with the atlas-edit command (see editor/atlas-edit).
"""
import datetime
import hashlib
import http.server
import json
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

PORT = 8770
ROOT = pathlib.Path(__file__).resolve().parent.parent          # Website/inner-atlas
EDITOR = ROOT / "editor"
SITE = ROOT.parent / "animated_website" / ".tmp" / "pages-site"  # berardinobarile.it checkout
BACKUPS = ROOT / ".tmp" / "editor-backups"
PUBLIC = "https://berardinobarile.it/inner-atlas/"
TOKEN = secrets.token_urlsafe(24)
GIT = ["git", "-c", "http.postBuffer=524288000", "-c", "http.version=HTTP/1.1"]
PAGE_NAME = re.compile(r"^[a-z0-9-]+\.html$")
ALLOWED_HOSTS = {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT}

COLOR_CSS = """
    /* editor colors */
    .article-shell .tint { color: var(--terracotta); font-weight: 600; }
    .article-shell .tint-sage { color: var(--sage); font-weight: 600; }
    .article-shell .tint-ochre { color: var(--ochre); font-weight: 600; }
    .article-shell .tint-plum { color: var(--plum); font-weight: 600; }
    .article-shell .tint-blue { color: var(--blue); font-weight: 600; }
"""

publish_state = {"page": None, "step": "idle", "log": [], "done": True, "ok": None, "url": None,
                 "synced": 0, "notes": []}


def file_version(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
publish_lock = threading.Lock()


def articles():
    return sorted(p.name for p in ROOT.glob("*.html")
                  if p.name != "index.html" and '<main id="article"' in p.read_text(encoding="utf-8"))


def article_path(name):
    if not isinstance(name, str) or not PAGE_NAME.match(name) or name not in articles():
        raise ValueError("unknown article: %r" % name)
    return ROOT / name


def article_title(path):
    m = re.search(r"<title>(.*?)</title>", path.read_text(encoding="utf-8"), re.S)
    return (m.group(1).replace(" · Inner Atlas", "") if m else path.name)


def check_main(html):
    """The browser sends the whole <main>; refuse anything that is not a clean article body."""
    if not html.startswith('<main id="article"') or not html.rstrip().endswith("</main>"):
        return "the edited text is not a whole article"
    if html.count("data-lang-block=") != 2:
        return "the English and Italian parts are missing"
    if re.search(r"<\s*(script|iframe|object|embed|style|link|meta)\b", html, re.I):
        return "the text contains code"
    if re.search(r"\son\w+\s*=", html, re.I) or re.search(r"javascript:", html, re.I):
        return "the text contains code"
    if "contenteditable" in html:
        return "editor marks were left in the text"
    return None


def save_article(name, main_html, version=None):
    path = article_path(name)
    problem = check_main(main_html)
    if problem:
        raise ValueError(problem)
    if version and version != file_version(path):
        raise ValueError("the article changed on disk since this page was opened (for example the other "
                         "language was updated on Publish); reload the page, then make your edit again")
    old = path.read_text(encoding="utf-8")
    start = old.index('  <main id="article"')
    end = old.index("</main>", start) + len("</main>")
    new = old[:start] + "  " + main_html.strip() + old[end:]
    if "/* editor colors */" not in new:
        new = new.replace("  </style>", COLOR_CSS.rstrip("\n").lstrip("\n") + "\n  </style>", 1) \
            if "  </style>" in new else new.replace("</style>", COLOR_CSS + "</style>", 1)
    if new == old:
        return False
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, BACKUPS / ("%s.%s.html" % (path.stem, stamp)))
    path.write_text(new, encoding="utf-8")
    return True


def run(cmd, cwd, timeout=180):
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    out = (p.stdout + p.stderr).strip()
    if p.returncode != 0:
        raise RuntimeError("%s failed: %s" % (" ".join(cmd[-3:]), out[-400:]))
    return out


def has_staged(cwd):
    return subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(cwd)).returncode == 1


def publish(name):
    def step(text):
        publish_state["step"] = text
        publish_state["log"].append(time.strftime("%H:%M:%S ") + text)

    try:
        path = article_path(name)
        url = PUBLIC + name
        publish_state.update(page=name, log=[], done=False, ok=None, url=url, synced=0, notes=[])
        step("comparing English and Italian with Qwen")
        sys.path.insert(0, str(EDITOR))
        import lang_sync
        base, base_name = lang_sync.starting_copy(path)
        notes = []
        page, n = lang_sync.sync(path.read_text(encoding="utf-8"), base, lang_sync.qwen_client(),
                                 log=lambda line: (notes.append(line), step(line)))
        if page != path.read_text(encoding="utf-8"):
            BACKUPS.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, BACKUPS / ("%s.%s.before-sync.html" % (path.stem, stamp)))
            path.write_text(page, encoding="utf-8")
        publish_state.update(synced=n, notes=[x for x in notes if "both languages" in x or "different number" in x])
        step("saving to the inner-atlas repo")
        run(["git", "add", name], ROOT)
        if has_staged(ROOT):
            run(["git", "commit", "-q", "-m", "Edit %s in the local editor" % name], ROOT)
        run(GIT + ["push", "-q", "origin", "HEAD"], ROOT)
        step("copying to the berardinobarile.it site")
        if (SITE / "CNAME").read_text().strip() != "berardinobarile.it":
            raise RuntimeError("the site checkout is not berardinobarile.it")
        run(GIT + ["pull", "-q", "--rebase", "--autostash", "origin", "main"], SITE)
        shutil.copy2(path, SITE / "inner-atlas" / name)
        run(["git", "add", "inner-atlas/" + name], SITE)
        if has_staged(SITE):
            run(["git", "commit", "-q", "-m", "Inner Atlas: edit %s" % name], SITE)
        run(GIT + ["push", "-q", "origin", "main"], SITE)
        step("waiting for the public page to show the change (about a minute)")
        want = hashlib.sha256(path.read_bytes()).hexdigest()
        for i in range(36):
            try:
                req = urllib.request.Request("%s?t=%d%d" % (url, time.time(), i),
                                             headers={"Cache-Control": "no-cache"})
                body = urllib.request.urlopen(req, timeout=20).read()
                if hashlib.sha256(body).hexdigest() == want:
                    step("live")
                    publish_state.update(done=True, ok=True)
                    return
            except Exception:
                pass
            time.sleep(10)
        raise RuntimeError("pushed, but the public page did not show the change within 6 minutes; "
                           "GitHub Pages may still be updating")
    except Exception as e:  # shown in the toolbar
        step("error: %s" % e)
        publish_state.update(done=True, ok=False)


def inject(html, version):
    tag = ('<link rel="stylesheet" href="/__editor/editor.css">\n'
           '<script>window.ATLAS_EDITOR = %s;</script>\n'
           '<script src="/__editor/editor.js"></script>\n' % json.dumps({"token": TOKEN, "version": version}))
    return html.replace("</body>", tag + "</body>", 1)


def home_page():
    rows = "\n".join('<li><a href="/%s">%s</a> <span>%s</span></li>' % (n, article_title(ROOT / n), n)
                     for n in articles())
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Inner Atlas editor</title><link rel="stylesheet" href="/__editor/editor.css"></head>
<body class="ae-home"><h1>Inner Atlas editor</h1>
<p>Pick an article. Only this Mac can open this page.</p><ul>%s</ul></body></html>""" % rows


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def host_ok(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            self.send_error(403, "local editor only")
            return False
        return True

    def send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code, obj):
        self.send(code, json.dumps(obj), "application/json; charset=utf-8")

    def do_GET(self):
        if not self.host_ok():
            return
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path == "/":
            return self.send(200, home_page(), "text/html; charset=utf-8")
        if path in ("/__editor/editor.js", "/__editor/editor.css"):
            f = EDITOR / path.rsplit("/", 1)[1]
            ctype = "text/javascript" if f.suffix == ".js" else "text/css"
            return self.send(200, f.read_bytes(), ctype + "; charset=utf-8")
        if path == "/__editor/status":
            return self.send_json(200, publish_state)
        name = path.lstrip("/")
        if name in articles():
            p = ROOT / name
            return self.send(200, inject(p.read_text(encoding="utf-8"), file_version(p)), "text/html; charset=utf-8")
        if name.startswith((".", "editor/")) or "/." in path:
            return self.send_error(404)
        return super().do_GET()

    def do_HEAD(self):
        self.send_error(405)

    def do_POST(self):
        if not self.host_ok():
            return
        if self.headers.get("X-Editor-Token") != TOKEN:
            return self.send_json(403, {"ok": False, "error": "this page is from an older editor session; reload it"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2_000_000:
                raise ValueError("too large")
            data = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/__editor/save":
                if not publish_state["done"]:
                    return self.send_json(409, {"ok": False, "error": "a publish is running; wait for it to finish"})
                changed = save_article(data.get("page"), data.get("main", ""), data.get("version"))
                return self.send_json(200, {"ok": True, "changed": changed,
                                            "version": file_version(article_path(data.get("page")))})
            if self.path == "/__editor/publish":
                name = data.get("page")
                article_path(name)
                with publish_lock:
                    if not publish_state["done"]:
                        return self.send_json(409, {"ok": False, "error": "a publish is already running"})
                    publish_state.update(done=False, page=name, log=[], ok=None, step="starting")
                threading.Thread(target=publish, args=(name,), daemon=True).start()
                return self.send_json(200, {"ok": True})
            return self.send_json(404, {"ok": False, "error": "unknown action"})
        except Exception as e:
            return self.send_json(400, {"ok": False, "error": str(e)})


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("Inner Atlas editor on http://127.0.0.1:%d/ (only this Mac)" % PORT, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
