// Perron client glue. Five small jobs, kept in a file (not inline) so the
// Content-Security-Policy can stay `script-src 'self'` without 'unsafe-inline':
//
//   1. CSRF — every form carries the session token; HTMX sends it as a header.
//   2. PWA  — register the service worker so the installed shortcut opens offline.
//   3. Passkeys — WebAuthn needs base64url<->ArrayBuffer work that the browser
//      will not do for us, and secrets that must never touch the page.
//   4. Slot map — drag a widget from one cell of the layout map to another.
//   5. Board theme — live preview of an unsaved theme while the selects change.
(function () {
  "use strict";

  var meta = document.querySelector('meta[name="csrf-token"]');
  var csrf = meta ? meta.content : "";

  // A hidden token in every form that does not carry one. Server-rendered forms
  // get it at load; HTMX swaps (station search results, geo results) arrive
  // later, which is why the same job runs after every swap as well.
  function stampForms(root) {
    (root || document).querySelectorAll("form").forEach(function (form) {
      if (form.querySelector('input[name="csrf_token"]')) return;
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = "csrf_token";
      input.value = csrf;
      form.appendChild(input);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    stampForms(document);
  });

  // htmx:afterSettle fires once the swapped nodes are in the document; afterSwap
  // would be enough today but a nested swap can replace the node again.
  ["htmx:afterSwap", "htmx:afterSettle"].forEach(function (name) {
    document.body.addEventListener(name, function (evt) {
      stampForms(evt.detail && evt.detail.elt ? evt.detail.elt : document);
    });
  });

  document.body.addEventListener("htmx:configRequest", function (evt) {
    if (csrf) evt.detail.headers["X-CSRF-Token"] = csrf;
  });

  // The error page's "Zurück" link: CSP forbids javascript: URLs, so the actual
  // history.back() lives here and the link degrades to "/" without the script.
  document.addEventListener("click", function (evt) {
    var link = evt.target.closest ? evt.target.closest("[data-back]") : null;
    if (link && window.history.length > 1) {
      evt.preventDefault();
      window.history.back();
    }
  });

  // ------------------------------------------------------------------ service worker
  if ("serviceWorker" in navigator && window.isSecureContext) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function (err) {
        console.warn("service worker not registered:", err);
      });
    });
  }

  // ----------------------------------------------------------------------- passkeys
  function b64urlToBuf(value) {
    var padded = String(value).replace(/-/g, "+").replace(/_/g, "/");
    while (padded.length % 4) padded += "=";
    var raw = atob(padded);
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes.buffer;
  }

  function bufToB64url(buffer) {
    if (!buffer) return null;
    var bytes = new Uint8Array(buffer);
    var text = "";
    for (var i = 0; i < bytes.length; i++) text += String.fromCharCode(bytes[i]);
    return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function credentialToJSON(credential) {
    var response = credential.response || {};
    var out = {
      id: credential.id,
      rawId: bufToB64url(credential.rawId),
      type: credential.type,
      clientExtensionResults: credential.getClientExtensionResults
        ? credential.getClientExtensionResults()
        : {},
      authenticatorAttachment: credential.authenticatorAttachment || null,
      response: {
        clientDataJSON: bufToB64url(response.clientDataJSON),
      },
    };
    if (response.attestationObject) {
      out.response.attestationObject = bufToB64url(response.attestationObject);
      if (response.getTransports) out.response.transports = response.getTransports();
    } else {
      out.response.authenticatorData = bufToB64url(response.authenticatorData);
      out.response.signature = bufToB64url(response.signature);
      out.response.userHandle = bufToB64url(response.userHandle);
    }
    return out;
  }

  var ERRORS = {
    challenge_expired: "Die Anfrage ist abgelaufen — bitte noch einmal.",
    unknown_passkey: "Dieser Passkey gehört nicht zu Perron.",
    authentication_failed: "Der Passkey wurde nicht akzeptiert.",
    registration_failed: "Der Passkey konnte nicht gespeichert werden.",
    already_registered: "Dieses Gerät hat schon einen Passkey für Perron.",
    account_inactive: "Dieses Konto ist deaktiviert.",
    not_supported: "Dieser Browser kann keine Passkeys.",
  };

  function say(el, text, ok) {
    if (!el) return;
    el.textContent = text || "";
    el.style.color = ok ? "var(--ok)" : "var(--err)";
  }

  function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body || {}),
    }).then(function (res) {
      return res.json().then(function (data) {
        return { status: res.status, data: data };
      });
    });
  }

  async function loginWithPasskey() {
    var errEl = document.getElementById("passkey-login-err");
    say(errEl, "");
    if (!window.PublicKeyCredential) {
      say(errEl, ERRORS.not_supported);
      return;
    }
    try {
      var started = await postJSON("/login/passkey/options", {});
      var options = started.data.publicKey || started.data;
      options.challenge = b64urlToBuf(options.challenge);
      (options.allowCredentials || []).forEach(function (item) {
        item.id = b64urlToBuf(item.id);
      });
      var credential = await navigator.credentials.get({ publicKey: options });
      var finished = await postJSON("/login/passkey/verify", {
        credential: credentialToJSON(credential),
      });
      if (finished.data && finished.data.ok) {
        window.location.href = finished.data.next || "/";
        return;
      }
      say(errEl, ERRORS[(finished.data || {}).error] || "Anmeldung fehlgeschlagen.");
    } catch (err) {
      if (err && err.name === "NotAllowedError") {
        say(errEl, "Abgebrochen — oder kein Passkey für diese Seite auf dem Gerät.");
        return;
      }
      say(errEl, "Anmeldung fehlgeschlagen: " + (err && err.message ? err.message : err));
    }
  }

  async function addPasskey(button) {
    var msgEl = document.getElementById("passkey-add-msg");
    var nameInput = document.getElementById("passkey-name");
    say(msgEl, "");
    button.disabled = true;
    try {
      var started = await postJSON("/account/passkey/options", {});
      var options = started.data.publicKey || started.data;
      options.challenge = b64urlToBuf(options.challenge);
      options.user.id = b64urlToBuf(options.user.id);
      (options.excludeCredentials || []).forEach(function (item) {
        item.id = b64urlToBuf(item.id);
      });
      var credential = await navigator.credentials.create({ publicKey: options });
      var finished = await postJSON("/account/passkey/verify", {
        credential: credentialToJSON(credential),
        name: (nameInput && nameInput.value.trim()) || "Passkey",
      });
      if (finished.data && finished.data.ok) {
        say(msgEl, "Gespeichert. Beim nächsten Mal: „Mit Passkey anmelden“.", true);
        setTimeout(function () {
          window.location.reload();
        }, 900);
        return;
      }
      say(msgEl, ERRORS[(finished.data || {}).error] || "Konnte nicht gespeichert werden.");
    } catch (err) {
      if (err && err.name === "NotAllowedError") {
        say(msgEl, "Abgebrochen oder schon vorhanden.");
      } else if (err && err.name === "InvalidStateError") {
        say(msgEl, ERRORS.already_registered);
      } else {
        say(msgEl, "Fehler: " + (err && err.message ? err.message : err));
      }
    } finally {
      button.disabled = false;
    }
  }

  // ------------------------------------------------------- slot map (T5)
  // Drag a widget from one cell of the layout map onto another. Plain HTML5
  // drag & drop: dragstart marks the source, drop posts the target slot, and
  // the server redirects back with the moved (or swapped) config.
  document.addEventListener("DOMContentLoaded", function () {
    var map = document.querySelector(".slot-map[data-slot-url]");
    if (!map) return;
    var base = map.getAttribute("data-slot-url");
    var dragged = null;

    function move(index, slot) {
      var body = new URLSearchParams();
      body.set("slot", slot);
      body.set("csrf_token", csrf);
      fetch(base + "/" + encodeURIComponent(index) + "/slot", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      })
        .then(function (res) {
          // the 303 is followed, so res.url already carries the msg/err flash
          window.location.assign(res.url || window.location.href);
        })
        .catch(function () {
          window.location.reload();
        });
    }

    map.querySelectorAll(".slot").forEach(function (cell) {
      if (cell.getAttribute("draggable") === "true") {
        cell.addEventListener("dragstart", function (evt) {
          dragged = cell;
          cell.classList.add("dragging");
          evt.dataTransfer.effectAllowed = "move";
          evt.dataTransfer.setData("text/plain", cell.getAttribute("data-slot"));
        });
        cell.addEventListener("dragend", function () {
          cell.classList.remove("dragging");
          dragged = null;
        });
      }
      cell.addEventListener("dragover", function (evt) {
        if (!dragged || dragged === cell) return;
        evt.preventDefault(); // without this the browser refuses the drop
        evt.dataTransfer.dropEffect = "move";
        cell.classList.add("drop-target");
      });
      cell.addEventListener("dragleave", function () {
        cell.classList.remove("drop-target");
      });
      cell.addEventListener("drop", function (evt) {
        evt.preventDefault();
        cell.classList.remove("drop-target");
        if (!dragged || dragged === cell) return;
        move(dragged.getAttribute("data-widget"), cell.getAttribute("data-slot"));
      });
    });
  });

  document.addEventListener("DOMContentLoaded", function () {
    var loginButton = document.querySelector("[data-passkey-login]");
    if (loginButton) {
      loginButton.addEventListener("click", function (evt) {
        evt.preventDefault();
        loginWithPasskey();
      });
    }
    var addButton = document.querySelector("[data-passkey-add]");
    if (addButton) {
      addButton.addEventListener("click", function (evt) {
        evt.preventDefault();
        addPasskey(evt.currentTarget);
      });
    }
  });
  // -------------------------------------------------------------- board theme
  // The preview endpoint takes the theme fields as query parameters and renders
  // that one image with them, so the editor can show an unsaved combination.
  // Requests are debounced: every frame is a real render on the server.
  document.addEventListener("DOMContentLoaded", function () {
    var form = document.querySelector("[data-bt-form]");
    if (!form) return;
    var img = form.querySelector("[data-bt-preview]");
    var fields = form.querySelectorAll("[data-bt-field]");
    var timer = null;

    function refresh() {
      if (!img) return;
      clearTimeout(timer);
      timer = setTimeout(function () {
        var params = [];
        fields.forEach(function (field) {
          params.push(encodeURIComponent(field.name) + "=" + encodeURIComponent(field.value));
        });
        params.push("t=" + Date.now());
        img.src = img.getAttribute("data-base") + "&" + params.join("&");
      }, 250);
    }

    fields.forEach(function (field) { field.addEventListener("change", refresh); });

    form.querySelectorAll("[data-bt-seed]").forEach(function (button) {
      button.addEventListener("click", function () {
        var values;
        try { values = JSON.parse(button.getAttribute("data-bt-seed")); } catch (e) { return; }
        fields.forEach(function (field) {
          if (Object.prototype.hasOwnProperty.call(values, field.name)) field.value = values[field.name];
        });
        refresh();
      });
    });
  });
})();
