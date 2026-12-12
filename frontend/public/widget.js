/*!
 * ResolveAI website chat widget.
 * Install: <script src="https://YOUR-DOMAIN/widget.js" data-workspace="PUBLIC_WORKSPACE_KEY" async></script>
 *
 * The public key only identifies the workspace. The server checks this page's origin against the
 * workspace's allowed websites, so a copied key does not work elsewhere. All text is rendered with
 * textContent: messages can never inject HTML into the host page.
 */
(function () {
  "use strict";
  if (window.__resolveaiWidget) return;
  window.__resolveaiWidget = true;

  var script =
    document.currentScript ||
    Array.prototype.slice.call(document.querySelectorAll("script[data-workspace]")).pop();
  if (!script) return;
  var KEY = script.getAttribute("data-workspace");
  if (!KEY) return console.warn("[ResolveAI] Missing data-workspace on the widget script tag.");
  var API = new URL(script.src, location.href).origin + "/api/widget";
  // data-mode="page": the full-screen public support page (/support/<key>), always open, no launcher.
  var PAGE = script.getAttribute("data-mode") === "page";
  var START_OPEN = PAGE || script.getAttribute("data-open") === "true";
  var STORE = "resolveai:" + (PAGE ? "page:" : "") + KEY;

  // ---------------------------------------------------------------- strings
  var I18N = {
    en: { open: "Open chat", close: "Close chat", placeholder: "Type your message…", send: "Send", attach: "Attach a file",
      human: "Talk to a person", humanDone: "A person from our team will reply here.", humanClosed: "We're offline right now — a person will reply here when we're back.",
      typing: "typing", ai: "AI assistant", agent: "Support team", you: "You", failed: "Not sent — tap to retry",
      offline: "Connection lost. Reconnecting…", error: "Chat is unavailable right now.", test: "Test mode",
      tooBig: "That file is too large (max 5 MB).", badType: "Only images, PDFs and text files can be attached.", language: "Language",
      slow: "You're sending messages too fast. Please wait a moment.", remove: "Remove", poweredBy: "Powered by ResolveAI",
      rate: "How did we do?", rateThanks: "Thanks for your feedback!", rateComment: "Anything to add? (optional)", rateSend: "Send rating", stars: "out of 5" },
    es: { open: "Abrir chat", close: "Cerrar chat", placeholder: "Escribe tu mensaje…", send: "Enviar", attach: "Adjuntar archivo",
      human: "Hablar con una persona", humanDone: "Una persona de nuestro equipo responderá aquí.", humanClosed: "Ahora estamos fuera de línea; una persona responderá aquí cuando volvamos.",
      typing: "escribiendo", ai: "Asistente de IA", agent: "Equipo de soporte", you: "Tú", failed: "No enviado: toca para reintentar",
      offline: "Conexión perdida. Reconectando…", error: "El chat no está disponible ahora.", test: "Modo de prueba",
      tooBig: "El archivo es demasiado grande (máx. 5 MB).", badType: "Solo se pueden adjuntar imágenes, PDF y archivos de texto.", language: "Idioma",
      slow: "Estás enviando mensajes muy rápido. Espera un momento.", remove: "Quitar", poweredBy: "Con tecnología de ResolveAI",
      rate: "¿Qué tal te atendimos?", rateThanks: "¡Gracias por tu opinión!", rateComment: "¿Algo que añadir? (opcional)", rateSend: "Enviar valoración", stars: "de 5" },
    fr: { open: "Ouvrir le chat", close: "Fermer le chat", placeholder: "Écrivez votre message…", send: "Envoyer", attach: "Joindre un fichier",
      human: "Parler à une personne", humanDone: "Une personne de notre équipe vous répondra ici.", humanClosed: "Nous sommes hors ligne ; une personne vous répondra ici à notre retour.",
      typing: "écrit", ai: "Assistant IA", agent: "Équipe support", you: "Vous", failed: "Non envoyé — touchez pour réessayer",
      offline: "Connexion perdue. Reconnexion…", error: "Le chat est indisponible pour le moment.", test: "Mode test",
      tooBig: "Fichier trop volumineux (5 Mo max).", badType: "Seuls les images, PDF et fichiers texte sont acceptés.", language: "Langue",
      slow: "Vous envoyez des messages trop vite. Patientez un instant.", remove: "Retirer", poweredBy: "Propulsé par ResolveAI",
      rate: "Comment était notre aide ?", rateThanks: "Merci pour votre avis !", rateComment: "Un commentaire ? (facultatif)", rateSend: "Envoyer la note", stars: "sur 5" },
    de: { open: "Chat öffnen", close: "Chat schließen", placeholder: "Nachricht eingeben…", send: "Senden", attach: "Datei anhängen",
      human: "Mit einer Person sprechen", humanDone: "Eine Person aus unserem Team antwortet hier.", humanClosed: "Wir sind gerade offline – eine Person antwortet hier, sobald wir zurück sind.",
      typing: "schreibt", ai: "KI-Assistent", agent: "Support-Team", you: "Sie", failed: "Nicht gesendet – tippen zum Wiederholen",
      offline: "Verbindung verloren. Verbinde neu…", error: "Der Chat ist gerade nicht verfügbar.", test: "Testmodus",
      tooBig: "Die Datei ist zu groß (max. 5 MB).", badType: "Nur Bilder, PDFs und Textdateien sind erlaubt.", language: "Sprache",
      slow: "Sie senden zu schnell. Bitte kurz warten.", remove: "Entfernen", poweredBy: "Bereitgestellt von ResolveAI",
      rate: "Wie war unser Support?", rateThanks: "Danke für Ihr Feedback!", rateComment: "Noch etwas? (optional)", rateSend: "Bewertung senden", stars: "von 5" },
    hi: { open: "चैट खोलें", close: "चैट बंद करें", placeholder: "अपना संदेश लिखें…", send: "भेजें", attach: "फ़ाइल जोड़ें",
      human: "किसी व्यक्ति से बात करें", humanDone: "हमारी टीम का कोई व्यक्ति यहीं जवाब देगा।", humanClosed: "हम अभी ऑफ़लाइन हैं — लौटने पर कोई व्यक्ति यहीं जवाब देगा।",
      typing: "लिख रहे हैं", ai: "AI सहायक", agent: "सहायता टीम", you: "आप", failed: "नहीं भेजा गया — फिर से कोशिश करें",
      offline: "कनेक्शन टूट गया। फिर से जोड़ रहे हैं…", error: "चैट अभी उपलब्ध नहीं है।", test: "टेस्ट मोड",
      tooBig: "फ़ाइल बहुत बड़ी है (अधिकतम 5 MB)।", badType: "केवल इमेज, PDF और टेक्स्ट फ़ाइलें जोड़ी जा सकती हैं।", language: "भाषा",
      slow: "आप बहुत तेज़ी से संदेश भेज रहे हैं। थोड़ा रुकें।", remove: "हटाएँ", poweredBy: "ResolveAI द्वारा संचालित",
      rate: "हमारी सहायता कैसी रही?", rateThanks: "आपकी प्रतिक्रिया के लिए धन्यवाद!", rateComment: "कुछ और कहना है? (वैकल्पिक)", rateSend: "रेटिंग भेजें", stars: "में से 5" },
  };

  // ---------------------------------------------------------------- state
  var saved = load();
  var state = {
    token: saved.token || null,
    lang: saved.lang || (navigator.language || "en").split("-")[0],
    open: START_OPEN || !!saved.open,
    config: null,
    messages: [],
    pending: [],
    attachments: [],
    unread: 0,
    test: false,
    conversation: null,
    typing: null,
    stream: null,
    error: null,
    offline: false,
    rating: 0,
    rated: false,
  };

  function load() {
    try { return JSON.parse(localStorage.getItem(STORE) || "{}") || {}; } catch { return {}; }
  }
  function persist() {
    try { localStorage.setItem(STORE, JSON.stringify({ token: state.token, lang: state.lang, open: state.open })); } catch { /* private mode */ }
  }
  function t(k) {
    var pack = I18N[state.lang] || I18N.en;
    return pack[k] || I18N.en[k];
  }

  // ---------------------------------------------------------------- network
  function request(method, path, body, isForm) {
    var headers = {};
    if (state.token) headers["X-Widget-Session"] = state.token;
    if (body && !isForm) headers["Content-Type"] = "application/json";
    return fetch(API + path, {
      method: method,
      headers: headers,
      body: body ? (isForm ? body : JSON.stringify(body)) : undefined,
      credentials: "omit",
      mode: "cors",
    }).then(function (res) {
      if (res.status === 204) return null;
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var err = new Error((data && data.error && data.error.message) || "Request failed");
          err.status = res.status;
          err.code = data && data.error && data.error.code;
          throw err;
        }
        return data;
      });
    });
  }

  function init() {
    return request("POST", "/init", { key: KEY, session_token: state.token, language: state.lang, surface: PAGE ? "hosted" : "widget" })
      .then(function (data) {
        if (data.session_token) state.token = data.session_token;
        state.config = data.config;
        state.lang = data.language || state.lang;
        state.test = !!data.test;
        state.conversation = data.conversation;
        state.messages = data.messages || [];
        state.error = null;
        persist();
        mount();
        render();
        connect();
      })
      .catch(function (err) {
        if (err.status === 403 || err.status === 404) {
          console.warn("[ResolveAI] Widget not shown: " + err.message + (err.status === 403 ? " Add this website to the allowed websites in ResolveAI." : ""));
          return;
        }
        setTimeout(init, 15000); // server unreachable: try again quietly
      });
  }

  /** Server-sent events over fetch, so the session token travels in a header, never in a URL. */
  function connect() {
    if (state.stream) state.stream.abort();
    var ctrl = new AbortController();
    state.stream = ctrl;
    var backoff = connect.backoff || 1000;
    fetch(API + "/stream", { headers: { "X-Widget-Session": state.token }, signal: ctrl.signal, credentials: "omit", mode: "cors" })
      .then(function (res) {
        if (res.status === 401) { reset(); return; }
        if (res.status === 403) { state.offline = false; flashStay(t("error")); return; } // blocked or disallowed: stop, don't retry
        if (!res.ok || !res.body) throw new Error("stream " + res.status);
        if (state.offline) { state.offline = false; refresh(); }
        connect.backoff = 1000;
        render();
        var reader = res.body.getReader();
        var decoder = new TextDecoder();
        var buf = "";
        function pump() {
          return reader.read().then(function (r) {
            if (r.done) throw new Error("closed");
            buf += decoder.decode(r.value, { stream: true });
            var parts = buf.split("\n\n");
            buf = parts.pop();
            parts.forEach(handleFrame);
            return pump();
          });
        }
        return pump();
      })
      .catch(function () {
        if (ctrl.signal.aborted) return;
        state.offline = true;
        render();
        connect.backoff = Math.min(backoff * 2, 30000);
        setTimeout(connect, backoff);
      });
  }

  function handleFrame(frame) {
    var event = "message", data = "";
    frame.split("\n").forEach(function (line) {
      if (line.indexOf("event:") === 0) event = line.slice(6).trim();
      else if (line.indexOf("data:") === 0) data += line.slice(5).trim();
    });
    if (!data) return;
    var payload;
    try { payload = JSON.parse(data); } catch { return; }
    if (event === "message") {
      addMessage(payload);
      state.typing = null;
      if (!state.open) state.unread++;
    } else if (event === "typing") {
      state.typing = payload.is_typing ? payload.from : null;
      clearTimeout(handleFrame.typingTimer);
      if (payload.is_typing) handleFrame.typingTimer = setTimeout(function () { state.typing = null; render(); }, 30000);
    } else if (event === "status") {
      state.conversation = payload;
    }
    render();
  }

  function refresh() {
    return request("GET", "/messages").then(function (data) {
      (data.messages || []).forEach(addMessage);
      render();
    }).catch(function () {});
  }

  var resets = 0;
  function reset() {
    if (++resets > 1) { flashStay(t("error")); return; } // a fresh session failed too: stop instead of looping
    state.token = null;
    state.messages = [];
    state.conversation = null;
    persist();
    init();
  }

  function addMessage(m) {
    for (var i = 0; i < state.messages.length; i++) if (state.messages[i].id === m.id) { state.messages[i] = m; return; }
    state.messages.push(m);
  }

  function uid() {
    return "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  }

  function send(text, retry) {
    var item = retry || { cid: uid(), text: text, attachments: state.attachments.slice(), failed: false };
    item.failed = false;
    if (!retry) { state.pending.push(item); state.attachments = []; }
    render();
    request("POST", "/messages", { text: item.text, attachment_ids: item.attachments.map(function (a) { return a.id; }), client_message_id: item.cid })
      .then(function (data) {
        state.pending = state.pending.filter(function (p) { return p !== item; });
        addMessage(data.message);
        if (data.conversation) state.conversation = data.conversation;
        render();
      })
      .catch(function (err) {
        item.failed = true;
        item.reason = err.status === 429 ? t("slow") : null;
        if (err.status === 401) return reset();
        render();
      });
  }

  var typingSent = 0, typingTimer = null;
  function onInput() {
    var now = Date.now();
    if (now - typingSent > 3000 && state.messages.length) {
      typingSent = now;
      request("POST", "/typing", { is_typing: true }).catch(function () {});
    }
    clearTimeout(typingTimer);
    typingTimer = setTimeout(function () {
      if (typingSent) request("POST", "/typing", { is_typing: false }).catch(function () {});
      typingSent = 0;
    }, 4000);
  }

  function upload(file) {
    var ok = /^(image\/(png|jpeg|gif|webp)|application\/pdf|text\/plain)$/.test(file.type);
    if (!ok) return flash(t("badType"));
    if (file.size > 5 * 1024 * 1024) return flash(t("tooBig"));
    var chip = { id: null, name: file.name, uploading: true };
    state.attachments.push(chip);
    render();
    var form = new FormData();
    form.append("file", file);
    request("POST", "/attachments", form, true)
      .then(function (att) { chip.id = att.id; chip.uploading = false; render(); })
      .catch(function (err) {
        state.attachments = state.attachments.filter(function (a) { return a !== chip; });
        flash(err.message || t("badType"));
        render();
      });
  }

  function escalate() {
    var btn = els.human;
    btn.disabled = true;
    request("POST", "/escalate")
      .then(function (data) {
        state.conversation = { status: "escalated", with_human: true };
        state.notice = data.open_now ? t("humanDone") : t("humanClosed") + (data.escalation_contact ? " " + data.escalation_contact : "");
        render();
      })
      .catch(function (err) { flash(err.message); btn.disabled = false; });
  }

  function flashStay(text) { clearTimeout(flashTimer); state.error = text; render(); }

  function rate(score) {
    var comment = els.rateText ? els.rateText.value.trim() : "";
    request("POST", "/csat", { score: score, comment: comment || null })
      .then(function () { state.rated = true; if (state.conversation) state.conversation.rated = true; render(); })
      .catch(function (err) { if (err.status === 409) { state.rated = true; render(); } else flash(err.message); });
  }

  var flashTimer;
  function flash(text) {
    state.error = text;
    render();
    clearTimeout(flashTimer);
    flashTimer = setTimeout(function () { state.error = null; render(); }, 5000);
  }

  // ---------------------------------------------------------------- DOM
  var host, root, els = {};

  function h(tag, attrs, children) {
    var el = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "text") el.textContent = attrs[k];
      else if (k === "on") for (var ev in attrs.on) el.addEventListener(ev, attrs.on[ev]);
      else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) el.setAttribute(k, attrs[k]);
    }
    (children || []).forEach(function (c) { if (c) el.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return el;
  }

  function safeColor(c) { return /^#[0-9a-fA-F]{6}$/.test(c || "") ? c : "#4f46e5"; }
  function contrastText(hex) {
    var n = parseInt(hex.slice(1), 16), r = n >> 16, g = (n >> 8) & 255, b = n & 255;
    return (0.299 * r + 0.587 * g + 0.114 * b) > 165 ? "#111827" : "#ffffff";
  }

  var ICON = {
    chat: "M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.2 3.6c-.5.4-1.3.1-1.3-.6V16A2.5 2.5 0 0 1 4 13.5v-8Z",
    close: "M6 6l12 12M18 6 6 18",
    send: "M4 12 20 4l-6 16-3-7-7-1Z",
    clip: "M15.5 7.5 9 14a2 2 0 0 0 2.8 2.8l7-7a4 4 0 0 0-5.6-5.6l-7 7a6 6 0 0 0 8.5 8.5L20 14",
  };
  function icon(name, fill) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "22");
    svg.setAttribute("height", "22");
    svg.setAttribute("aria-hidden", "true");
    var p = document.createElementNS(ns, "path");
    p.setAttribute("d", ICON[name]);
    p.setAttribute("fill", fill ? "currentColor" : "none");
    p.setAttribute("stroke", "currentColor");
    p.setAttribute("stroke-width", "1.8");
    p.setAttribute("stroke-linecap", "round");
    p.setAttribute("stroke-linejoin", "round");
    svg.appendChild(p);
    return svg;
  }

  function css(color, fg, left) {
    var side = left ? "left" : "right";
    return [
      ":host{all:initial}",
      "*{box-sizing:border-box;font-family:ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}",
      ".launcher{position:fixed;bottom:20px;" + side + ":20px;width:56px;height:56px;border-radius:50%;border:0;cursor:pointer;background:" + color + ";color:" + fg + ";box-shadow:0 8px 24px rgba(0,0,0,.18);display:flex;align-items:center;justify-content:center;z-index:2147483646;transition:transform .15s}",
      ".launcher:hover{transform:scale(1.05)}.launcher:focus-visible{outline:3px solid " + color + "66;outline-offset:3px}",
      ".badge{position:absolute;top:-2px;right:-2px;min-width:20px;height:20px;border-radius:10px;background:#dc2626;color:#fff;font-size:11px;font-weight:600;display:flex;align-items:center;justify-content:center;padding:0 5px;border:2px solid #fff}",
      ".panel{position:fixed;bottom:88px;" + side + ":20px;width:380px;height:min(600px,calc(100vh - 110px));background:#fff;border-radius:16px;box-shadow:0 16px 48px rgba(0,0,0,.2);display:flex;flex-direction:column;overflow:hidden;z-index:2147483647;color:#111827;font-size:14px;line-height:1.45}",
      ".panel[hidden]{display:none}",
      "@media (max-width:480px){.panel{inset:0;width:100%;height:100%;border-radius:0;bottom:0}.panel:not([hidden])~.launcher{display:none}}",
      ".head{background:" + color + ";color:" + fg + ";padding:14px 16px;display:flex;align-items:center;gap:10px}",
      ".logo{width:32px;height:32px;border-radius:8px;object-fit:cover;background:rgba(255,255,255,.2)}",
      ".title{font-weight:600;font-size:15px;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
      ".sub{font-size:12px;opacity:.85;font-weight:400}",
      ".icon-btn{background:transparent;border:0;color:inherit;cursor:pointer;padding:6px;border-radius:8px;display:flex}",
      ".icon-btn:hover{background:rgba(255,255,255,.15)}",
      "select.lang{background:rgba(255,255,255,.15);color:inherit;border:0;border-radius:6px;padding:4px 6px;font-size:12px;max-width:110px}",
      "select.lang option{color:#111827}",
      ".test{background:#fef3c7;color:#92400e;font-size:12px;padding:6px 16px;text-align:center}",
      ".banner{background:#f3f4f6;color:#374151;font-size:12px;padding:6px 16px;text-align:center}",
      ".log{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:10px;background:#f9fafb}",
      ".row{display:flex;flex-direction:column;max-width:85%}",
      ".row.me{align-self:flex-end;align-items:flex-end}",
      ".who{font-size:11px;color:#6b7280;margin:0 4px 2px}",
      ".bubble{padding:9px 12px;border-radius:14px;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere;background:#fff;border:1px solid #e5e7eb}",
      ".me .bubble{background:" + color + ";color:" + fg + ";border-color:transparent}",
      ".failed .bubble{opacity:.6}.retry{font-size:11px;color:#dc2626;background:none;border:0;cursor:pointer;padding:2px 4px}",
      ".file{display:inline-block;margin-top:4px;font-size:12px;padding:4px 8px;border-radius:8px;background:rgba(0,0,0,.06)}",
      ".typing{display:flex;gap:4px;padding:10px 12px;background:#fff;border:1px solid #e5e7eb;border-radius:14px;width:max-content}",
      ".typing i{width:6px;height:6px;border-radius:50%;background:#9ca3af;animation:b 1.2s infinite}",
      ".typing i:nth-child(2){animation-delay:.15s}.typing i:nth-child(3){animation-delay:.3s}",
      "@keyframes b{0%,60%,100%{transform:translateY(0);opacity:.5}30%{transform:translateY(-4px);opacity:1}}",
      PAGE ? ".panel{top:0;bottom:0;left:0;right:0;margin:0 auto;width:min(760px,100%);height:100%;border-radius:0;box-shadow:0 0 0 1px rgba(0,0,0,.06),0 8px 40px rgba(0,0,0,.08)}.launcher,.close-btn{display:none!important}" : "",
      "@media (prefers-reduced-motion:reduce){.typing i{animation:none}.launcher{transition:none}}",
      ".notice{align-self:center;font-size:12px;color:#374151;background:#eef2ff;border-radius:10px;padding:6px 10px;text-align:center}",
      ".error{background:#fef2f2;color:#991b1b;font-size:12px;padding:6px 16px}",
      ".chips{display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px 0}",
      ".chip{font-size:12px;background:#f3f4f6;border-radius:8px;padding:3px 4px 3px 8px;display:flex;align-items:center;gap:4px}",
      ".chip button{border:0;background:none;cursor:pointer;color:#6b7280;font-size:14px;line-height:1}",
      ".foot{border-top:1px solid #e5e7eb;padding:10px 12px;display:flex;gap:6px;align-items:flex-end;background:#fff}",
      "textarea{flex:1;resize:none;border:1px solid #d1d5db;border-radius:10px;padding:9px 10px;font-size:14px;max-height:120px;min-height:40px;outline:none;color:#111827;background:#fff}",
      "textarea:focus{border-color:" + color + ";box-shadow:0 0 0 3px " + color + "33}",
      ".tool{border:0;background:transparent;color:#6b7280;cursor:pointer;padding:8px;border-radius:8px;display:flex}",
      ".tool:hover{background:#f3f4f6}",
      ".sendb{border:0;background:" + color + ";color:" + fg + ";cursor:pointer;padding:9px;border-radius:10px;display:flex}",
      ".sendb:disabled{opacity:.5;cursor:default}",
      ".extra{display:flex;justify-content:space-between;align-items:center;padding:0 12px 8px;background:#fff;font-size:11px;color:#9ca3af}",
      ".human{border:1px solid #d1d5db;background:#fff;color:#374151;border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer}",
      ".human:hover{background:#f9fafb}.human:disabled{opacity:.5;cursor:default}",
      ".rate{align-self:stretch;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:10px 12px;text-align:center}",
      ".rate p{margin:0 0 6px;font-weight:600;font-size:13px}",
      ".stars{display:flex;justify-content:center;gap:4px}",
      ".star{border:0;background:none;cursor:pointer;font-size:26px;line-height:1;color:#d1d5db;padding:2px}",
      ".star.on{color:" + color + "}.star:focus-visible{outline:2px solid " + color + ";border-radius:4px}",
      ".rate-text{width:100%;margin-top:8px;min-height:0}",
      ".rate-send{margin-top:6px;border:0;background:" + color + ";color:" + fg + ";border-radius:8px;padding:6px 12px;font-size:13px;cursor:pointer}",
      ".sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}",
    ].join("\n");
  }

  function mount() {
    if (host) return;
    var cfg = state.config;
    var color = safeColor(cfg.brand_color);
    var fg = contrastText(color);
    host = h("div", { id: "resolveai-widget" });
    root = host.attachShadow ? host.attachShadow({ mode: "closed" }) : host;
    root.appendChild(h("style", { text: css(color, fg, cfg.position === "bottom-left") }));

    els.title = h("div", { class: "title" });
    els.sub = h("div", { class: "sub" });
    els.lang = h("select", { class: "lang", "aria-label": "Language", on: { change: function () {
      state.lang = els.lang.value; persist(); render();
    } } });
    var headKids = [];
    if (cfg.logo_url && /^https:\/\//.test(cfg.logo_url)) headKids.push(h("img", { class: "logo", src: cfg.logo_url, alt: "" }));
    headKids.push(h("div", { style: "flex:1;min-width:0" }, [els.title, els.sub]));
    headKids.push(els.lang);
    els.closeBtn = h("button", { class: "icon-btn close-btn", type: "button", on: { click: function () { toggle(false); } } }, [icon("close")]);
    headKids.push(els.closeBtn);
    els.testBar = h("div", { class: "test" });
    els.offline = h("div", { class: "banner" });
    els.log = h("div", { class: "log", role: "log", "aria-live": "polite" });
    els.error = h("div", { class: "error", role: "alert" });
    els.chips = h("div", { class: "chips" });
    els.input = h("textarea", { rows: "1", maxlength: "2000", on: {
      input: function () { autosize(); onInput(); renderSend(); },
      keydown: function (e) { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } },
    } });
    els.file = h("input", { type: "file", accept: "image/png,image/jpeg,image/gif,image/webp,application/pdf,text/plain", style: "display:none", on: {
      change: function () { Array.prototype.forEach.call(els.file.files, upload); els.file.value = ""; },
    } });
    els.attach = h("button", { class: "tool", type: "button", on: { click: function () { els.file.click(); } } }, [icon("clip")]);
    els.send = h("button", { class: "sendb", type: "button", on: { click: submit } }, [icon("send", true)]);
    els.human = h("button", { class: "human", type: "button", on: { click: escalate } });
    els.powered = h("span");
    els.panel = h("div", { class: "panel", role: "dialog", "aria-modal": "false", hidden: true }, [
      h("div", { class: "head" }, headKids),
      els.testBar, els.offline,
      els.log, els.error, els.chips,
      h("div", { class: "foot" }, [els.file, els.attach, els.input, els.send]),
      h("div", { class: "extra" }, [els.powered, els.human]),
    ]);
    els.badge = h("span", { class: "badge" });
    els.launcher = h("button", { class: "launcher", type: "button", "aria-expanded": "false", on: { click: function () { toggle(); } } }, [icon("chat", true), els.badge]);
    root.appendChild(els.panel);
    root.appendChild(els.launcher);
    els.panel.addEventListener("keydown", function (e) { if (e.key === "Escape") toggle(false); });
    document.body.appendChild(host);
  }

  function autosize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 120) + "px";
  }

  function submit() {
    var text = els.input.value.trim();
    var ready = state.attachments.filter(function (a) { return a.id; });
    if (state.attachments.some(function (a) { return a.uploading; })) return;
    if (!text && !ready.length) return;
    els.input.value = "";
    autosize();
    state.attachments = ready;
    send(text);
    els.input.focus();
  }

  function toggle(force) {
    if (PAGE) force = true;
    state.open = typeof force === "boolean" ? force : !state.open;
    if (state.open) state.unread = 0;
    persist();
    render();
    if (state.open) setTimeout(function () { els.input.focus(); }, 30);
    else if (!PAGE) els.launcher.focus();
  }

  function who(m) {
    if (m.from === "visitor") return t("you");
    if (m.from === "ai") return t("ai");
    return m.sender_name || t("agent");
  }

  function bubble(m, opts) {
    opts = opts || {};
    var me = m.from === "visitor";
    var kids = [h("div", { class: "who", text: who(m) })];
    var b = h("div", { class: "bubble" });
    if (m.text) b.appendChild(document.createTextNode(m.text));
    (m.attachments || []).forEach(function (a) {
      if (m.text) b.appendChild(document.createElement("br"));
      b.appendChild(h("span", { class: "file", text: "📎 " + (a.name || "file") }));
    });
    kids.push(b);
    if (opts.failed) kids.push(h("button", { class: "retry", type: "button", on: { click: opts.retry } , text: opts.reason || t("failed") }));
    return h("div", { class: "row" + (me ? " me" : "") + (opts.failed ? " failed" : "") }, kids);
  }

  function renderSend() {
    var busy = state.attachments.some(function (a) { return a.uploading; });
    els.send.disabled = busy || (!els.input.value.trim() && !state.attachments.length);
  }

  function render() {
    if (!host) return;
    var cfg = state.config;
    els.panel.hidden = !state.open;
    els.panel.setAttribute("aria-label", cfg.title || "Chat");
    els.launcher.setAttribute("aria-expanded", String(state.open));
    els.launcher.setAttribute("aria-label", state.open ? t("close") : t("open"));
    els.closeBtn.setAttribute("aria-label", t("close"));
    els.badge.textContent = state.unread > 9 ? "9+" : String(state.unread);
    els.badge.style.display = state.unread && !state.open ? "flex" : "none";
    els.title.textContent = cfg.title || cfg.workspace_name || "Support";
    els.sub.textContent = state.conversation && state.conversation.with_human ? t("agent") : (cfg.workspace_name || "");

    // Language picker: only shown when the workspace supports more than one language.
    var langs = cfg.languages || [];
    els.lang.style.display = langs.length > 1 ? "" : "none";
    els.lang.setAttribute("aria-label", t("language"));
    if (els.lang.options.length !== langs.length) {
      els.lang.textContent = "";
      langs.forEach(function (l) { els.lang.appendChild(h("option", { value: l.code, text: l.native_name || l.name })); });
    }
    els.lang.value = state.lang;
    var rtl = langs.some(function (l) { return l.code === state.lang && l.rtl; });
    els.panel.setAttribute("dir", rtl ? "rtl" : "ltr");

    els.testBar.style.display = state.test ? "" : "none";
    els.testBar.textContent = t("test");
    els.offline.style.display = state.offline ? "" : "none";
    els.offline.textContent = t("offline");
    els.error.style.display = state.error ? "" : "none";
    els.error.textContent = state.error || "";

    // Messages
    var atBottom = els.log.scrollHeight - els.log.scrollTop - els.log.clientHeight < 60;
    els.log.textContent = "";
    if (cfg.welcome_message) els.log.appendChild(bubble({ from: "ai", text: cfg.welcome_message, sender_name: cfg.title }));
    state.messages.forEach(function (m) { els.log.appendChild(bubble(m)); });
    state.pending.forEach(function (p) {
      els.log.appendChild(bubble({ from: "visitor", text: p.text, attachments: p.attachments }, {
        failed: p.failed, reason: p.reason, retry: function () { send(null, p); },
      }));
    });
    if (state.notice) els.log.appendChild(h("div", { class: "notice", text: state.notice }));
    var conv = state.conversation;
    if (cfg.features && cfg.features.csat && conv && conv.status === "resolved") {
      if (conv.rated || state.rated) {
        els.log.appendChild(h("div", { class: "notice", text: t("rateThanks") }));
      } else {
        var stars = [1, 2, 3, 4, 5].map(function (n) {
          return h("button", { type: "button", class: "star" + (n <= state.rating ? " on" : ""), "aria-label": n + " " + t("stars"),
            "aria-pressed": String(n === state.rating), text: "★", on: { click: function () { state.rating = n; render(); } } });
        });
        var card = h("div", { class: "rate", role: "group", "aria-label": t("rate") }, [h("p", { text: t("rate") }), h("div", { class: "stars" }, stars)]);
        if (state.rating) {
          els.rateText = els.rateText || h("textarea", { class: "rate-text", rows: "2", maxlength: "1000" });
          els.rateText.setAttribute("placeholder", t("rateComment"));
          els.rateText.setAttribute("aria-label", t("rateComment"));
          card.appendChild(els.rateText);
          card.appendChild(h("button", { type: "button", class: "rate-send", text: t("rateSend"), on: { click: function () { rate(state.rating); } } }));
        }
        els.log.appendChild(card);
      }
    }
    if (state.typing) {
      els.log.appendChild(h("div", { class: "row" }, [
        h("div", { class: "who", text: (state.typing === "ai" ? t("ai") : t("agent")) + " · " + t("typing") }),
        h("div", { class: "typing", "aria-label": t("typing") }, [h("i"), h("i"), h("i")]),
      ]));
    }
    if (atBottom || state.pending.length) els.log.scrollTop = els.log.scrollHeight;

    // Composer
    els.input.setAttribute("placeholder", t("placeholder"));
    els.input.setAttribute("aria-label", t("placeholder"));
    els.send.setAttribute("aria-label", t("send"));
    els.attach.setAttribute("aria-label", t("attach"));
    els.attach.style.display = cfg.features && cfg.features.attachments ? "" : "none";
    els.chips.textContent = "";
    els.chips.style.display = state.attachments.length ? "" : "none";
    state.attachments.forEach(function (a) {
      els.chips.appendChild(h("span", { class: "chip" }, [
        (a.uploading ? "⏳ " : "📎 ") + a.name,
        h("button", { type: "button", "aria-label": t("remove"), text: "×", on: { click: function () {
          state.attachments = state.attachments.filter(function (x) { return x !== a; }); render();
        } } }),
      ]));
    });
    renderSend();

    var withHuman = state.conversation && state.conversation.with_human;
    var canEscalate = cfg.features && cfg.features.human_escalation && state.messages.length > 0;
    els.human.style.display = canEscalate && !withHuman ? "" : "none";
    els.human.textContent = t("human");
    els.powered.textContent = t("poweredBy");
  }

  // ---------------------------------------------------------------- public API
  var queue = window.ResolveAI && window.ResolveAI.q;
  window.ResolveAI = {
    open: function () { if (host) toggle(true); else state.open = true; },
    close: function () { if (host) toggle(false); },
    /** Logged-in users: pass user_id + signature (HMAC-SHA256 of user_id with your identity secret, computed on your server). */
    identify: function (who) {
      if (!state.token) return Promise.reject(new Error("Widget not ready"));
      return request("POST", "/identify", who || {});
    },
  };
  if (Array.isArray(queue)) queue.forEach(function (c) { try { window.ResolveAI[c[0]].apply(null, c.slice(1)); } catch { /* ignore */ } });

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
