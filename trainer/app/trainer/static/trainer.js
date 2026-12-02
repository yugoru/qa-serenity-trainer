"use strict";

const UI = {
  ru: {
    nav_tasks: "Задания", heading: "Задания тренажёра",
    lead: "Магазин Serenity работает на этом же адресе. Документация продукта - в каталоге product-docs, API - на странице API.",
    token_title: "Токен", token_hint: "Токен связывает отправки с вашим прогрессом. Почта не нужна.",
    nickname: "Ник", get_token: "Получить токен", or: "или", paste_token: "Вставьте токен",
    use_token: "Использовать", you_are: "Вы", your_token: "Токен:", change_token: "Сменить",
    token_usage: "Передавайте его в заголовке X-Trainer-Token при отправке через API или CLI.",
    loading: "Загрузка...", load_failed: "Не удалось загрузить задания: ", retry: "Повторить",
    status_not_started: "не начато", status_in_progress: "в работе", status_done: "выполнено",
    what: "Что сделать", format: "Формат сдачи", criterion: "Критерий",
    submit: "Отправить", submit_json: "JSON", load_file: "Загрузить файл", sending: "Проверка...",
    need_token: "Сначала получите токен.",
    found_cases: "Найдено", unfound: "Не найдено по классам", none_found: "Пока ничего не найдено.",
    allure_title: "Или архив allure-results", test_fullname: "fullName теста", archive: "Архив (zip)",
    download_run: "Скачать красный прогон (allure-results, zip)", questions_link: "Вопросы (JSON)",
    best: "Лучший результат", passed: "выполнено", not_passed: "не выполнено",
    new_cases: "Новые находки", no_new: "Новых находок нет", steps: "Шагов", statuses: "Статусы ответов",
    matched: "Совпало", new_items: "Новых", credited_total: "Всего засчитано", unmatched: "Пар без совпадения",
    stat_done: "заданий выполнено", stat_cases: "дефектов найдено",
    category_accuracy: "Точность категорий", grouping_f1: "Группировка (F1)", grouping_precision: "Точность пар",
    grouping_recall: "Полнота пар", accuracy: "Точность ответов", refusal_rate: "Доля отказов на ловушках",
    tests_matched: "Тестов сопоставлено", trace: "Трейс", docs_counted: "Засчитано документов",
    choose_file: "Выбрать файл", no_file: "файл не выбран", short_cat: "категории", short_acc: "ответы",
    short_ref: "отказы",
    contract_note: "Расхождения с контрактом API засчитываются в задании \"Контракт API\".",
    issues_title: "Черновики багов", issues_hint: "Трекер черновиков, не задание: POST /trainer/api/issues (например, triage --file-issues).",
    issues_empty: "Черновиков пока нет.", col_id: "Id", col_sev: "Серьёзность", col_title: "Заголовок",
    col_test: "Тест / инцидент", col_source: "Источник", col_created: "Создан",
  },
  en: {
    nav_tasks: "Tasks", heading: "Trainer tasks",
    lead: "The Serenity shop runs at this same address. Product documentation is in the product-docs folder, the API is on the API page.",
    token_title: "Token", token_hint: "The token links submissions to your progress. No e-mail needed.",
    nickname: "Nickname", get_token: "Get a token", or: "or", paste_token: "Paste a token",
    use_token: "Use", you_are: "You are", your_token: "Token:", change_token: "Change",
    token_usage: "Send it in the X-Trainer-Token header when submitting via the API or CLI.",
    loading: "Loading...", load_failed: "Could not load tasks: ", retry: "Retry",
    status_not_started: "not started", status_in_progress: "in progress", status_done: "done",
    what: "What to do", format: "Submission format", criterion: "Criterion",
    submit: "Submit", submit_json: "JSON", load_file: "Load a file", sending: "Checking...",
    need_token: "Get a token first.",
    found_cases: "Found", unfound: "Not found yet, by class", none_found: "Nothing found yet.",
    allure_title: "Or an allure-results archive", test_fullname: "Test fullName", archive: "Archive (zip)",
    download_run: "Download the red run (allure-results, zip)", questions_link: "Questions (JSON)",
    best: "Best result", passed: "done", not_passed: "not done",
    new_cases: "New findings", no_new: "No new findings", steps: "Steps", statuses: "Response statuses",
    matched: "Matched", new_items: "New", credited_total: "Credited in total", unmatched: "Pairs without a match",
    stat_done: "tasks done", stat_cases: "defects found",
    category_accuracy: "Category accuracy", grouping_f1: "Grouping (F1)", grouping_precision: "Pair precision",
    grouping_recall: "Pair recall", accuracy: "Answer accuracy", refusal_rate: "Refusal rate on traps",
    tests_matched: "Tests matched", trace: "Trace", docs_counted: "Documents credited",
    choose_file: "Choose a file", no_file: "no file chosen", short_cat: "categories", short_acc: "answers",
    short_ref: "refusals",
    contract_note: "API contract mismatches are counted in the \"API contract\" task.",
    issues_title: "Bug drafts", issues_hint: "A draft tracker, not a task: POST /trainer/api/issues (for example triage --file-issues).",
    issues_empty: "No drafts yet.", col_id: "Id", col_sev: "Severity", col_title: "Title",
    col_test: "Test / incident", col_source: "Source", col_created: "Created",
  },
};

const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} },
};

let lang = store.get("serenity.lang") === "en" ? "en" : "ru";
let token = store.get("serenity.token");
let nickname = store.get("serenity.nickname");
const t = (k) => (UI[lang][k] !== undefined ? UI[lang][k] : k);

function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children) if (c !== null && c !== undefined) n.append(c);
  return n;
}

async function api(path, opts = {}) {
  const headers = Object.assign({ "Accept-Language": lang }, opts.headers || {});
  if (token) headers["X-Trainer-Token"] = token;
  const resp = await fetch(path, Object.assign({}, opts, { headers }));
  let data = null;
  try { data = await resp.json(); } catch (e) { data = null; }
  if (!resp.ok) {
    const message = data && data.error ? data.error.message : resp.status + " " + resp.statusText;
    const err = new Error(message);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function applyStatic() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((n) => { n.placeholder = t(n.dataset.i18nPlaceholder); });
  document.querySelectorAll(".lang-btn").forEach((b) => b.classList.toggle("active", b.dataset.lang === lang));
  document.getElementById("nav-docs").href = lang === "en" ? "/docs/en" : "/docs";
}

function renderToken() {
  document.getElementById("token-none").hidden = !!token;
  document.getElementById("token-set").hidden = !token;
  if (token) {
    document.getElementById("me-nick").textContent = nickname || "";
    document.getElementById("me-token").textContent = token;
  }
}

function showTokenError(message) {
  const box = document.getElementById("token-error");
  box.hidden = !message;
  box.textContent = message || "";
}

async function useToken(value) {
  token = value;
  try {
    const me = await api("/trainer/api/me");
    nickname = me.nickname;
    store.set("serenity.token", token);
    store.set("serenity.nickname", nickname);
    showTokenError("");
  } catch (e) {
    token = null;
    showTokenError(e.message);
  }
  renderToken();
  loadTasks();
}

function statusBadge(status) {
  return el("span", { class: "badge " + status, text: t("status_" + status) });
}

function progressText(task) {
  const p = task.progress;
  if (p.total !== undefined) return p.done + " / " + p.total;
  if (p.best) {
    if (task.id === "triage") return t("short_cat") + " " + p.best.category_accuracy + ", F1 " + p.best.grouping_f1;
    return t("short_acc") + " " + p.best.accuracy + ", " + t("short_ref") + " " + p.best.refusal_rate;
  }
  return "";
}

function filePicker(accept, onPick) {
  const input = el("input", { type: "file", accept: accept, hidden: "" });
  const name = el("span", { class: "muted", text: t("no_file") });
  const btn = el("button", { class: "secondary", type: "button", text: t("choose_file") });
  btn.addEventListener("click", () => input.click());
  input.addEventListener("change", () => {
    name.textContent = input.files[0] ? input.files[0].name : t("no_file");
    if (onPick && input.files[0]) onPick(input.files[0]);
  });
  return { input, node: el("span", { class: "row" }, input, btn, name) };
}

function resultBox() { return el("div", { class: "result", hidden: "" }); }

function showResult(box, ok, lines) {
  box.hidden = false;
  box.className = "result " + (ok ? "ok" : "err");
  box.textContent = Array.isArray(lines) ? lines.join("\n") : lines;
}

function describeResult(taskId, r) {
  if (taskId === "bughunt") {
    const lines = [t("steps") + ": " + r.steps, t("statuses") + ": " + r.statuses.join(", ")];
    if (r.new_cases.length) lines.push(t("new_cases") + ": " + r.new_cases.map((c) => c.title).join("; "));
    else lines.push(t("no_new"));
    return lines;
  }
  if (taskId === "triage" || taskId === "knowledge") {
    const res = r.result;
    const keys = taskId === "triage"
      ? ["tests_matched", "category_accuracy", "grouping_precision", "grouping_recall", "grouping_f1"]
      : ["accuracy", "refusal_rate"];
    const lines = keys.map((k) => t(k) + ": " + res[k]);
    lines.push((res.passed ? t("passed") : t("not_passed")));
    return lines;
  }
  const lines = [t("matched") + ": " + r.matched, t("new_items") + ": " + r.new, t("credited_total") + ": " + r.credited_total];
  if (r.unmatched_pairs !== undefined) lines.push(t("unmatched") + ": " + r.unmatched_pairs);
  if (r.trace_id) lines.push(t("trace") + ": " + r.trace_id);
  return lines;
}

function jsonForm(task) {
  const area = el("textarea", { spellcheck: "false", "aria-label": t("submit_json") });
  const picker = filePicker(".json,application/json", async (f) => { area.value = await f.text(); });
  const box = resultBox();
  const btn = el("button", { class: "primary", text: t("submit") });
  btn.addEventListener("click", async () => {
    if (!token) return showResult(box, false, t("need_token"));
    let body;
    try { body = JSON.parse(area.value); } catch (e) { return showResult(box, false, e.message); }
    btn.disabled = true; btn.textContent = t("sending");
    try {
      const r = await api("/trainer/api/tasks/" + task.id + "/submit", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      showResult(box, true, describeResult(task.id, r));
      refreshProgress();
    } catch (e) { showResult(box, false, e.message); }
    btn.disabled = false; btn.textContent = t("submit");
  });
  return el("div", {}, area, el("div", { class: "row" }, el("label", { class: "muted", text: t("load_file") + ": " }), picker.node, btn), box);
}

function allureForm() {
  const name = el("input", { type: "text", placeholder: t("test_fullname") });
  const picker = filePicker(".zip,application/zip");
  const file = picker.input;
  const box = resultBox();
  const btn = el("button", { class: "primary", text: t("submit") });
  btn.addEventListener("click", async () => {
    if (!token) return showResult(box, false, t("need_token"));
    if (!file.files[0]) return showResult(box, false, t("archive"));
    const fd = new FormData();
    fd.append("archive", file.files[0]);
    fd.append("test", name.value);
    btn.disabled = true; btn.textContent = t("sending");
    try {
      const r = await api("/trainer/api/tasks/bughunt/submit-allure", { method: "POST", body: fd });
      showResult(box, true, describeResult("bughunt", r));
      refreshProgress();
    } catch (e) { showResult(box, false, e.message); }
    btn.disabled = false; btn.textContent = t("submit");
  });
  return el("div", {}, el("h3", { text: t("allure_title") }),
    el("div", { class: "row" }, name, el("label", { class: "muted", text: t("archive") + ": " }), picker.node, btn), box);
}

function bughuntProgress(task) {
  const f = task.progress.found;
  const wrap = el("div", { class: "found", id: "bughunt-found" });
  wrap.append(el("h3", { text: t("found_cases") + " (" + task.progress.done + " / " + task.progress.total + ")" }));
  if (f.cases.length) {
    const ul = el("ul");
    f.cases.forEach((c) => ul.append(el("li", {}, c.title + " ", el("span", { class: "cls", text: "- " + c["class"] }))));
    wrap.append(ul);
  } else wrap.append(el("p", { class: "muted", text: t("none_found") }));
  wrap.append(el("h3", { text: t("unfound") }));
  const ul2 = el("ul");
  f.unfound_by_class.forEach((c) => ul2.append(el("li", { text: c["class"] + ": " + c.count })));
  wrap.append(ul2);
  wrap.append(el("p", { class: "muted", text: t("contract_note") }));
  return wrap;
}

function bestBlock(task) {
  const b = task.progress.best;
  if (!b) return null;
  const keys = task.id === "triage"
    ? ["category_accuracy", "grouping_f1"] : ["accuracy", "refusal_rate"];
  return el("p", { class: "muted", text: t("best") + ": " + keys.map((k) => t(k) + " " + b[k]).join(", ") });
}

function taskCard(task, i) {
  const open = store.get("serenity.open." + task.id) === "1";
  const card = el("details", { class: "task", id: "task-" + task.id });
  if (open) card.open = true;
  card.addEventListener("toggle", () => store.set("serenity.open." + task.id, card.open ? "1" : null));
  card.append(el("summary", {},
    el("span", { class: "idx", text: String(i + 1) }),
    el("span", { class: "title", text: task.title }),
    el("span", { class: "prog", text: progressText(task) }),
    statusBadge(task.progress.status)));
  const body = el("div", { class: "body" });
  body.append(el("h3", { text: t("what") }), el("p", { text: task.what }));
  body.append(el("h3", { text: t("format") }), el("p", { class: "mono", text: task.format }));
  body.append(el("h3", { text: t("criterion") }), el("p", { text: task.criterion }));
  if (task.id === "bughunt") body.append(bughuntProgress(task));
  if (task.id === "triage") body.append(el("p", {}, el("a", { href: "/trainer/api/tasks/triage/run.zip", text: t("download_run") })));
  if (task.id === "knowledge") body.append(el("p", {}, el("a", { href: "/trainer/api/tasks/knowledge/questions?lang=" + lang, target: "_blank", text: t("questions_link") })));
  const best = bestBlock(task);
  if (best) body.append(best);
  body.append(el("h3", { text: t("submit_json") }), jsonForm(task));
  if (task.id === "bughunt") body.append(allureForm());
  card.append(body);
  return card;
}

function renderSummary(tasks) {
  const panel = document.getElementById("summary");
  if (!token) { panel.hidden = true; return; }
  const done = tasks.filter((x) => x.progress.status === "done").length;
  const bh = tasks.find((x) => x.id === "bughunt").progress;
  const stats = document.getElementById("summary-stats");
  stats.replaceChildren(
    el("div", { class: "stat" }, el("div", { class: "num", text: done + " / " + tasks.length }), el("div", { class: "lbl", text: t("stat_done") })),
    el("div", { class: "stat" }, el("div", { class: "num", text: bh.done + " / " + bh.total }), el("div", { class: "lbl", text: t("stat_cases") })));
  panel.hidden = false;
}

async function loadTasks() {
  const holder = document.getElementById("tasks");
  const errBox = document.getElementById("load-error");
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const data = await api("/trainer/api/tasks?lang=" + lang);
      holder.replaceChildren(...data.tasks.map(taskCard));
      renderSummary(data.tasks);
      errBox.hidden = true;
      loadIssues();
      return;
    } catch (e) {
      if (e.status === 401 && token) {
        token = null; store.set("serenity.token", null); renderToken();
        continue;
      }
      if (attempt === 2) {
        errBox.hidden = false;
        errBox.replaceChildren(t("load_failed") + e.message + " ", el("button", { class: "secondary", text: t("retry"), onclick: loadTasks }));
      } else await new Promise((r) => setTimeout(r, 500 * (attempt + 1)));
    }
  }
}

async function loadIssues() {
  const panel = document.getElementById("issues-panel");
  if (!token) { panel.hidden = true; return; }
  panel.hidden = false;
  const holder = document.getElementById("issues");
  try {
    const items = await api("/trainer/api/issues");
    if (!items.length) { holder.replaceChildren(el("p", { class: "muted", text: t("issues_empty") })); return; }
    const head = el("tr", {}, ...["col_id", "col_sev", "col_title", "col_test", "col_source", "col_created"].map(
      (k, i) => el("th", { class: i >= 3 ? "col-opt" : "", text: t(k) })));
    const rows = items.slice().reverse().map((it) => el("tr", {},
      el("td", { class: "mono nowrap", text: it.id }),
      el("td", { class: "sev" }, it.severity ? el("span", { class: "badge in_progress", text: it.severity }) : "-"),
      el("td", {}, el("div", { text: it.title }), it.description ? el("div", { class: "issue-desc", text: it.description.slice(0, 300) }) : null),
      el("td", { class: "col-opt mono test", text: [it.test, it.incident].filter(Boolean).join(" / ") || "-" }),
      el("td", { class: "col-opt nowrap", text: it.source || "-" }),
      el("td", { class: "col-opt nowrap", text: (it.created_at || "").slice(0, 16).replace("T", " ") })));
    holder.replaceChildren(el("table", { class: "issues" }, el("thead", {}, head), el("tbody", {}, ...rows)));
  } catch (e) {
    holder.replaceChildren(el("p", { class: "muted", text: e.message }));
  }
}

async function refreshProgress() {
  try {
    const data = await api("/trainer/api/tasks?lang=" + lang);
    data.tasks.forEach((task) => {
      const card = document.getElementById("task-" + task.id);
      if (!card) return;
      card.querySelector("summary .prog").textContent = progressText(task);
      card.querySelector("summary .badge").replaceWith(statusBadge(task.progress.status));
      if (task.id === "bughunt") {
        const old = card.querySelector("#bughunt-found");
        if (old) old.replaceWith(bughuntProgress(task));
      }
    });
    renderSummary(data.tasks);
  } catch (e) { /* keep the current view */ }
}

document.addEventListener("DOMContentLoaded", () => {
  applyStatic();
  renderToken();
  document.querySelectorAll(".lang-btn").forEach((b) => b.addEventListener("click", () => {
    lang = b.dataset.lang; store.set("serenity.lang", lang); applyStatic(); loadTasks();
  }));
  document.getElementById("btn-token").addEventListener("click", async () => {
    const nick = document.getElementById("nickname").value.trim();
    try {
      const r = await api("/trainer/token", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nickname: nick }),
      });
      token = r.token; nickname = r.nickname;
      store.set("serenity.token", token); store.set("serenity.nickname", nickname);
      showTokenError(""); renderToken(); loadTasks();
    } catch (e) { showTokenError(e.message); }
  });
  document.getElementById("btn-use").addEventListener("click", () => {
    const v = document.getElementById("token-input").value.trim();
    if (v) useToken(v);
  });
  document.getElementById("btn-logout").addEventListener("click", () => {
    token = null; nickname = null;
    store.set("serenity.token", null); store.set("serenity.nickname", null);
    renderToken(); loadTasks();
  });
  loadTasks();
});
