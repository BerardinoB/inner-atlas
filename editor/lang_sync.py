"""Keep the English and Italian versions of an Inner Atlas article in step.

On Publish, the editor compares each language with the starting version (the last published
copy in git, or for a draft never published the copy Kiro wrote, kept in .tmp/editor-backups).
Where only one language was edited, the edited paragraphs are translated by Qwen (Fastweb) into
the other language, in the same place. Where the same paragraph was edited in both languages,
both are left as written. Nothing else in the page is touched.

Units compared: in each language, the kicker, title, deck and reading time (by position), every
top-level block of the article text (paragraphs, headings, quotes; added and removed blocks
are followed), and the "Remember" card text. Menu links for a changed heading follow it.
"""
import difflib
import html
import html.parser
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
KB_TOOLS = ROOT.parent.parent / "youtube" / "knowledge-base" / "tools"
BACKUPS = ROOT / ".tmp" / "editor-backups"
INLINE_OK = re.compile(r"</?(strong|em|br)\s*/?>|<span class=\"tint(-sage|-ochre|-plum|-blue)?\">|</span>")
LANG_NAME = {"en": "English", "it": "Italian"}


# ---------------------------------------------------------------- reading the page

class _Tree(html.parser.HTMLParser):
    """Element ranges (start, end offsets) with their tag, attributes and parent."""

    VOID = {"br", "img", "meta", "link", "input", "hr", "source", "wbr"}

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.text = text
        self.line_starts = [0]
        for m in re.finditer("\n", text):
            self.line_starts.append(m.end())
        self.nodes, self.stack = [], []
        self.feed(text)
        self.close()

    def _off(self):
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self._off()
        node = {"tag": tag, "attrs": dict(attrs), "start": start, "open_end": start + len(self.get_starttag_text()),
                "end": None, "parent": self.stack[-1] if self.stack else None, "children": []}
        if node["parent"] is not None:
            self.nodes[node["parent"]]["children"].append(len(self.nodes))
        self.nodes.append(node)
        if tag in self.VOID:
            node["end"] = node["open_end"]
        else:
            self.stack.append(len(self.nodes) - 1)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.stack and self.nodes[self.stack[-1]]["tag"] == tag and tag not in self.VOID:
            n = self.nodes[self.stack.pop()]
            n["end"] = n["open_end"]

    def handle_endtag(self, tag):
        pos = self._off()
        for k in range(len(self.stack) - 1, -1, -1):
            n = self.nodes[self.stack[k]]
            if n["tag"] == tag:
                n["close_start"] = pos
                n["end"] = self.text.index(">", pos) + 1
                del self.stack[k:]
                return

    def classes(self, i):
        return (self.nodes[i]["attrs"].get("class") or "").split()

    def find(self, pred, within=None):
        lo, hi = (0, len(self.text)) if within is None else (self.nodes[within]["start"], self.nodes[within]["end"])
        return [i for i, n in enumerate(self.nodes) if lo <= n["start"] and n["end"] <= hi and i != within and pred(i, n)]


def lang_blocks(page):
    t = _Tree(page)
    out = {}
    for i, n in enumerate(t.nodes):
        lang = n["attrs"].get("data-lang-block")
        if lang:
            out[lang] = (n["start"], n["end"])
    return out


def units(page, lang):
    """{zone: [unit]} for one language. A unit is a dict with start/end offsets in the page,
    the open tag, inner html, a comparison key and a kind (tag + class)."""
    lo, hi = lang_blocks(page)[lang]
    t = _Tree(page)
    inside = lambda n: lo <= n["start"] and n["end"] <= hi

    def unit(i):
        n = t.nodes[i]
        inner = page[n["open_end"]:n.get("close_start", n["end"])]
        kind = n["tag"] + "." + ".".join(sorted(c for c in t.classes(i) if c in ("pullquote", "callout")))
        return {"start": n["start"], "end": n["end"], "open": page[n["start"]:n["open_end"]], "inner": inner,
                "tag": n["tag"], "id": n["attrs"].get("id"), "kind": kind, "key": norm(inner)}

    zones = {"hero": [], "body": [], "aside": []}
    for i, n in enumerate(t.nodes):
        if not inside(n):
            continue
        c = t.classes(i)
        if "article-kicker" in c or "article-deck" in c or (n["tag"] == "h1"):
            zones["hero"].append(unit(i))
        elif n["tag"] == "span" and n["parent"] is not None and "article-meta" in t.classes(n["parent"]):
            zones["hero"].append(unit(i))
        elif n["parent"] is not None and "article-body" in t.classes(n["parent"]):
            zones["body"].append(unit(i))
        elif n["tag"] == "p" and n["parent"] is not None and "aside-card" in t.classes(n["parent"]) \
                and "aside-label" not in c:
            zones["aside"].append(unit(i))
    body = [i for i, n in enumerate(t.nodes) if inside(n) and "article-body" in t.classes(i)]
    zones["_body_range"] = (t.nodes[body[0]]["open_end"], t.nodes[body[0]]["close_start"]) if body else None
    return zones


def norm(s):
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def plain(s):
    return norm(re.sub(r"<[^>]+>", " ", s))


# ---------------------------------------------------------------- deciding what to translate

def ops(base, cur):
    """Changes from base to cur as (i1, i2, [cur units]) on base positions."""
    sm = difflib.SequenceMatcher(None, [u["key"] for u in base], [u["key"] for u in cur], autojunk=False)
    return [(i1, i2, cur[j1:j2]) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]


def clash(a, b):
    (a1, a2, _), (b1, b2, _) = a, b
    if a1 == a2 or b1 == b2:            # an insertion clashes with a change touching its spot
        return max(a1, b1) <= min(a2, b2)
    return max(a1, b1) < min(a2, b2)


def plan(base_src, cur_src, base_dst, cur_dst, fixed):
    """Changes to carry from src to dst: list of (dst_i1, dst_i2, [src units]) on base positions,
    plus notes about paragraphs edited in both languages."""
    if fixed:   # hero and aside: same positions, replace only
        if not (len(base_src) == len(cur_src) == len(base_dst) == len(cur_dst)):
            return [], ["%d≠%d items" % (len(cur_src), len(cur_dst))]
        src = [(i, i + 1, [cur_src[i]]) for i in range(len(base_src)) if base_src[i]["key"] != cur_src[i]["key"]]
        dst = [(i, i + 1, [cur_dst[i]]) for i in range(len(base_dst)) if base_dst[i]["key"] != cur_dst[i]["key"]]
    else:
        src, dst = ops(base_src, cur_src), ops(base_dst, cur_dst)
    carry, notes = [], []
    for a in src:
        if any(clash(a, b) for b in dst):
            notes.append(a)
        else:
            carry.append(a)
    return carry, notes


def base_to_cur(base, cur):
    """Map every base position (0..len) to the current position of the same spot."""
    sm = difflib.SequenceMatcher(None, [u["key"] for u in base], [u["key"] for u in cur], autojunk=False)
    m = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        for k in range(i1, i2 + 1):
            m.setdefault(k, j1 + min(k - i1, j2 - j1) if tag == "equal" else (j1 if k == i1 else j2))
    m.setdefault(len(base), len(cur))
    return m


# ---------------------------------------------------------------- translating

SYSTEM = """You translate passages of a psychology article between English and Italian for the
Inner Atlas website. Each passage is the HTML inside one paragraph, heading or quote.

Rules:
- Translate meaning and tone, not word order. Write natural, ordinary %(dst)s that reads as if it
  had been written in %(dst)s, keeping every claim, example and nuance of the source. Do not add,
  soften or explain anything.
- Keep each subject explicit where two people could be confused. Avoid calques and rare words.
- Keep the inline tags exactly: <strong>, <em>, <br>, and <span class="tint...">...</span> must
  wrap the words that correspond to the same words in the source. Add no other tags.
- Match the existing %(dst)s article (given for context) in terms and tone.
- Most passages are EDITS of an existing passage. Then you also get "old_source" (the passage
  before the edit) and "old_target" (its current translation). Start from old_target and change
  it so it says exactly what the new source says: every added word, sentence or parenthesis is
  added, every removed one is removed, every changed word is changed. Keep the rest of
  old_target as it is. Your answer must differ from old_target unless the edit only fixed
  spelling or punctuation that the translation does not show.
- Answer with JSON only: {"passages": [{"id": <id>, "html": "<translated inner html>"}, ...]},
  one item for every id you were given, in the same order."""


def word_changes(old, new):
    """Changed words between two versions, as (removed, added) pairs."""
    a, b = plain(old).split(), plain(new).split()
    return [(" ".join(a[i1:i2]), " ".join(b[j1:j2]))
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
            if op != "equal"]


def only_spelling(old, new):
    """True when the edit only fixes spelling or punctuation (no translation needs to change)."""
    strip = lambda s: re.sub(r"[^\w\s]", "", s.lower())
    for removed, added in word_changes(old, new):
        if not removed or not added:
            return False
        if difflib.SequenceMatcher(None, strip(removed), strip(added)).ratio() < 0.8:
            return False
    return True


def translate(items, src_lang, dst_lang, src_article, dst_article, qwen):
    """items: [{"id", "html", "old_source"?, "old_target"?}] -> {id: translated inner_html}."""
    if not items:
        return {}
    user = json.dumps({
        "translate_from": LANG_NAME[src_lang], "translate_to": LANG_NAME[dst_lang],
        "context_source_article": src_article[:30000],
        "context_existing_target_article": dst_article[:30000],
        "passages": items,
    }, ensure_ascii=False)
    want = [it["id"] for it in items]
    by_id = {it["id"]: it for it in items}
    src_tags = {it["id"]: sorted(re.findall(r"</?(?:strong|em|span)", it["html"])) for it in items}

    def validate(obj):
        problems, got = [], {}
        for p in (obj or {}).get("passages") or []:
            if isinstance(p, dict) and p.get("id") in want and isinstance(p.get("html"), str):
                got[p["id"]] = p["html"].strip()
        for i in want:
            h = got.get(i)
            if not h:
                problems.append("passage %s is missing" % i)
                continue
            stray = [t for t in re.findall(r"<[^>]+>", h) if not INLINE_OK.fullmatch(t)]
            if stray:
                problems.append("passage %s has tags that are not allowed: %s" % (i, stray[:3]))
            if sorted(re.findall(r"</?(?:strong|em|span)", h)) != src_tags[i]:
                problems.append("passage %s must keep the same <strong>/<em>/<span> tags as its source" % i)
            it = by_id[i]
            if it.get("old_target") is not None and norm(h) == norm(it["old_target"]) \
                    and not only_spelling(it["old_source"], it["html"]):
                changes = "; ".join("'%s' -> '%s'" % c for c in word_changes(it["old_source"], it["html"])[:6])
                problems.append("passage %s is unchanged from old_target, but the source was edited (%s): "
                                "carry those changes into the translation" % (i, changes))
        return ({"passages": got} if got else None), problems

    obj, problems = qwen.chat_json(SYSTEM % {"dst": LANG_NAME[dst_lang]}, user, validate=validate,
                                   max_tokens=16000, tries=3)
    if problems:
        raise RuntimeError("Qwen's translation failed its checks: " + "; ".join(problems[:4]))
    return obj["passages"]


# ---------------------------------------------------------------- writing

def make_open(src_unit, dst_lang, dst_base_unit=None):
    """Opening tag for a translated block: same tag and classes; ids follow the it- convention."""
    open_tag = src_unit["open"]
    if src_unit["id"]:
        if dst_base_unit is not None and dst_base_unit["tag"] == src_unit["tag"] and dst_base_unit["id"]:
            new_id = dst_base_unit["id"]
        else:
            new_id = ("it-" + src_unit["id"]) if dst_lang == "it" else re.sub(r"^it-", "", src_unit["id"])
        open_tag = re.sub(r'id="[^"]*"', 'id="%s"' % new_id, open_tag)
    return open_tag, src_unit["tag"]


def sync(page, base_page, qwen, log=print):
    """Return the page with one language's edits carried into the other (or the page unchanged)."""
    B = {l: units(base_page, l) for l in ("en", "it")}
    C = {l: units(page, l) for l in ("en", "it")}
    for zone in ("hero", "body", "aside"):
        if [u["kind"] for u in B["en"][zone]] != [u["kind"] for u in B["it"][zone]]:
            raise RuntimeError("the English and Italian versions do not line up in the starting copy "
                               "(%s: %d vs %d blocks), so the edits cannot be matched safely"
                               % (zone, len(B["en"][zone]), len(B["it"][zone])))
    edits = []          # (lang, zone, dst_i1, dst_i2 on base, [src units], src_lang)
    for src, dst in (("it", "en"), ("en", "it")):
        for zone in ("hero", "body", "aside"):
            carry, notes = plan(B[src][zone], C[src][zone], B[dst][zone], C[dst][zone], zone != "body")
            for c in carry:
                edits.append((dst, zone, c[0], c[1], c[2], src))
            for n in notes:
                if isinstance(n, str):
                    log("%s %s: the two versions have a different number of items (%s); left as they are"
                        % (LANG_NAME[dst], zone, n))
                elif src == "it":
                    log("item %d of the %s was edited in both languages; both left as you wrote them"
                        % (n[0] + 1, {"hero": "top", "body": "text", "aside": "side card"}[zone]))
    if not edits:
        log("the two languages already match; nothing to translate")
        return follow_headings(page, base_page), 0

    # translate, one call per direction
    texts = {l: plain(page[slice(*lang_blocks(page)[l])]) for l in ("en", "it")}
    done = {}
    for src, dst in (("it", "en"), ("en", "it")):
        items = []
        for e_i, (e_dst, zone, i1, i2, src_units, e_src) in enumerate(edits):
            if e_src != src:
                continue
            old_src, old_dst = B[src][zone][i1:i2], B[dst][zone][i1:i2]
            for u_i, u in enumerate(src_units):
                item = {"id": "%d.%d" % (e_i, u_i), "html": u["inner"].strip()}
                # an edited block, one for one: show what it said before and its current translation
                if len(old_src) == len(src_units) and old_src[u_i]["tag"] == u["tag"]:
                    item["old_source"] = old_src[u_i]["inner"].strip()
                    item["old_target"] = old_dst[u_i]["inner"].strip()
                items.append(item)
        if items:
            log("asking Qwen to bring %d passage(s) from %s into %s" % (len(items), LANG_NAME[src], LANG_NAME[dst]))
            done.update(translate(items, src, dst, texts[src], texts[dst], qwen))

    # apply, last position first so earlier offsets stay valid
    writes = []         # (start, end, new_text)
    for e_i, (dst, zone, i1, i2, src_units, src) in enumerate(edits):
        cur, base = C[dst][zone], B[dst][zone]
        m = base_to_cur(base, cur)
        j1, j2 = m[i1], m[i2]
        new_blocks = []
        for u_i, u in enumerate(src_units):
            dst_base = base[i1 + u_i] if i1 + u_i < i2 else None
            open_tag, tag = make_open(u, dst, dst_base)
            new_blocks.append(open_tag + done["%d.%d" % (e_i, u_i)] + "</%s>" % tag)
        if j1 < j2:
            writes.append((cur[j1]["start"], cur[j2 - 1]["end"], "\n\n        ".join(new_blocks)))
        else:                                # insertion
            if j1 < len(cur):
                writes.append((cur[j1]["start"], cur[j1]["start"], "\n\n        ".join(new_blocks) + "\n\n        "))
            elif cur:
                writes.append((cur[-1]["end"], cur[-1]["end"], "\n\n        " + "\n\n        ".join(new_blocks)))
            else:
                raise RuntimeError("cannot place new text in an empty section")
    for s, e, text in sorted(writes, key=lambda w: w[0], reverse=True):
        page = page[:s] + text + page[e:]
    page = follow_headings(page, base_page)
    n = sum(len(e[4]) for e in edits)
    for dst in ("en", "it"):
        k = sum(len(e[4]) for e in edits if e[0] == dst)
        if k:
            log("%s: %d passage(s) updated from your %s edits" % (LANG_NAME[dst], k, LANG_NAME["it" if dst == "en" else "en"]))
    return page, n


def headings(block):
    return [(i, plain(t)) for i, t in re.findall(r'<h2 id="([^"]+)"[^>]*>(.*?)</h2>', block, re.S)]


def follow_headings(page, base_page):
    """In each language, the side menu follows headings that changed since the starting copy:
    a renamed heading renames its link, a removed one loses it, a new one gets one in order.
    Links of unchanged headings keep their (sometimes shortened) labels."""
    for lang in ("en", "it"):
        b_lo, b_hi = lang_blocks(base_page)[lang]
        before = dict(headings(base_page[b_lo:b_hi]))
        lo, hi = lang_blocks(page)[lang]
        block = page[lo:hi]
        now = headings(block)
        m = re.search(r"<nav>(.*?)</nav>", block, re.S)
        if not m:
            continue
        nav = m.group(1)
        for hid, text in now:
            if hid in before and before[hid] != text:
                nav = re.sub(r'(<a href="#%s">).*?(</a>)' % re.escape(hid),
                             lambda x: x.group(1) + html.escape(text, quote=False) + x.group(2), nav)
        ids_now = [h for h, _ in now]
        for hid in before:
            if hid not in ids_now:
                nav = re.sub(r'\n?[ \t]*<a href="#%s">.*?</a>' % re.escape(hid), "", nav)
        have = re.findall(r'href="#([^"]+)"', nav)
        for pos, (hid, text) in enumerate(now):
            if hid in before or hid in have:
                continue
            entry = '\n            <a href="#%s">%s</a>' % (hid, html.escape(text, quote=False))
            after = next((h for h, _ in reversed(now[:pos]) if h in have), None)
            if after:
                a = re.search(r'<a href="#%s">.*?</a>' % re.escape(after), nav)
                nav = nav[:a.end()] + entry + nav[a.end():]
            else:
                nav = entry + nav
            have = re.findall(r'href="#([^"]+)"', nav)
        block = block[:m.start(1)] + nav + block[m.end(1):]
        page = page[:lo] + block + page[hi:]
    return page


# ---------------------------------------------------------------- starting copy

def starting_copy(path):
    """The version both languages last agreed on: the last published (committed) copy, or for a
    draft never published, the oldest editor backup (the copy as Kiro wrote it)."""
    rel = path.name
    p = subprocess.run(["git", "show", "HEAD:" + rel], cwd=str(ROOT), capture_output=True, text=True)
    if p.returncode == 0:
        return p.stdout, "the last published version"
    backups = sorted(BACKUPS.glob(path.stem + ".*.html"))
    if backups:
        return backups[0].read_text(encoding="utf-8"), "the version as first written"
    return path.read_text(encoding="utf-8"), "the current file"


def qwen_client():
    sys.path.insert(0, str(KB_TOOLS))
    import kb_common
    return kb_common.Qwen()


if __name__ == "__main__":
    # dry run: python3 lang_sync.py <page.html> [<base.html>] -> shows what would change, writes nothing
    target = ROOT / sys.argv[1]
    base = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8") if len(sys.argv) > 2 else starting_copy(target)[0]
    new, n = sync(target.read_text(encoding="utf-8"), base, qwen_client())
    old = target.read_text(encoding="utf-8")
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
            print(line[:400])
