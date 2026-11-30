// Perron themes — presets, the custom-theme editor, and the boot step that
// applies the chosen theme before the first paint.
//
// Why client-side: a theme is a property of the phone or laptop you are
// holding, not of the account (a dark kitchen tablet and a bright office
// screen can share one login). It also keeps the feature free of a schema
// migration and of new POST endpoints. Everything lives in localStorage under
// one key; nothing about it ever reaches the server.
//
// Loaded synchronously in <head> (not `defer`): the boot step must run before
// <body> is painted or every page load flashes the default palette first.
// Kept in a file rather than inline so the CSP stays `script-src 'self'`.
(function () {
  "use strict";

  var KEY = "perron.theme.v1";

  // The tokens a theme may set. Names match the custom properties in
  // style.css; the labels are what the editor shows.
  var TOKENS = [
    ["bg", "Hintergrund"],
    ["card", "Karten"],
    ["ink", "Text"],
    ["muted", "Nebentext"],
    ["line", "Linien"],
    ["accent", "Akzent"],
    ["accent-ink", "Text auf Akzent"],
    ["ok", "Erfolg"],
    ["warn", "Warnung"],
    ["err", "Fehler"]
  ];

  var FONTS = {
    system: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    serif: 'ui-serif, "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif',
    mono: 'ui-monospace, "Cascadia Mono", SFMono-Regular, Menlo, Consolas, monospace',
    rounded: 'ui-rounded, "SF Pro Rounded", "Nunito", "Segoe UI", system-ui, sans-serif'
  };
  var FONT_LABELS = { system: "System", serif: "Serif", mono: "Monospace", rounded: "Gerundet" };

  // Built-in templates. `system` is not listed: it is the absence of a theme
  // (the stylesheet's own light/dark palette, following the OS setting).
  var PRESETS = [
    {
      id: "catppuccin",
      name: "Catppuccin Mocha",
      note: "Pastell auf Mitternacht — die beliebte Community-Palette.",
      font: "system", radius: 14,
      colors: {
        bg: "#181825", card: "#1e1e2e", ink: "#cdd6f4", muted: "#a6adc8",
        line: "#313244", accent: "#cba6f7", "accent-ink": "#11111b",
        ok: "#a6e3a1", warn: "#fab387", err: "#f38ba8"
      }
    },
    {
      id: "anzeigetafel",
      name: "Anzeigetafel",
      note: "Bernstein-LEDs auf Schwarz, wie die alte Bahnsteiganzeige.",
      font: "mono", radius: 3,
      colors: {
        bg: "#0a0906", card: "#13110b", ink: "#ffb000", muted: "#a8802a",
        line: "#2e2716", accent: "#ffb000", "accent-ink": "#0a0906",
        ok: "#8fd65c", warn: "#ffd84d", err: "#ff5b3a"
      }
    },
    {
      id: "melange",
      name: "Melange",
      note: "Kaffeehaus: Milchschaum, Marmortisch und ein Hauch Zimt.",
      font: "serif", radius: 18,
      colors: {
        bg: "#f2ebdf", card: "#fbf7f0", ink: "#3a2a1f", muted: "#86705f",
        line: "#e0d3c0", accent: "#8b4a2e", "accent-ink": "#fff8ee",
        ok: "#4c7a37", warn: "#a8661a", err: "#a5302b"
      }
    },
    {
      id: "nachtlinie",
      name: "Nachtlinie",
      note: "Neon im Nachtbus — Magenta und Türkis um halb drei.",
      font: "rounded", radius: 12,
      colors: {
        bg: "#0c0a1d", card: "#15122c", ink: "#f1eaff", muted: "#9c91c9",
        line: "#2b2552", accent: "#ff3d9a", "accent-ink": "#0c0a1d",
        ok: "#3cf0c0", warn: "#ffc24d", err: "#ff5470"
      }
    }
  ];

  // ------------------------------------------------------------------ storage
  // localStorage can throw (private mode, blocked site data); a theme is a
  // nicety, so every failure falls back to the stylesheet's own palette.
  function load() {
    try {
      var raw = window.localStorage.getItem(KEY);
      var data = raw ? JSON.parse(raw) : null;
      if (data && typeof data === "object") {
        return { active: String(data.active || "system"), custom: Array.isArray(data.custom) ? data.custom : [] };
      }
    } catch (e) { /* fall through */ }
    return { active: "system", custom: [] };
  }

  function save(state) {
    try { window.localStorage.setItem(KEY, JSON.stringify(state)); return true; }
    catch (e) { return false; }
  }

  // --------------------------------------------------------------- validation
  var HEX = /^#[0-9a-f]{6}$/i;

  // Anything from storage or an import is untrusted input: only known tokens
  // with plain #rrggbb values survive, so nothing can smuggle CSS in.
  function sanitize(theme) {
    if (!theme || typeof theme !== "object") return null;
    var colors = {};
    var src = theme.colors || {};
    for (var i = 0; i < TOKENS.length; i++) {
      var k = TOKENS[i][0];
      if (typeof src[k] !== "string" || !HEX.test(src[k])) return null;
      colors[k] = src[k].toLowerCase();
    }
    var radius = parseInt(theme.radius, 10);
    if (!(radius >= 0 && radius <= 24)) radius = 12;
    var font = FONTS[theme.font] ? theme.font : "system";
    var name = String(theme.name || "Eigenes Theme").replace(/[\u0000-\u001f]/g, "").trim().slice(0, 40) || "Eigenes Theme";
    var id = /^custom-[a-z0-9]{1,24}$/.test(theme.id || "") ? theme.id : "custom-" + Date.now().toString(36);
    return { id: id, name: name, font: font, radius: radius, colors: colors };
  }

  function find(state, id) {
    for (var i = 0; i < PRESETS.length; i++) if (PRESETS[i].id === id) return PRESETS[i];
    for (var j = 0; j < state.custom.length; j++) {
      var t = sanitize(state.custom[j]);
      if (t && t.id === id) return t;
    }
    return null;
  }

  // -------------------------------------------------------------------- apply
  function apply(theme) {
    var root = document.documentElement;
    var style = root.style;
    if (!theme) {
      for (var i = 0; i < TOKENS.length; i++) style.removeProperty("--" + TOKENS[i][0]);
      style.removeProperty("--radius");
      style.removeProperty("--font");
      root.removeAttribute("data-theme");
      root.style.removeProperty("color-scheme");
      setThemeColor(null);
      return;
    }
    for (var j = 0; j < TOKENS.length; j++) {
      var k = TOKENS[j][0];
      style.setProperty("--" + k, theme.colors[k]);
    }
    style.setProperty("--radius", theme.radius + "px");
    style.setProperty("--font", FONTS[theme.font] || FONTS.system);
    root.setAttribute("data-theme", theme.id);
    // form controls, scrollbars and date pickers follow the palette's lightness
    style.setProperty("color-scheme", luminance(theme.colors.bg) < 0.4 ? "dark" : "light");
    setThemeColor(theme.colors.card);
  }

  // The browser chrome (Android address bar, installed PWA title bar).
  function setThemeColor(color) {
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++) {
      var m = metas[i];
      if (!m.hasAttribute("data-default")) m.setAttribute("data-default", m.getAttribute("content") || "");
      m.setAttribute("content", color || m.getAttribute("data-default"));
    }
  }

  // ----------------------------------------------------------------- contrast
  function channel(c) {
    c /= 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  }
  function luminance(hex) {
    var n = parseInt(hex.slice(1), 16);
    return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
  }
  function contrast(a, b) {
    var la = luminance(a), lb = luminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }

  // ---------------------------------------------------------------- boot step
  var state = load();
  apply(state.active === "system" ? null : find(state, state.active));

  // Another tab changed the theme: follow it.
  window.addEventListener("storage", function (evt) {
    if (evt.key !== KEY) return;
    state = load();
    apply(state.active === "system" ? null : find(state, state.active));
    if (editor) editor.refresh();
  });

  // ------------------------------------------------------------------- editor
  // Only the account page carries [data-theme-editor]; everywhere else this
  // file is just the boot step above.
  var editor = null;

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "text") node.textContent = attrs[k];
      else if (k === "class") node.className = attrs[k];
      else node.setAttribute(k, attrs[k]);
    }
    (children || []).forEach(function (c) { if (c) node.appendChild(c); });
    return node;
  }

  // A preset card is a tiny departure board drawn in the theme's own colours,
  // so you choose by looking at the thing you will get, not at a name.
  function swatch(theme, active) {
    var c = theme ? theme.colors : null;
    var btn = el("button", {
      type: "button",
      class: "theme-card" + (active ? " on" : ""),
      "data-theme-pick": theme ? theme.id : "system",
      "aria-pressed": active ? "true" : "false"
    });
    var board = el("span", { class: "theme-board", "aria-hidden": "true" });
    if (c) {
      board.style.background = c.card;
      board.style.borderColor = c.line;
      board.style.color = c.ink;
      board.style.fontFamily = FONTS[theme.font];
      board.style.borderRadius = Math.min(theme.radius, 14) + "px";
    } else {
      board.className += " theme-board-system";
    }
    var rows = [["U1", "Leopoldau", "3"], ["13A", "Hauptbahnhof", "7"]];
    rows.forEach(function (r, i) {
      var line = el("span", { class: "tb-line", text: r[0] });
      if (c) { line.style.background = i ? c.ok : c.accent; line.style.color = i ? c.bg : c["accent-ink"]; }
      var min = el("span", { class: "tb-min", text: r[2] });
      if (c) min.style.color = i ? c.warn : c.ink;
      var dest = el("span", { class: "tb-dest", text: r[1] });
      board.appendChild(el("span", { class: "tb-row" }, [line, dest, min]));
    });
    var foot = el("span", { class: "tb-foot", text: "Zuletzt aktualisiert" });
    if (c) { foot.style.color = c.muted; foot.style.borderTopColor = c.line; }
    board.appendChild(foot);
    if (c) {
      var wrap = el("span", { class: "theme-board-bg", "aria-hidden": "true" }, [board]);
      wrap.style.background = c.bg;
      btn.appendChild(wrap);
    } else {
      btn.appendChild(el("span", { class: "theme-board-bg theme-board-system-bg", "aria-hidden": "true" }, [board]));
    }
    btn.appendChild(el("span", { class: "theme-name", text: theme ? theme.name : "System" }));
    btn.appendChild(el("span", { class: "theme-note", text: theme ? (theme.note || "Eigenes Theme") : "Hell oder dunkel, wie das Gerät." }));
    return btn;
  }

  function initEditor(root) {
    var gallery = root.querySelector("[data-theme-gallery]");
    var customList = root.querySelector("[data-theme-custom-list]");
    var form = root.querySelector("[data-theme-form]");
    var fields = root.querySelector("[data-theme-fields]");
    var nameInput = root.querySelector("[data-theme-name]");
    var fontSelect = root.querySelector("[data-theme-font]");
    var radiusInput = root.querySelector("[data-theme-radius]");
    var radiusOut = root.querySelector("[data-theme-radius-out]");
    var baseSelect = root.querySelector("[data-theme-base]");
    var checks = root.querySelector("[data-theme-checks]");
    var status = root.querySelector("[data-theme-status]");
    var io = root.querySelector("[data-theme-io]");

    var draft = null;     // the theme being edited (applied live while editing)
    var editingId = null; // id of the saved custom theme being edited, if any

    function say(text) { status.textContent = text || ""; }

    // ---- gallery ---------------------------------------------------------
    function renderGallery() {
      gallery.textContent = "";
      gallery.appendChild(swatch(null, state.active === "system"));
      PRESETS.forEach(function (p) { gallery.appendChild(swatch(p, state.active === p.id)); });

      customList.textContent = "";
      var customs = state.custom.map(sanitize).filter(Boolean);
      customs.forEach(function (t) {
        var card = swatch(t, state.active === t.id);
        var actions = el("div", { class: "theme-custom-actions" }, [
          el("button", { type: "button", class: "small", "data-theme-edit": t.id, text: "Bearbeiten" }),
          el("button", { type: "button", class: "small danger", "data-theme-delete": t.id, text: "Löschen" })
        ]);
        customList.appendChild(el("div", { class: "theme-custom" }, [card, actions]));
      });
      if (!customs.length) {
        customList.appendChild(el("p", { class: "help", text: "Noch keine eigenen Themes — leg unten eins an." }));
      }

      baseSelect.textContent = "";
      PRESETS.concat(customs).forEach(function (t) {
        baseSelect.appendChild(el("option", { value: t.id, text: t.name }));
      });
    }

    function activate(id) {
      state.active = id;
      save(state);
      apply(id === "system" ? null : find(state, id));
      renderGallery();
    }

    // ---- editor form -----------------------------------------------------
    fields.textContent = "";
    var inputs = {};
    TOKENS.forEach(function (t) {
      var color = el("input", { type: "color", id: "tc-" + t[0], "data-token": t[0] });
      var hex = el("input", { type: "text", class: "mono", maxlength: "7", spellcheck: "false",
        "aria-label": t[1] + " (Hex)", "data-token-hex": t[0] });
      inputs[t[0]] = { color: color, hex: hex };
      fields.appendChild(el("div", { class: "theme-field" }, [
        el("label", { for: "tc-" + t[0], text: t[1] }),
        el("div", { class: "theme-field-inputs" }, [color, hex])
      ]));
    });
    Object.keys(FONTS).forEach(function (k) {
      fontSelect.appendChild(el("option", { value: k, text: FONT_LABELS[k] }));
    });

    function fill(theme) {
      draft = JSON.parse(JSON.stringify(theme));
      nameInput.value = draft.name;
      fontSelect.value = draft.font;
      radiusInput.value = draft.radius;
      radiusOut.textContent = draft.radius + " px";
      TOKENS.forEach(function (t) {
        inputs[t[0]].color.value = draft.colors[t[0]];
        inputs[t[0]].hex.value = draft.colors[t[0]];
      });
      runChecks();
    }

    function preview() {
      apply(draft);
      runChecks();
    }

    // WCAG AA: 4.5:1 for body text. The editor warns but never blocks — it is
    // your screen — yet it says plainly which pairs will be hard to read.
    function runChecks() {
      var pairs = [
        ["Text auf Hintergrund", "ink", "bg", 4.5],
        ["Text auf Karten", "ink", "card", 4.5],
        ["Nebentext auf Karten", "muted", "card", 3],
        ["Text auf Akzent", "accent-ink", "accent", 4.5],
        ["Fehler auf Karten", "err", "card", 3]
      ];
      checks.textContent = "";
      pairs.forEach(function (p) {
        var ratio = contrast(draft.colors[p[1]], draft.colors[p[2]]);
        var good = ratio >= p[3];
        checks.appendChild(el("li", { class: good ? "" : "bad" }, [
          el("span", { class: "badge " + (good ? "ok" : "warn"), text: ratio.toFixed(1) + ":1" }),
          el("span", { text: " " + p[0] + (good ? "" : " — schwer lesbar") })
        ]));
      });
    }

    fields.addEventListener("input", function (evt) {
      var t = evt.target;
      var token = t.getAttribute("data-token") || t.getAttribute("data-token-hex");
      if (!token || !draft) return;
      var v = t.value.trim();
      if (t.hasAttribute("data-token-hex")) {
        if (v && v[0] !== "#") v = "#" + v;
        if (!HEX.test(v)) return; // wait until it is a whole colour
        inputs[token].color.value = v.toLowerCase();
      } else {
        inputs[token].hex.value = v;
      }
      draft.colors[token] = v.toLowerCase();
      preview();
    });
    fontSelect.addEventListener("change", function () { draft.font = fontSelect.value; preview(); });
    radiusInput.addEventListener("input", function () {
      draft.radius = parseInt(radiusInput.value, 10) || 0;
      radiusOut.textContent = draft.radius + " px";
      preview();
    });
    nameInput.addEventListener("input", function () { draft.name = nameInput.value; });

    function startFrom(id, keepId) {
      var base = find(state, id) || PRESETS[0];
      editingId = keepId ? base.id : null;
      var copy = { id: editingId || "", name: keepId ? base.name : base.name + " (eigen)",
        font: base.font, radius: base.radius, colors: base.colors };
      fill(copy);
      baseSelect.value = base.id;
      form.hidden = false;
      preview();
      say(keepId ? "Du bearbeitest „" + base.name + "“. Änderungen sind sofort sichtbar." : "Vorschau aktiv — speichern, um es zu behalten.");
    }

    root.querySelector("[data-theme-new]").addEventListener("click", function () {
      startFrom(baseSelect.value || PRESETS[0].id, false);
      form.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    root.querySelector("[data-theme-save]").addEventListener("click", function () {
      if (editingId) draft.id = editingId;
      var clean = sanitize(draft);
      if (!clean) { say("Mindestens eine Farbe ist ungültig."); return; }
      var replaced = false;
      state.custom = state.custom.map(function (t) {
        if (t && t.id === clean.id) { replaced = true; return clean; }
        return t;
      });
      if (!replaced) state.custom.push(clean);
      editingId = clean.id;
      state.active = clean.id;
      if (!save(state)) { say("Speichern nicht möglich — der Browser blockiert lokalen Speicher."); return; }
      apply(clean);
      renderGallery();
      say("Gespeichert und aktiviert: „" + clean.name + "“.");
    });

    root.querySelector("[data-theme-cancel]").addEventListener("click", function () {
      form.hidden = true;
      editingId = null;
      draft = null;
      apply(state.active === "system" ? null : find(state, state.active));
      say("");
    });

    // ---- export / import ---------------------------------------------------
    root.querySelector("[data-theme-export]").addEventListener("click", function () {
      var clean = sanitize(draft);
      if (!clean) return;
      delete clean.id;
      io.value = JSON.stringify(clean, null, 2);
      io.select();
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(io.value).then(function () { say("In die Zwischenablage kopiert."); }, function () {});
      } else {
        say("Text unten markiert — kopieren und teilen.");
      }
    });

    root.querySelector("[data-theme-import]").addEventListener("click", function () {
      var parsed;
      try { parsed = JSON.parse(io.value); } catch (e) { say("Das ist kein gültiges Theme-JSON."); return; }
      if (parsed) parsed.id = "";
      var clean = sanitize(parsed);
      if (!clean) { say("Theme unvollständig: alle zehn Farben als #rrggbb nötig."); return; }
      editingId = null;
      fill(clean);
      form.hidden = false;
      preview();
      say("Importiert — Vorschau aktiv, zum Behalten speichern.");
    });

    // ---- gallery clicks ----------------------------------------------------
    root.addEventListener("click", function (evt) {
      var pick = evt.target.closest("[data-theme-pick]");
      var edit = evt.target.closest("[data-theme-edit]");
      var del = evt.target.closest("[data-theme-delete]");
      if (pick) {
        form.hidden = true; editingId = null; draft = null;
        activate(pick.getAttribute("data-theme-pick"));
        say("");
      } else if (edit) {
        startFrom(edit.getAttribute("data-theme-edit"), true);
        form.scrollIntoView({ behavior: "smooth", block: "start" });
      } else if (del) {
        var id = del.getAttribute("data-theme-delete");
        var t = find(state, id);
        if (!t || !window.confirm("Theme „" + t.name + "“ löschen?")) return;
        state.custom = state.custom.filter(function (c) { return !c || c.id !== id; });
        if (state.active === id) state.active = "system";
        if (editingId === id) { form.hidden = true; editingId = null; draft = null; }
        save(state);
        apply(state.active === "system" ? null : find(state, state.active));
        renderGallery();
      }
    });

    renderGallery();
    return { refresh: renderGallery };
  }

  document.addEventListener("DOMContentLoaded", function () {
    var root = document.querySelector("[data-theme-editor]");
    if (root) editor = initEditor(root);
  });

  // for tests and the console; not used by other scripts
  window.PerronThemes = { presets: PRESETS, tokens: TOKENS, sanitize: sanitize, contrast: contrast };
})();
