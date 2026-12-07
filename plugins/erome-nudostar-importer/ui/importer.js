/* Erome & NudoStar Importer - Stash UI (plain JS, no build step). */
(function () {
  "use strict";

  var PLUGIN_ID = "erome-nudostar-importer";
  // Not under /plugin/... - that prefix is served by Stash's plugin asset handler (404 on reload).
  var ROUTE = "/erome-nudostar";
  var NAV_LABEL = "Erome / NudoStar";

  // ------------------------------------------------------------ helpers
  function h(tag, attrs) {
    var el = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k === "html") el.innerHTML = v;
      else if (k.indexOf("on") === 0 && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "value") el.value = v;
      else if (k === "checked") el.checked = !!v;
      else el.setAttribute(k, v === true ? "" : v);
    });
    for (var i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }
  function append(el, child) {
    if (child === null || child === undefined || child === false) return;
    if (Array.isArray(child)) { child.forEach(function (c) { append(el, c); }); return; }
    el.appendChild(typeof child === "string" || typeof child === "number"
      ? document.createTextNode(String(child)) : child);
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
  function fmtTime(ts) { return ts ? new Date(ts * 1000).toLocaleString() : "-"; }

  async function gql(query, variables) {
    var res = await fetch("/graphql", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: query, variables: variables || {} })
    });
    var json = await res.json();
    if (json.errors && json.errors.length) {
      throw new Error(json.errors.map(function (e) { return e.message; }).join("; "));
    }
    return json.data;
  }

  async function op(args) {
    var data = await gql(
      "mutation ENNUOp($p: ID!, $a: Map) { runPluginOperation(plugin_id: $p, args: $a) }",
      { p: PLUGIN_ID, a: args });
    var out = data.runPluginOperation;
    if (out && typeof out === "object" && out.error && !out.output) throw new Error(out.error);
    return out;
  }

  async function jobStatus(id) {
    try {
      var d = await gql("query ENNUJob($i: FindJobInput!) { findJob(input: $i) { id status progress description error } }",
        { i: { id: id } });
      return d.findJob;
    } catch (e) { return null; }
  }

  // ------------------------------------------------------------- state
  var S = {
    tab: "browse",
    env: null,
    input: "",
    page: 1,
    preview: null,
    selected: {},
    gridPage: 0,
    review: null,
    busy: false,
    message: null,
    queueTimer: null
  };
  var root = null;

  function setMessage(kind, text) { S.message = text ? { kind: kind, text: text } : null; render(); }

  async function guarded(fn) {
    S.busy = true; S.message = null; render();
    try { await fn(); }
    catch (e) { console.error(e); S.message = { kind: "error", text: e.message || String(e) }; }
    S.busy = false; render();
  }

  // ------------------------------------------------------------- render
  function render() {
    if (!root) return;
    clear(root);
    var tabs = [["browse", "Durchsuchen & Importieren"], ["queue", "Warteschlange"],
                ["watch", "Meine Liste"], ["migrate", "Migration & Einstellungen"]];
    root.appendChild(h("div", { class: "ennu-header" },
      h("h2", { text: "Erome & NudoStar Importer" }),
      h("div", { class: "ennu-tabs" }, tabs.map(function (t) {
        return h("button", {
          class: "btn " + (S.tab === t[0] ? "btn-primary" : "btn-secondary"),
          onclick: function () { S.tab = t[0]; S.message = null; onTab(); render(); }
        }, t[1]);
      }))));
    if (S.env && S.env.problems && S.env.problems.length) {
      root.appendChild(h("div", { class: "ennu-alert ennu-alert-warn" },
        h("b", { text: "Einrichtung nötig: " }), S.env.problems.join(" "),
        " (Einstellungen → Plugins → Erome & NudoStar Importer)"));
    }
    if (S.message) {
      root.appendChild(h("div", { class: "ennu-alert ennu-alert-" + S.message.kind }, S.message.text));
    }
    if (S.busy) root.appendChild(h("div", { class: "ennu-busy" }, "Lädt …"));
    var body = h("div", { class: "ennu-body" });
    root.appendChild(body);
    if (S.tab === "browse") renderBrowse(body);
    else if (S.tab === "queue") renderQueue(body);
    else if (S.tab === "watch") renderWatch(body);
    else renderMigrate(body);
  }

  function onTab() {
    if (S.tab === "queue") loadQueue();
    if (S.tab === "watch") loadWatch();
    if (S.tab === "migrate") loadMappings();
  }

  // ------------------------------------------------------------- browse
  function openInput(value, page) {
    S.input = value; S.page = page || 1;
    return guarded(async function () {
      S.preview = await op({ mode: "preview", input: value, page: S.page });
      S.selected = {}; S.gridPage = 0; S.review = null;
      if (S.preview.items) {
        S.preview.items.forEach(function (i) { if (!i.imported) S.selected[i.key] = true; });
      }
    });
  }

  function renderBrowse(body) {
    var input = h("input", {
      class: "form-control ennu-input", type: "text", value: S.input,
      placeholder: "erome-Album/-User/-Suche-URL, NudoStar-Model-URL oder Model-Name",
      onkeydown: function (e) { if (e.key === "Enter") openInput(input.value.trim()); }
    });
    body.appendChild(h("div", { class: "ennu-row" }, input,
      h("button", { class: "btn btn-primary", onclick: function () { openInput(input.value.trim()); } }, "Öffnen"),
      h("button", { class: "btn btn-secondary", title: "erome explore",
        onclick: function () { openInput("https://www.erome.com/explore"); } }, "erome Explore")));
    if (S.review) { renderReview(body); return; }
    var p = S.preview;
    if (!p) {
      body.appendChild(h("div", { class: "ennu-hint" },
        h("p", { text: "Beispiele:" }),
        h("ul", null,
          h("li", { text: "https://www.erome.com/a/ALBUMID - ein Album (Bilder + Videos)" }),
          h("li", { text: "https://www.erome.com/USERNAME - alle Alben eines Users" }),
          h("li", { text: "https://www.erome.com/search?q=tag - erome-Suche" }),
          h("li", { text: "https://nudostar.tv/models/SLUG/ oder einfach der Model-Name" }))));
      return;
    }
    if (p.type === "listing") return renderListing(body, p.listing);
    renderGallery(body, p);
  }

  function renderListing(body, l) {
    var notImported = l.albums.filter(function (a) { return !a.imported; });
    body.appendChild(h("div", { class: "ennu-row ennu-toolbar" },
      h("b", { text: (l.type === "user" ? "User " : l.type === "search" ? "Suche " : "") + l.label + " - Seite " + l.page }),
      h("button", { class: "btn btn-secondary btn-sm", disabled: l.page <= 1 || S.busy,
        onclick: function () { openInput(S.input, l.page - 1); } }, "← Zurück"),
      h("button", { class: "btn btn-secondary btn-sm", disabled: !l.has_more || S.busy,
        onclick: function () { openInput(S.input, l.page + 1); } }, "Weiter →"),
      l.type === "user" ? (l.watch
        ? h("span", { class: "ennu-badge ennu-ok", text: "in meiner Liste" })
        : h("button", { class: "btn btn-secondary btn-sm", onclick: function () {
            guarded(async function () {
              await op({ mode: "watch_add", site: "erome", key: l.label, onlyNew: false });
              S.preview.listing.watch = { key: l.label };
              setMessage("ok", "User " + l.label + " in meine Liste aufgenommen.");
            });
          } }, "User in meine Liste")) : null,
      h("span", { class: "ennu-small", text: notImported.length + " von " + l.albums.length + " Alben noch nicht importiert - Album anklicken zum Auswählen" })));
    body.appendChild(h("div", { class: "ennu-grid" }, l.albums.map(function (a) {
      return h("div", { class: "ennu-card" + (a.imported ? " ennu-imported" : ""),
        onclick: function () { openInput(a.url); } },
        h("img", { src: a.thumb, loading: "lazy", referrerpolicy: "no-referrer" }),
        h("div", { class: "ennu-card-title", text: a.title }),
        h("div", { class: "ennu-card-meta" },
          a.user ? "@" + a.user + " · " : "",
          (a.images ? a.images + " 🖼 " : "") + (a.videos ? a.videos + " 🎬" : ""),
          a.imported ? h("span", { class: "ennu-badge ennu-ok", text: "importiert" }) : null));
    })));
  }

  var GRID_PAGE = 120;

  function renderGallery(body, p) {
    var items = p.items;
    var head;
    if (p.type === "model") {
      var m = p.model;
      head = h("div", { class: "ennu-info" },
        h("h3", null, m.name, " ", h("a", { href: m.page_url, target: "_blank", rel: "noreferrer", text: "↗" })),
        m.aliases.length ? h("div", { text: "Aliase: " + m.aliases.join(", ") }) : null,
        h("div", { text: m.count + " Bilder · " + p.imported + " bereits importiert" +
          (p.watch ? " · in meiner Liste" : "") }));
    } else {
      var a = p.album;
      head = h("div", { class: "ennu-info" },
        h("h3", null, a.title, " ", h("a", { href: a.page_url, target: "_blank", rel: "noreferrer", text: "↗" })),
        h("div", null, a.user ? h("a", { href: "#", onclick: function (e) { e.preventDefault(); openInput("https://www.erome.com/" + a.user); }, text: "@" + a.user }) : "",
          " · " + a.images + " Bilder · " + a.videos + " Videos" + (a.date ? " · " + a.date : "") +
          " · " + p.imported + " bereits importiert"),
        a.tags.length ? h("div", { class: "ennu-tags" }, a.tags.map(function (t) { return h("span", { class: "ennu-tag", text: "#" + t }); })) : null);
    }
    body.appendChild(head);
    if (!items.length) {
      body.appendChild(h("div", { class: "ennu-alert ennu-alert-warn",
        text: "Keine ladbaren Dateien gefunden - die Seite ist leer, privat/nur mit Login sichtbar oder hat ihr Layout geändert." }));
      return;
    }
    var count = Object.keys(S.selected).length;
    function selectWhere(fn) { S.selected = {}; items.forEach(function (i) { if (fn(i)) S.selected[i.key] = true; }); render(); }
    body.appendChild(h("div", { class: "ennu-row ennu-toolbar" },
      h("b", { text: count + " ausgewählt" }),
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () { selectWhere(function () { return true; }); } }, "Alle"),
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () { selectWhere(function (i) { return !i.imported; }); } }, "Nur neue"),
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () { selectWhere(function () { return false; }); } }, "Keine"),
      p.type === "album" && p.album.videos ? h("button", { class: "btn btn-secondary btn-sm",
        onclick: function () { selectWhere(function (i) { return i.kind === "image" && !i.imported; }); } }, "Nur Bilder") : null,
      h("button", { class: "btn btn-primary", disabled: !count || S.busy, onclick: startReview }, "Weiter: Metadaten prüfen →")));

    var pages = Math.ceil(items.length / GRID_PAGE);
    var slice = items.slice(S.gridPage * GRID_PAGE, (S.gridPage + 1) * GRID_PAGE);
    body.appendChild(h("div", { class: "ennu-grid ennu-grid-media" }, slice.map(function (i) {
      var sel = !!S.selected[i.key];
      return h("div", { class: "ennu-media" + (sel ? " ennu-sel" : "") + (i.imported ? " ennu-imported" : ""),
        onclick: function () { if (sel) delete S.selected[i.key]; else S.selected[i.key] = true; render(); } },
        h("img", { src: i.thumb, loading: "lazy", referrerpolicy: "no-referrer" }),
        h("span", { class: "ennu-num", text: (i.kind === "video" ? "🎬 " : "") + "#" + i.num }),
        i.imported ? h("span", { class: "ennu-badge ennu-ok ennu-corner", text: "✓" }) : null,
        h("span", { class: "ennu-check", text: sel ? "☑" : "☐" }));
    })));
    if (pages > 1) {
      var nav = h("div", { class: "ennu-row ennu-pages" });
      for (var n = 0; n < pages; n++) {
        (function (n) {
          nav.appendChild(h("button", { class: "btn btn-sm " + (n === S.gridPage ? "btn-primary" : "btn-secondary"),
            onclick: function () { S.gridPage = n; render(); window.scrollTo(0, 0); } }, String(n + 1)));
        })(n);
      }
      body.appendChild(nav);
    }
  }

  function startReview() {
    guarded(async function () {
      var reviewed = await op({ mode: "review", draft: S.preview.draft });
      reviewed.organized = false;
      reviewed.watch = S.preview.type === "model" && !S.preview.watch;
      S.review = reviewed;
    });
  }

  // ------------------------------------------------------------- review
  var STATUS_LABEL = { exists: "vorhanden", mapped: "gemappt", missing: "neu", ignored: "ignoriert" };

  function entityRow(kind, e, onRemove) {
    var row = h("div", { class: "ennu-entity" });
    function draw() {
      clear(row);
      var target = e.action === "use" ? (e.target || e.name) : e.action === "create" ? e.name + " (wird angelegt)" : "-";
      var actions = h("select", { class: "form-control form-control-sm ennu-select",
        onchange: function () { e.action = actions.value; draw(); } },
        e.id ? h("option", { value: "use", text: "Verwenden: " + (e.target || e.name) }) : null,
        h("option", { value: "create", text: "Neu anlegen" }),
        h("option", { value: "skip", text: "Ignorieren" }));
      actions.value = e.action;
      var search = h("input", { class: "form-control form-control-sm ennu-map-input", placeholder: "… oder mappen auf (suchen)" });
      var results = h("div", { class: "ennu-map-results" });
      var timer = null;
      search.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(async function () {
          clear(results);
          if (!search.value.trim()) return;
          try {
            var list = await op({ mode: "search_entities", kind: kind, q: search.value.trim() });
            list.forEach(function (x) {
              results.appendChild(h("button", { class: "btn btn-sm btn-outline-secondary", onclick: function () {
                e.id = x.id; e.target = x.name; e.action = "use"; e.status = "mapped"; draw();
              } }, x.name));
            });
          } catch (err) { results.textContent = err.message; }
        }, 300);
      });
      append(row, [
        h("span", { class: "ennu-entity-name", text: e.name + (e.marker ? " (Import-Markierung)" : "") }),
        h("span", { class: "ennu-badge ennu-st-" + e.status, text: STATUS_LABEL[e.status] || e.status }),
        actions,
        e.action === "skip" && !e.marker ? h("label", { class: "ennu-small" },
          h("input", { type: "checkbox", checked: e.remember_ignore, onchange: function (ev) { e.remember_ignore = ev.target.checked; } }),
          " immer ignorieren") : null,
        h("span", { class: "ennu-entity-target", text: "→ " + target }),
        search, results,
        onRemove ? h("button", { class: "btn btn-sm btn-link", onclick: onRemove }, "✕") : null
      ]);
    }
    draw();
    return row;
  }

  function renderReview(body) {
    var r = S.review;
    var p = S.preview;
    var selectedCount = Object.keys(S.selected).length;
    body.appendChild(h("div", { class: "ennu-row" },
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () { S.review = null; render(); } }, "← Zurück zur Auswahl"),
      h("b", { text: selectedCount + " Datei(en) werden importiert" })));

    var form = h("div", { class: "ennu-review" });
    form.appendChild(h("label", { text: "Titel" }));
    form.appendChild(h("input", { class: "form-control", value: r.title, oninput: function (ev) { r.title = ev.target.value; } }));
    form.appendChild(h("div", { class: "ennu-row" },
      h("label", { text: "Datum " }),
      h("input", { class: "form-control ennu-date", type: "date", value: r.date || "", onchange: function (ev) { r.date = ev.target.value || null; } }),
      h("label", { class: "ennu-small" }, h("input", { type: "checkbox", checked: r.organized, onchange: function (ev) { r.organized = ev.target.checked; } }), " als organisiert markieren"),
      p.type === "model" && !p.watch ? h("label", { class: "ennu-small" },
        h("input", { type: "checkbox", checked: r.watch, onchange: function (ev) { r.watch = ev.target.checked; } }),
        " Model in meine Liste aufnehmen") : null));
    if (p.type === "album") {
      form.appendChild(h("label", { text: "Beschreibung" }));
      form.appendChild(h("textarea", { class: "form-control", rows: 2, oninput: function (ev) { r.details = ev.target.value; } }, r.details || ""));
    }

    form.appendChild(h("h4", { text: "Performer" }));
    r.performers.forEach(function (e, idx) {
      form.appendChild(entityRow("performer", e, function () { r.performers.splice(idx, 1); render(); }));
    });
    var addPerf = h("input", { class: "form-control form-control-sm ennu-add", placeholder: "Performer hinzufügen (Name, Enter)",
      onkeydown: function (ev) {
        if (ev.key !== "Enter" || !addPerf.value.trim()) return;
        var name = addPerf.value.trim();
        guarded(async function () {
          var rv = await op({ mode: "review", draft: { performers: [{ name: name }], tags: [] } });
          r.performers.push(rv.performers[0]);
        });
      } });
    form.appendChild(addPerf);

    form.appendChild(h("h4", { text: "Studio" }));
    if (r.studio) form.appendChild(entityRow("studio", r.studio, function () { r.studio = null; render(); }));
    else form.appendChild(h("div", { class: "ennu-small", text: "kein Studio" }));

    form.appendChild(h("h4", { text: "Tags (" + r.tags.length + ")" }));
    form.appendChild(h("div", { class: "ennu-row" },
      h("button", { class: "btn btn-sm btn-secondary", onclick: function () { r.tags.forEach(function (t) { if (t.status === "missing") t.action = "create"; }); render(); } }, "alle neuen anlegen"),
      h("button", { class: "btn btn-sm btn-secondary", onclick: function () { r.tags.forEach(function (t) { if (t.status === "missing") t.action = "skip"; }); render(); } }, "alle neuen ignorieren")));
    r.tags.forEach(function (e, idx) {
      form.appendChild(entityRow("tag", e, function () { r.tags.splice(idx, 1); render(); }));
    });
    var addTag = h("input", { class: "form-control form-control-sm ennu-add", placeholder: "Tag hinzufügen (Name, Enter)",
      onkeydown: function (ev) {
        if (ev.key !== "Enter" || !addTag.value.trim()) return;
        var name = addTag.value.trim();
        guarded(async function () {
          var rv = await op({ mode: "review", draft: { performers: [], tags: [{ name: name }] } });
          r.tags.push(rv.tags[0]);
        });
      } });
    form.appendChild(addTag);

    form.appendChild(h("div", { class: "ennu-row ennu-submit" },
      h("button", { class: "btn btn-primary btn-lg", disabled: S.busy, onclick: submitImport }, "Importieren")));
    body.appendChild(form);
  }

  function submitImport() {
    var p = S.preview;
    var r = S.review;
    var key = p.type === "model" ? p.model.slug : p.album.id;
    var selected = Object.keys(S.selected);
    var all = selected.length === p.items.length;
    var reviewed = { title: r.title, date: r.date, details: r.details, urls: r.urls,
      performers: r.performers, studio: r.studio, tags: r.tags };
    guarded(async function () {
      var res = await op({ mode: "enqueue", site: p.site, key: key, selected: all ? null : selected,
        reviewed: reviewed, organized: r.organized, watch: !!r.watch });
      S.review = null;
      S.preview = null;
      S.tab = "queue";
      S.message = { kind: "ok", text: res.files + " Datei(en) eingereiht. Download läuft als Stash-Task (Job " + res.job_id + "), danach Scan und Metadaten." };
      loadQueue();
    });
  }

  // -------------------------------------------------------------- queue
  var STATUS_DE = { pending: "wartet", downloading: "lädt", downloaded: "wartet auf Scan", done: "fertig", failed: "Fehler" };

  async function loadQueue() {
    try { S.queue = await op({ mode: "queue_list" }); } catch (e) { S.message = { kind: "error", text: e.message }; }
    render();
    clearTimeout(S.queueTimer);
    var active = (S.queue || []).some(function (q) { return q.status !== "done" && q.status !== "failed"; });
    if (active && S.tab === "queue" && root && document.body.contains(root)) {
      S.queueTimer = setTimeout(loadQueue, 4000);
    }
  }

  function renderQueue(body) {
    body.appendChild(h("div", { class: "ennu-row ennu-toolbar" },
      h("button", { class: "btn btn-secondary btn-sm", onclick: loadQueue }, "Aktualisieren"),
      h("button", { class: "btn btn-primary btn-sm", onclick: function () {
        guarded(async function () { var r = await op({ mode: "start_queue" }); setMessage("ok", "Warteschlange gestartet (Job " + r.job_id + ")"); loadQueue(); });
      } }, "Warteschlange starten"),
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () {
        guarded(async function () { await op({ mode: "queue_retry" }); loadQueue(); });
      } }, "Fehlgeschlagene wiederholen"),
      h("button", { class: "btn btn-secondary btn-sm", onclick: function () {
        guarded(async function () { await op({ mode: "queue_delete", statuses: ["done"] }); loadQueue(); });
      } }, "Fertige entfernen")));
    var q = S.queue || [];
    if (!q.length) { body.appendChild(h("p", { text: "Warteschlange ist leer." })); return; }
    body.appendChild(h("table", { class: "table table-sm ennu-table" },
      h("thead", null, h("tr", null, ["#", "Seite", "Titel", "Dateien", "Status", "Info", "Geändert", ""].map(function (t) { return h("th", { text: t }); }))),
      h("tbody", null, q.map(function (e) {
        return h("tr", null,
          h("td", { text: e.id }),
          h("td", { text: e.site }),
          h("td", null, h("a", { href: e.source_url, target: "_blank", rel: "noreferrer", text: e.title || e.source_url })),
          h("td", { text: e.lazy ? "?" : e.files }),
          h("td", null, h("span", { class: "ennu-badge ennu-q-" + e.status, text: STATUS_DE[e.status] || e.status })),
          h("td", { class: "ennu-small", text: e.message || "" }),
          h("td", { class: "ennu-small", text: fmtTime(e.updated_at) }),
          h("td", null,
            e.status === "failed" ? h("button", { class: "btn btn-sm btn-link", onclick: function () {
              guarded(async function () { await op({ mode: "queue_retry", id: e.id }); loadQueue(); });
            } }, "↻") : null,
            h("button", { class: "btn btn-sm btn-link", onclick: function () {
              guarded(async function () { await op({ mode: "queue_delete", id: e.id }); loadQueue(); });
            } }, "✕")));
      }))));
  }

  // -------------------------------------------------------------- watch
  async function loadWatch() {
    try { S.watch = await op({ mode: "watch_list" }); } catch (e) { S.message = { kind: "error", text: e.message }; }
    render();
  }

  var SITE_LABEL = { "nudostar": "NudoStar", "erome": "erome User", "erome-album": "erome Album" };

  function entryUrl(e) {
    if (e.site === "nudostar") return "https://nudostar.tv/models/" + e.key + "/";
    if (e.site === "erome-album") return "https://www.erome.com/a/" + e.key;
    return "https://www.erome.com/" + e.key;
  }

  function renderWatch(body) {
    var site = h("select", { class: "form-control ennu-select" },
      h("option", { value: "nudostar", text: "NudoStar Model" }), h("option", { value: "erome", text: "erome User / Album" }));
    var key = h("input", { class: "form-control", placeholder: "Name, Slug oder URL" });
    var folder = h("input", { class: "form-control", placeholder: "Unterordner (optional)" });
    body.appendChild(h("div", { class: "ennu-row ennu-toolbar" }, site, key, folder,
      h("button", { class: "btn btn-secondary", onclick: function () {
        if (!key.value.trim()) return;
        guarded(async function () {
          await op({ mode: "watch_add", site: site.value, key: key.value.trim(), folder: folder.value.trim() || null });
          key.value = ""; folder.value = ""; await loadWatch();
        });
      } }, "Hinzufügen"),
      h("button", { class: "btn btn-secondary", title: "Zählt pro Eintrag Bilder/Alben und wie viele davon schon importiert sind. Lädt nichts herunter.",
        onclick: function () {
          guarded(async function () { var r = await op({ mode: "watch_run" }); setMessage("ok", "Zählen läuft als Stash-Task (Job " + r.job_id + "). Danach 'Aktualisieren' klicken."); });
        } }, "Zahlen aktualisieren"),
      h("button", { class: "btn btn-secondary", onclick: loadWatch }, "Aktualisieren")));

    var all = S.watch || [];
    if (!all.length) { body.appendChild(h("p", { text: "Liste ist leer. Tipp: Tab Migration → alte accounts_v2.db oder Firefox-Lesezeichen hochladen." })); return; }
    var filterText = (S.watchFilter || "").toLowerCase();
    var siteFilter = S.watchSite || "";
    var w = all.filter(function (e) {
      if (siteFilter && e.site !== siteFilter) return false;
      if (S.watchOnlyNew && !(e.new_count > 0)) return false;
      return !filterText || (e.key + " " + (e.label || "") + " " + (e.folder || "")).toLowerCase().indexOf(filterText) >= 0;
    });
    if (S.watchSort === "new") w.sort(function (a, b) { return (b.new_count || 0) - (a.new_count || 0); });
    else if (S.watchSort === "checked") w.sort(function (a, b) { return (b.last_checked || 0) - (a.last_checked || 0); });
    var filter = h("input", { class: "form-control ennu-map-input", placeholder: "Suchen … (Enter)", value: S.watchFilter || "",
      onkeydown: function (ev) { if (ev.key === "Enter") { S.watchFilter = filter.value; render(); } } });
    var siteSel = h("select", { class: "form-control ennu-select", onchange: function () { S.watchSite = siteSel.value; render(); } },
      h("option", { value: "", text: "alle Seiten" }), Object.keys(SITE_LABEL).map(function (k) { return h("option", { value: k, text: SITE_LABEL[k] }); }));
    siteSel.value = siteFilter;
    var sortSel = h("select", { class: "form-control ennu-select", onchange: function () { S.watchSort = sortSel.value; render(); } },
      h("option", { value: "", text: "Sortierung: Name" }), h("option", { value: "new", text: "Sortierung: meiste neue" }),
      h("option", { value: "checked", text: "Sortierung: zuletzt gezählt" }));
    sortSel.value = S.watchSort || "";
    body.appendChild(h("div", { class: "ennu-row" }, filter, siteSel, sortSel,
      h("label", { class: "ennu-small" }, h("input", { type: "checkbox", checked: !!S.watchOnlyNew, onchange: function (ev) { S.watchOnlyNew = ev.target.checked; render(); } }), " nur mit neuen"),
      h("span", { class: "ennu-small", text: all.length + " Einträge" + (w.length !== all.length ? ", " + w.length + " passend" : "") + (w.length > 300 ? " (300 angezeigt)" : "") })));
    body.appendChild(h("p", { class: "ennu-small", text: "Name anklicken → Vorschau öffnen, Bilder auswählen, Metadaten prüfen, importieren. Hier wird nichts automatisch heruntergeladen. 'Zahlen aktualisieren' zählt nur (pro Lauf die am längsten ungezählten Einträge, Einstellung 'Watchlist entries per run'); ↻ zählt einen einzelnen Eintrag sofort." }));
    w = w.slice(0, 300);
    body.appendChild(h("table", { class: "table table-sm ennu-table" },
      h("thead", null, h("tr", null, ["Aktiv", "Art", "Name", "Ordner", "Importiert", "Neu", "Gezählt", ""].map(function (t) { return h("th", { text: t }); }))),
      h("tbody", null, w.map(function (e) {
        var url = entryUrl(e);
        var counted = e.total_count !== null && e.total_count !== undefined;
        return h("tr", { class: e.enabled ? "" : "ennu-disabled" },
          h("td", null, h("input", { type: "checkbox", checked: !!e.enabled, onchange: function (ev) {
            op({ mode: "watch_set", site: e.site, key: e.key, enabled: ev.target.checked }).then(loadWatch);
          } })),
          h("td", { class: "ennu-small", text: SITE_LABEL[e.site] || e.site }),
          h("td", null, h("a", { href: "#", onclick: function (ev) { ev.preventDefault(); S.tab = "browse"; openInput(url); }, text: e.label || e.key }),
            " ", h("a", { href: url, target: "_blank", rel: "noreferrer", text: "↗" }),
            e.site === "nudostar" && e.last_num ? h("div", { class: "ennu-small", text: "alter Scraper: bis #" + e.last_num }) : null),
          h("td", { class: "ennu-small", text: e.site === "nudostar" ? e.folder : "" }),
          h("td", { text: counted ? e.imported_count + " / " + e.total_count : "-" }),
          h("td", null, (e.last_result || "").indexOf("Fehler") === 0
            ? h("span", { class: "ennu-badge ennu-q-failed", title: e.last_result, text: "Fehler" })
            : counted ? h("span", { class: "ennu-badge " + (e.new_count ? "ennu-st-missing" : "ennu-ok"), text: String(e.new_count) }) : "?"),
          h("td", { class: "ennu-small", title: e.last_result || "", text: fmtTime(e.last_checked) }),
          h("td", null,
            h("button", { class: "btn btn-sm btn-link", title: "jetzt zählen (lädt nichts herunter)", onclick: function () {
              guarded(async function () { var r = await op({ mode: "watch_check_now", only: [{ site: e.site, key: e.key }] }); await loadWatch(); setMessage("ok", (e.label || e.key) + ": " + ((r.results[0] || {}).result || "")); });
            } }, "↻"),
            h("button", { class: "btn btn-sm btn-link", title: "entfernen", onclick: function () {
              if (!confirm((e.label || e.key) + " aus der Liste entfernen?")) return;
              guarded(async function () { await op({ mode: "watch_remove", site: e.site, key: e.key }); await loadWatch(); });
            } }, "✕")));
      }))));
  }

  // ------------------------------------------------------------ migrate
  async function loadMappings() {
    try {
      S.env = await op({ mode: "env" });
      S.mappings = await op({ mode: "mappings_list" });
    } catch (e) { S.message = { kind: "error", text: e.message }; }
    render();
  }

  function renderMigrate(body) {
    var file = h("input", { type: "file", class: "form-control-file", accept: ".db,.sqlite,.html,.htm,.json,.txt" });
    body.appendChild(h("h3", { text: "Alte Daten übernehmen" }));
    body.appendChild(h("p", { class: "ennu-small", html:
      "Unterstützt: <b>accounts_v2.db</b> / accounts.db (alter NudoStar-Scraper), Firefox-Lesezeichen-Export " +
      "(<i>Lesezeichen verwalten → Importieren und Sichern → Lesezeichen nach HTML exportieren</i> oder <i>Sichern…</i> als .json), " +
      "Firefox <b>places.sqlite</b> (bei geschlossenem Firefox kopieren) oder eine Textdatei mit URLs." }));
    body.appendChild(h("div", { class: "ennu-row" }, file,
      h("button", { class: "btn btn-secondary", onclick: function () {
        var f = file.files && file.files[0];
        if (!f) return;
        if (f.size > 40 * 1024 * 1024) { setMessage("error", "Datei zu groß (>40 MB). Bitte den Lesezeichen-Export statt places.sqlite verwenden."); return; }
        var reader = new FileReader();
        reader.onload = function () {
          var b64 = String(reader.result).split(",")[1] || "";
          guarded(async function () { S.migration = await op({ mode: "migrate_analyze", filename: f.name, data: b64 }); });
        };
        reader.readAsDataURL(f);
      } }, "Analysieren")));

    var m = S.migration;
    if (m) {
      var opts = { onlyNew: false, watchModels: true, watchUsers: true, albums: true };
      function cb(k, label) {
        return h("label", { class: "ennu-small ennu-block" },
          h("input", { type: "checkbox", checked: opts[k], onchange: function (ev) { opts[k] = ev.target.checked; } }), " " + label);
      }
      var fromDb = m.nudostar.filter(function (n) { return n.source === "accounts-db"; }).length;
      body.appendChild(h("div", { class: "ennu-migration" },
        h("b", { text: "Erkannt (" + m.kind + "): " }),
        m.nudostar.length + " NudoStar-Models (" + fromDb + " aus DB mit Download-Stand), " +
        m.erome_users.length + " erome-User, " + m.erome_albums.length + " erome-Alben",
        h("details", null, h("summary", { text: "Liste anzeigen" }),
          h("div", { class: "ennu-small ennu-list" },
            m.nudostar.length > 500 ? h("div", { text: "(nur die ersten 500 NudoStar-Einträge angezeigt)" }) : null,
            m.nudostar.slice(0, 500).map(function (n) { return h("div", { text: "nudostar: " + n.slug + (n.folder !== n.slug ? " → " + n.folder : "") + (n.num ? " (bis #" + n.num + ")" : "") }); }),
            m.erome_users.map(function (u) { return h("div", { text: "erome user: " + u }); }),
            m.erome_albums.map(function (a) { return h("div", { text: "erome album: " + a }); }))),
        h("p", { class: "ennu-small", text: "Es wird nur in deine Liste übernommen - heruntergeladen wird nichts. NudoStar: alle Bilder, die noch nicht in Stash importiert sind, gelten als neu (also ab #1); der Stand des alten Scrapers wird nur als Info gespeichert." }),
        cb("watchModels", "NudoStar-Models in meine Liste"),
        cb("watchUsers", "erome-User in meine Liste"),
        cb("albums", "erome-Alben in meine Liste"),
        cb("onlyNew", "erome-User: vorhandene Alben als bekannt markieren (nur künftige zählen als neu)"),
        h("button", { class: "btn btn-primary", onclick: function () {
          guarded(async function () {
            var st = await op({ mode: "migrate_apply", options: opts });
            S.migration = null;
            setMessage("ok", "Übernommen: " + st.nudostar_added + " Models neu, " + st.nudostar_updated + " aktualisiert, " +
              st.erome_users_added + " erome-User, " + st.erome_albums_added + " erome-Alben, " + st.skipped + " schon vorhanden. Weiter im Tab 'Meine Liste'.");
          });
        } }, "Übernehmen")));
    }

    var env = S.env;
    body.appendChild(h("h3", { text: "Status" }));
    if (env) {
      body.appendChild(h("table", { class: "table table-sm ennu-table ennu-kv" }, h("tbody", null,
        [["Version", env.version], ["Bilder-Ordner", env.imagePath || "(nicht gesetzt)"], ["Video-Ordner", env.videoPath || "(nicht gesetzt)"],
         ["erome-Uploader als", env.uploaderAs], ["Import-Markierungs-Tag", env.markerTag || "(keiner)"],
         ["Unbekannte Tags automatisch anlegen (nur Massen-Download-Task)", env.autoCreateTags ? "ja" : "nein"],
         ["erome-Videos überspringen", env.skipVideos ? "ja" : "nein"],
         ["Daten-Ordner", env.dataDir], ["Importierte Dateien", env.history], ["Meine Liste", env.watchlist],
         ["Warteschlange", JSON.stringify(env.queue)]].map(function (kv) {
          return h("tr", null, h("th", { text: kv[0] }), h("td", { text: String(kv[1]) }));
        }))));
    }
    body.appendChild(h("h3", { text: "Gespeicherte Mappings" }));
    var maps = S.mappings || [];
    if (!maps.length) body.appendChild(h("p", { class: "ennu-small", text: "Noch keine. Mappings entstehen in der Metadaten-Prüfung (\"mappen auf\" oder \"immer ignorieren\")." }));
    else body.appendChild(h("table", { class: "table table-sm ennu-table" }, h("tbody", null, maps.map(function (mp) {
      return h("tr", null, h("td", { text: mp.kind }), h("td", { text: mp.source }),
        h("td", { text: mp.ignore ? "ignorieren" : "→ " + mp.target_name }),
        h("td", null, h("button", { class: "btn btn-sm btn-link", onclick: function () {
          guarded(async function () { await op({ mode: "mapping_delete", kind: mp.kind, source: mp.source }); await loadMappings(); });
        } }, "✕")));
    }))));
  }

  // ------------------------------------------------------------- mount
  function mount(el) {
    root = el;
    render();
    op({ mode: "env" }).then(function (env) { S.env = env; render(); })
      .catch(function (e) { S.message = { kind: "error", text: "Plugin-Backend nicht erreichbar: " + e.message }; render(); });
    onTab();
  }

  function registerRoute() {
    var api = window.PluginApi;
    if (!api || !api.register || !api.register.route || !api.React) return false;
    var React = api.React;
    function Page() {
      var ref = React.useRef(null);
      React.useEffect(function () {
        if (ref.current) mount(ref.current);
        return function () { root = null; clearTimeout(S.queueTimer); };
      }, []);
      return React.createElement("div", { ref: ref, className: "ennu-root" });
    }
    api.register.route(ROUTE, Page);
    return true;
  }

  function goTo(ev) {
    var api = window.PluginApi;
    var hist = api && api.utils && api.utils.history;
    if (ev) ev.preventDefault();
    if (hist && hist.push) hist.push(ROUTE);
    else if (window.history && window.history.pushState) {
      window.history.pushState({}, "", ROUTE);
      window.dispatchEvent(new PopStateEvent("popstate"));
    } else window.location.href = ROUTE;
  }

  function registerNav() {
    var api = window.PluginApi;
    if (!api || !api.patch || !api.React) return;
    var React = api.React;
    try {
      api.patch.before("MainNavBar.MenuItems", function (props) {
        var link = React.createElement("div",
          { key: "ennu-nav", className: "col-4 col-sm-3 col-md-2 col-lg-auto nav-link", "data-ennu-nav": "1" },
          React.createElement("a", {
            href: ROUTE, onClick: goTo,
            className: "minimal p-4 p-xl-2 d-flex d-xl-inline-block flex-column justify-content-between align-items-center btn btn-primary"
          }, React.createElement("span", null, NAV_LABEL)));
        return [Object.assign({}, props, { children: [].concat(props.children || [], [link]) })];
      });
    } catch (e) { console.warn("ENNU: nav patch failed", e); }
  }

  // Fallback if the nav patch is unavailable in this Stash version.
  function ensureNavFallback() {
    if (document.querySelector("[data-ennu-nav]")) return;
    var nav = document.querySelector(".navbar-nav");
    if (!nav) return;
    var a = h("a", { href: ROUTE, class: "nav-link ennu-nav-fallback", "data-ennu-nav": "1", onclick: goTo }, NAV_LABEL);
    nav.appendChild(a);
  }

  registerRoute();
  registerNav();
  var tries = 0;
  var navTimer = setInterval(function () {
    ensureNavFallback();
    if (++tries > 20 || document.querySelector("[data-ennu-nav]")) clearInterval(navTimer);
  }, 1000);
})();
