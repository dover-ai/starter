/*
 * Виджет обращения в поддержку (support-kit, ticket-schema 1.0).
 *
 * Подключение — в <head>, чтобы ловить ошибки страницы с самого начала:
 *   <script src="/support/widget.js" defer
 *           data-endpoint="/support/tickets"
 *           data-policy-url="/privacy"></script>
 *
 * Своя кнопка вместо встроенной: data-button="none" и вызов window.DoverSupport.open().
 *
 * Принципы:
 * - всё, что ввёл пользователь, выводится только через textContent — без innerHTML;
 * - от адреса страницы уходят только схема и хост, у файлов скриптов — ещё имя файла;
 * - стили изолированы в Shadow DOM и не влияют на страницу продукта.
 */
(function () {
  "use strict";
  if (window.DoverSupport) return;

  var script = document.currentScript;
  var cfg = {
    endpoint: (script && script.dataset.endpoint) || "/support/tickets",
    policyUrl: (script && script.dataset.policyUrl) || "",
    button: (script && script.dataset.button) || "auto",
  };

  var options = Object.assign({
    email: true, diagnostics: true, consent: "Согласен на обработку данных обращения",
    success: "Обращение принято. Сохраните номер {id}."
  }, /*options*/{});
  var MAX_ERRORS = 20;
  var errors = [];

  // Сервер сокращает адреса повторно: виджету он не доверяет.
  function stripUrl(value, keepScriptName) {
    try {
      var u = new URL(value, location.href);
      if (u.protocol !== "http:" && u.protocol !== "https:") return null;
      var name = u.pathname.split("/").pop();
      return keepScriptName && /\.m?js$/i.test(name) ? u.origin + "/" + name : u.origin;
    } catch (e) {
      return null;
    }
  }

  function remember(message, source, line) {
    if (!message) return;
    var item = { message: String(message).slice(0, 500), at: new Date().toISOString() };
    var src = source ? stripUrl(source, true) : null;
    if (src) item.source = src.slice(0, 300);
    if (typeof line === "number" && line >= 0) item.line = line;
    errors.push(item);
    if (errors.length > MAX_ERRORS) errors.shift();
  }

  if (options.diagnostics) window.addEventListener("error", function (ev) {
    remember(ev.message, ev.filename, ev.lineno);
  });
  if (options.diagnostics) window.addEventListener("unhandledrejection", function (ev) {
    var r = ev.reason;
    remember(r && r.message ? r.message : String(r), null, null);
  });

  var CSS = [
    ":host{all:initial}",
    "*{box-sizing:border-box;font-family:system-ui,-apple-system,'Segoe UI',sans-serif}",
    ".fab{position:fixed;right:20px;bottom:20px;z-index:2147483000;border:0;border-radius:24px;",
    "padding:12px 18px;background:#1F3F66;color:#fff;font-size:14px;cursor:pointer;",
    "box-shadow:0 4px 14px rgba(0,0,0,.2)}",
    ".fab:focus-visible,button:focus-visible,select:focus-visible,textarea:focus-visible,",
    "input:focus-visible{outline:2px solid #F2A93B;outline-offset:2px}",
    ".panel{position:fixed;right:20px;bottom:76px;z-index:2147483001;width:360px;",
    "max-width:calc(100vw - 40px);background:#fff;color:#1a1a1a;border-radius:12px;",
    "padding:18px;box-shadow:0 10px 30px rgba(0,0,0,.25);font-size:14px}",
    ".panel[hidden]{display:none}",
    "h2{margin:0 0 12px;font-size:16px}",
    "label{display:block;margin:10px 0 4px;font-weight:600}",
    "select,textarea,input[type=email]{width:100%;padding:8px;border:1px solid #c7ccd4;",
    "border-radius:6px;font-size:14px;color:inherit;background:#fff}",
    "textarea{min-height:110px;resize:vertical}",
    ".consent{display:flex;gap:8px;align-items:flex-start;margin-top:12px;font-weight:400}",
    ".consent input{margin-top:3px}",
    ".trap{position:absolute;left:-10000px;width:1px;height:1px;overflow:hidden}",
    ".row{display:flex;gap:8px;justify-content:flex-end;margin-top:14px}",
    ".primary{background:#1F3F66;color:#fff;border:0;border-radius:6px;padding:9px 14px;",
    "cursor:pointer}",
    ".secondary{background:transparent;color:#1F3F66;border:1px solid #1F3F66;",
    "border-radius:6px;padding:9px 14px;cursor:pointer}",
    ".primary[disabled]{opacity:.6;cursor:default}",
    ".msg{margin-top:12px;min-height:1em}",
    ".msg.err{color:#b00020}",
    "a{color:#1F3F66}",
  ].join("");

  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        node.setAttribute(k, attrs[k]);
      });
    }
    if (text) node.textContent = text;
    return node;
  }

  var host, panel, form, msg, submitBtn, fab;

  function build() {
    host = el("div", { "data-dover-support": "" });
    var root = host.attachShadow({ mode: "open" });
    if (script && script.dataset.styles) {
      root.appendChild(el("link", { rel: "stylesheet", href: script.dataset.styles }));
    } else if ("adoptedStyleSheets" in root && typeof CSSStyleSheet === "function") {
      var sheet = new CSSStyleSheet();
      sheet.replaceSync(CSS);
      root.adoptedStyleSheets = [sheet];
    } else {
      root.appendChild(el("style", null, CSS));
    }

    if (cfg.button !== "none") {
      fab = el("button", { class: "fab", type: "button", "aria-haspopup": "dialog" },
        "Сообщить о проблеме");
      fab.addEventListener("click", toggle);
      root.appendChild(fab);
    }

    panel = el(script && script.dataset.modal ? "dialog" : "div", { class: "panel", role: "dialog", "aria-label": "Обращение в поддержку" });
    panel.hidden = true;
    form = el("form", { novalidate: "" });

    form.appendChild(el("h2", null, "Обращение в поддержку"));

    form.appendChild(el("label", { for: "ds-kind" }, "Что случилось"));
    var kind = el("select", { id: "ds-kind", name: "kind_by_user" });
    [["bug", "Ошибка"], ["question", "Вопрос"], ["idea", "Предложение"], ["other", "Другое"]]
      .forEach(function (o) { kind.appendChild(el("option", { value: o[0] }, o[1])); });
    form.appendChild(kind);

    if (options.warning) form.appendChild(el("p", { class: "warning" }, options.warning));
    form.appendChild(el("label", { for: "ds-text" }, "Опишите подробнее"));
    form.appendChild(el("textarea", {
      id: "ds-text", name: "text", maxlength: "5000", required: "",
      placeholder: "Что вы делали и что пошло не так",
    }));

    if (options.email) {
      form.appendChild(el("label", { for: "ds-email" }, "Почта для ответа (необязательно)"));
      form.appendChild(el("input", {
        id: "ds-email", name: "email", type: "email", maxlength: "254", autocomplete: "email",
      }));
    }
    var trap = el("div", { class: "trap", "aria-hidden": "true" });
    trap.appendChild(el("input", { name: "website", tabindex: "-1", autocomplete: "off" }));
    form.appendChild(trap);

    var consent = el("label", { class: "consent" });
    consent.appendChild(el("input", { type: "checkbox", name: "consent_pd", required: "" }));
    var consentText = el("span", null, options.consent);
    if (cfg.policyUrl) {
      consentText.appendChild(document.createTextNode(" по "));
      consentText.appendChild(el("a", {
        href: cfg.policyUrl, target: "_blank", rel: "noopener noreferrer",
      }, "политике"));
    }
    consent.appendChild(consentText);
    form.appendChild(consent);

    msg = el("div", { class: "msg", role: "status", "aria-live": "polite" });
    form.appendChild(msg);

    var row = el("div", { class: "row" });
    var cancel = el("button", { type: "button", class: "secondary" }, "Закрыть");
    cancel.addEventListener("click", close);
    submitBtn = el("button", { type: "submit", class: "primary" }, "Отправить");
    row.appendChild(cancel);
    row.appendChild(submitBtn);
    form.appendChild(row);

    form.addEventListener("submit", onSubmit);
    panel.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") close();
    });
    panel.addEventListener("cancel", function (ev) { ev.preventDefault(); close(); });
    panel.appendChild(form);
    root.appendChild(panel);
    document.body.appendChild(host);
  }

  function say(text, isError) {
    msg.textContent = text;
    msg.className = isError ? "msg err" : "msg";
  }

  function open() {
    if (!host) build();
    panel.hidden = false;
    if (panel.showModal && !panel.open) panel.showModal();
    form.elements.text.focus();
  }

  function close() {
    if (!panel) return;
    if (panel.close) panel.close();
    panel.hidden = true;
    if (fab) fab.focus();
  }

  function toggle() {
    if (panel && !panel.hidden) close(); else open();
  }

  function onSubmit(ev) {
    ev.preventDefault();
    if (submitBtn.disabled) return;
    var f = form.elements;
    var text = f.text.value.trim();
    if (!text) { say("Опишите, что случилось.", true); return; }
    if (!f.consent_pd.checked) { say("Нужно согласие на обработку данных.", true); return; }

    var body = {
      kind_by_user: f.kind_by_user.value,
      text: text,
      consent_pd: true,
    };
    if (options.diagnostics) {
      body.page_url = stripUrl(location.href);
      body.locale = (navigator.language || "").slice(0, 16) || null;
      body.errors = errors.slice();
    }
    var email = options.email && f.email.value.trim();
    if (email) body.email = email;
    if (f.website.value) body.website = f.website.value;

    submitBtn.disabled = true;
    say("Отправляем…", false);

    var uncertain = "Не удалось подтвердить приём. При повторной отправке может появиться второе обращение.";
    fetch(cfg.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (res.status === 202 && (!options.requireId || data.ticket_id)) {
          form.reset();
          say(data.ticket_id
            ? options.success.replace("{id}", data.ticket_id) + (email ? " Ответим на почту." : "")
            : "Обращение принято. Спасибо!", false);
        } else if (res.status === 422) {
          say(!options.email ? "Проверьте поля формы." : "Проверьте поля: возможно, почта указана с ошибкой.", true);
        } else if (res.status === 429) {
          say("Слишком много обращений подряд. Попробуйте позже.", true);
        } else {
          if (res.status === 401 || res.status === 403) {
            say("Отправка недоступна. Проверьте вход в портал.", true);
          } else if (data.code === "unavailable") {
            say("Поддержка временно недоступна. Попробуйте позже.", true);
          } else {
            say(uncertain, true);
          }
        }
      });
    }).catch(function () {
      say(uncertain, true);
    }).then(function () {
      submitBtn.disabled = false;
    });
  }

  window.DoverSupport = { open: open, close: close };

  function init() {
    if (cfg.button !== "none") build();
    document.querySelectorAll("[data-support-open]").forEach(function (button) {
      button.addEventListener("click", open);
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
