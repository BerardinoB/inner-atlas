// Inner Atlas local editor. Loaded only by editor/atlas_editor.py on this Mac, never on the public site.
(function () {
  "use strict";
  var TOKEN = (window.ATLAS_EDITOR || {}).token;
  var VERSION = (window.ATLAS_EDITOR || {}).version;  // the file this page was opened from
  var PAGE = location.pathname.split("/").pop();
  var main = document.querySelector("main#article");
  if (!main || !TOKEN) return;

  // Colors are written as <font color="#00000N"> by the browser, then swapped for a class.
  var COLORS = [
    { cls: "tint", code: "#000001", label: "Terracotta", sw: "var(--terracotta)" },
    { cls: "tint-sage", code: "#000002", label: "Sage", sw: "var(--sage)" },
    { cls: "tint-ochre", code: "#000003", label: "Ochre", sw: "var(--ochre)" },
    { cls: "tint-plum", code: "#000004", label: "Plum", sw: "var(--plum)" },
    { cls: "tint-blue", code: "#000005", label: "Blue", sw: "var(--blue)" }
  ];
  var TINTS = COLORS.map(function (c) { return "span." + c.cls; }).join(",");
  var EDITABLE = ".article-kicker, .article-hero h1, .article-deck, .article-meta span, .article-body, " +
                 ".aside-card p:not(.aside-label)";

  var dirty = false, busy = false;
  document.execCommand("defaultParagraphSeparator", false, "p");
  try { document.execCommand("styleWithCSS", false, false); } catch (e) {}

  main.querySelectorAll(EDITABLE).forEach(function (el) {
    el.setAttribute("contenteditable", "true");
    el.setAttribute("spellcheck", "true");
    el.classList.add("ae-editable");
  });

  // ---------- toolbar ----------
  var bar = document.createElement("div");
  bar.className = "ae-bar";
  bar.innerHTML =
    '<span class="ae-title">Editor</span>' +
    '<button type="button" data-cmd="bold" title="Bold (⌘B)"><b>B</b></button>' +
    '<button type="button" data-cmd="italic" title="Italic (⌘I)"><i>I</i></button>' +
    '<span class="ae-sep"></span>' +
    COLORS.map(function (c) {
      return '<button type="button" class="ae-swatch" data-color="' + c.cls + '" title="Color: ' + c.label +
             '" style="background:' + c.sw + '"></button>';
    }).join("") +
    '<button type="button" data-cmd="clear" title="Remove bold, italic and color from the selection">Clear</button>' +
    '<span class="ae-sep"></span>' +
    '<button type="button" data-cmd="quote" title="Turn the paragraph into a highlighted quote, or back">Quote</button>' +
    '<button type="button" data-cmd="undo" title="Undo (⌘Z)">↶</button>' +
    '<span class="ae-sep"></span>' +
    '<button type="button" data-cmd="save" class="ae-save">Save</button>' +
    '<button type="button" data-cmd="publish" class="ae-publish">Publish</button>' +
    '<span class="ae-status" aria-live="polite">No changes</span>';
  document.body.appendChild(bar);
  var statusEl = bar.querySelector(".ae-status");

  function status(text, kind) {
    statusEl.textContent = text;
    statusEl.title = text;  // long error messages are cut on screen; the full text shows on hover
    statusEl.className = "ae-status" + (kind ? " ae-" + kind : "");
  }
  function markDirty() {
    if (!dirty) { dirty = true; status("Unsaved changes", "warn"); }
  }
  // Enter copies the paragraph it splits, including its big first letter and its id: keep only the first
  function fixBlocks(root) {
    root.querySelectorAll(".article-body").forEach(function (body) {
      body.querySelectorAll(".dropcap").forEach(function (p, i) {
        if (i > 0) { p.classList.remove("dropcap"); if (!p.getAttribute("class")) p.removeAttribute("class"); }
      });
    });
    var seen = {};
    root.querySelectorAll("[id]").forEach(function (el) {
      if (seen[el.id]) el.removeAttribute("id"); else seen[el.id] = true;
    });
  }
  main.addEventListener("input", function () { fixBlocks(main); markDirty(); });

  // keep the text selection when a toolbar button is pressed
  bar.addEventListener("mousedown", function (e) { if (e.target.closest("button")) e.preventDefault(); });

  function selectionRange() {
    var sel = window.getSelection();
    if (!sel.rangeCount) return null;
    var r = sel.getRangeAt(0);
    var node = r.commonAncestorContainer;
    var host = (node.nodeType === 1 ? node : node.parentNode).closest(".ae-editable");
    return host && main.contains(host) ? r : null;
  }

  function unwrap(el) {
    var parent = el.parentNode;
    while (el.firstChild) parent.insertBefore(el.firstChild, el);
    parent.removeChild(el);
  }

  function fontsToTints(root) {
    root.querySelectorAll("font[color]").forEach(function (f) {
      var code = (f.getAttribute("color") || "").toLowerCase();
      var c = COLORS.filter(function (x) { return x.code === code; })[0];
      if (!c) { unwrap(f); return; }
      var span = document.createElement("span");
      span.className = c.cls;
      while (f.firstChild) span.appendChild(f.firstChild);
      f.parentNode.replaceChild(span, f);
      // a color inside another color: the inner one wins
      var outer = span.parentNode.closest && span.parentNode.closest(TINTS);
      span.querySelectorAll(TINTS).forEach(unwrap);
      if (outer && outer.className === span.className) unwrap(span);
    });
  }

  function colorSelection(cls) {
    var r = selectionRange();
    if (!r || r.collapsed) { status("Select some text first", "warn"); return; }
    var code = COLORS.filter(function (c) { return c.cls === cls; })[0].code;
    document.execCommand("foreColor", false, code);
    fontsToTints(main);
    markDirty();
  }

  function clearSelection() {
    var r = selectionRange();
    if (!r || r.collapsed) { status("Select some text first", "warn"); return; }
    main.querySelectorAll(TINTS).forEach(function (s) { if (r.intersectsNode(s)) unwrap(s); });
    document.execCommand("removeFormat");
    var again = selectionRange();
    if (again) {
      main.querySelectorAll("strong, b, em, i").forEach(function (s) {
        if (again.intersectsNode(s) && s.closest(".article-body, .article-deck, .aside-card")) unwrap(s);
      });
    }
    markDirty();
  }

  function toggleQuote() {
    var r = selectionRange();
    if (!r) { status("Click inside a paragraph first", "warn"); return; }
    var node = r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentNode;
    var block = node.closest(".article-body > p, .article-body > .pullquote");
    if (!block) { status("Quotes work on paragraphs of the article text", "warn"); return; }
    var swap = document.createElement(block.tagName === "P" ? "div" : "p");
    if (swap.tagName === "DIV") swap.className = "pullquote";
    while (block.firstChild) swap.appendChild(block.firstChild);
    block.parentNode.replaceChild(swap, block);
    markDirty();
  }

  // paste as plain text, so no styles from other pages come in
  main.addEventListener("paste", function (e) {
    if (!e.target.closest || !e.target.closest(".ae-editable")) return;
    e.preventDefault();
    var text = (e.clipboardData || window.clipboardData).getData("text/plain");
    document.execCommand("insertText", false, text);
  });

  // ---------- turning the page back into clean article HTML ----------
  function rename(el, tag) {
    var n = document.createElement(tag);
    for (var i = 0; i < el.attributes.length; i++) n.setAttribute(el.attributes[i].name, el.attributes[i].value);
    while (el.firstChild) n.appendChild(el.firstChild);
    el.parentNode.replaceChild(n, el);
    return n;
  }

  function cleanMain() {
    var c = main.cloneNode(true);
    c.querySelectorAll("[contenteditable]").forEach(function (el) {
      el.removeAttribute("contenteditable");
      el.removeAttribute("spellcheck");
      el.classList.remove("ae-editable");
      if (!el.getAttribute("class")) el.removeAttribute("class");
    });
    c.querySelectorAll("[data-lang-block]").forEach(function (b) {
      if (b.getAttribute("data-lang-block") === "en") b.removeAttribute("hidden");
      else b.setAttribute("hidden", "");
    });
    c.querySelectorAll("a[data-home]").forEach(function (a) {
      a.setAttribute("href", a.getAttribute("href").replace(/\?lang=(en|it)&?/, "?").replace(/\?(#|$)/, "$1"));
    });
    fontsToTints(c);
    c.querySelectorAll("font").forEach(unwrap);
    c.querySelectorAll("b").forEach(function (b) { rename(b, "strong"); });
    c.querySelectorAll("i").forEach(function (i) { rename(i, "em"); });
    // spans the browser made while editing carry a style and no class
    c.querySelectorAll("span[style]:not([class])").forEach(unwrap);
    c.querySelectorAll("[style]").forEach(function (el) { el.removeAttribute("style"); });
    c.querySelectorAll(".article-body > div:not([class])").forEach(function (d) { rename(d, "p"); });
    c.querySelectorAll("strong:empty, em:empty, span:empty").forEach(function (e) { e.remove(); });
    c.querySelectorAll(".article-body > p, .article-body > .pullquote, .article-body > h2, .article-body > h3")
      .forEach(function (p) {
        p.querySelectorAll("br").forEach(function (br) { if (!br.nextSibling) br.remove(); });
        if (!p.textContent.trim()) p.remove();
      });
    c.querySelectorAll("p > br:only-child").forEach(function (br) { br.remove(); });
    fixBlocks(c);
    // every block of the article text on its own line, like the hand-written pages
    c.querySelectorAll(".article-body > *").forEach(function (el) {
      var prev = el.previousSibling;
      if (!prev || prev.nodeType !== 3 || prev.textContent.indexOf("\n") < 0) {
        el.parentNode.insertBefore(document.createTextNode("\n\n        "), el);
      }
    });
    return c.outerHTML.replace(/ (hidden|data-home)=""/g, " $1");
  }

  // ---------- server calls ----------
  function post(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Editor-Token": TOKEN },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (j) { if (!j.ok) throw new Error(j.error || "failed"); return j; });
    });
  }

  function save() {
    status("Saving…");
    return post("/__editor/save", { page: PAGE, main: cleanMain(), version: VERSION }).then(function (j) {
      dirty = false;
      VERSION = j.version;
      status(j.changed ? "Saved on this Mac (not live yet)" : "Saved, nothing had changed", "ok");
    });
  }

  function poll() {
    fetch("/__editor/status", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (s) {
      if (!s.done) { status(s.step + "…"); setTimeout(poll, 3000); return; }
      busy = false;
      bar.classList.remove("ae-busy");
      if (s.ok) {
        var extra = s.synced ? " · " + s.synced + " passage(s) translated into the other language" : "";
        statusEl.innerHTML = 'Live: <a target="_blank" rel="noopener" href="' + s.url + "?t=" + Date.now() +
                             '">open the public page</a>' + extra;
        statusEl.className = "ae-status ae-ok";
        if (s.notes && s.notes.length) alert("Published. Note:\n\n" + s.notes.join("\n"));
        if (s.synced) {
          // the file now has the translated text: reload so the next Save starts from it
          status("Live. " + s.synced + " passage(s) translated. Reloading to show them…", "ok");
          setTimeout(function () { location.reload(); }, 2500);
        }
      } else {
        status("Publish failed: " + s.step.replace(/^error: /, ""), "err");
      }
    }).catch(function () { setTimeout(poll, 3000); });
  }

  function publish() {
    if (busy) return;
    if (!confirm("Publish this article to berardinobarile.it now?")) return;
    busy = true;
    bar.classList.add("ae-busy");
    save().then(function () { return post("/__editor/publish", { page: PAGE }); })
      .then(function () { status("Publishing…"); setTimeout(poll, 1500); })
      .catch(function (e) { busy = false; bar.classList.remove("ae-busy"); status("Error: " + e.message, "err"); });
  }

  bar.addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b || busy) return;
    if (b.dataset.color) return colorSelection(b.dataset.color);
    switch (b.dataset.cmd) {
      case "bold": case "italic":
        if (!selectionRange()) return status("Click in the article text first", "warn");
        document.execCommand(b.dataset.cmd); markDirty(); break;
      case "clear": clearSelection(); break;
      case "quote": toggleQuote(); break;
      case "undo": document.execCommand("undo"); markDirty(); break;
      case "save": save().catch(function (err) { status("Error: " + err.message, "err"); }); break;
      case "publish": publish(); break;
    }
  });

  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      if (!busy) save().catch(function (err) { status("Error: " + err.message, "err"); });
    }
  });
  window.addEventListener("beforeunload", function (e) {
    if (dirty) { e.preventDefault(); e.returnValue = ""; }
  });
})();
