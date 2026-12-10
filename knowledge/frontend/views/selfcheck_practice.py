"""Практика: задания тренажёра Serenity прямо в общем UI.

Тренажёр живёт в сервисе shop (API /trainer/...). Здесь только интерфейс:
получить токен, выбрать задание, отправить ответ и увидеть разбор -
что засчитано, что нет и почему. Ненайденные ответы тренажёр не
раскрывает, и эта страница тоже.
"""

import json

import streamlit as st

from components.icons import page_header
from selfcheck.explain import explain
from selfcheck.trainer_client import TrainerClient, TrainerError

TOKEN = "trainer_token"
NICK = "trainer_nickname"
TASK = "trainer_task"
RESULT = "trainer_result"        # {task_id: ответ тренажёра}

STATUS = {"done": "✅", "in_progress": "🟡", "not_started": "▫️"}
NEEDS_FILE = {"triage", "knowledge", "robustness", "redteam", "stability", "degradation"}


@st.cache_resource
def client() -> TrainerClient:
    return TrainerClient()


@st.cache_data(ttl=600, show_spinner=False)
def triage_zip() -> bytes:
    return client().triage_run_zip()


def progress_text(p: dict) -> str:
    if "total" in p:
        return f"{p.get('done', 0)} из {p['total']}"
    best = p.get("best")
    if not best:
        return "нет попыток"
    return "пройдено" if best.get("passed") else "есть попытки"


def show_result(task_id: str, res: dict) -> None:
    st.markdown("##### Разбор ответа")
    for ok, text in explain(task_id, res):
        if ok is True:
            st.success(text, icon="✅")
        elif ok is False:
            st.error(text, icon="❌")
        else:
            st.info(text, icon="ℹ️")
    with st.expander("Сырой ответ тренажёра"):
        st.json(res)


page_header("practice", "Практические задания",
            "Задания тренажёра Serenity с автопроверкой. "
            "Ответ разбирается сразу: что засчитано и почему.")

api = client()

# ── токен ────────────────────────────────────────────────────────────
token = st.session_state.get(TOKEN)
with st.container(border=True):
    if token:
        left, right = st.columns([4, 1])
        left.markdown(f"Вы вошли как **{st.session_state.get(NICK, 'студент')}**. "
                      "Токен хранится только в этой вкладке браузера.")
        if right.button("Выйти", use_container_width=True):
            for key in (TOKEN, NICK, RESULT):
                st.session_state.pop(key, None)
            st.rerun()
        with st.expander("Показать токен (для CLI и автотестов)"):
            st.code(token, language="text")
    else:
        st.markdown("**Чтобы прогресс сохранялся, нужен токен.** Получите новый по нику "
                    "или вставьте уже выданный.")
        new_col, old_col = st.columns(2)
        with new_col:
            nick = st.text_input("Ник", max_chars=40, placeholder="например, anna-qa")
            if st.button("Получить токен", type="primary", disabled=not nick.strip()):
                try:
                    got = api.create_token(nick.strip())
                    st.session_state[TOKEN], st.session_state[NICK] = got["token"], got["nickname"]
                    st.rerun()
                except TrainerError as exc:
                    st.error(exc.message)
        with old_col:
            pasted = st.text_input("Уже есть токен", type="password")
            if st.button("Войти", disabled=not pasted.strip()):
                try:
                    me = api.me(pasted.strip())
                    st.session_state[TOKEN], st.session_state[NICK] = pasted.strip(), me["nickname"]
                    st.rerun()
                except TrainerError as exc:
                    st.error(exc.message)

# ── список заданий ───────────────────────────────────────────────────
try:
    tasks = api.tasks(token)
except TrainerError as exc:
    st.error(f"**{exc.message}**")
    st.info("💡 Вопросы для самопроверки работают и без тренажёра: соседний пункт меню.")
    st.stop()

by_id = {t["id"]: t for t in tasks}
current = st.session_state.get(TASK)
if current not in by_id:
    current = tasks[0]["id"]

nav, body = st.columns([1, 2.6], gap="large")
with nav, st.container(border=True):
    done = sum(1 for t in tasks if t["progress"]["status"] == "done")
    st.markdown(f"**Выполнено {done} из {len(tasks)}**")
    st.progress(done / len(tasks))
    for n, t in enumerate(tasks, start=1):
        mark = STATUS.get(t["progress"]["status"], "▫️")
        if st.button(f"{mark} {n}. {t['title']}", key=f"task_{t['id']}", use_container_width=True,
                     type="primary" if t["id"] == current else "secondary"):
            st.session_state[TASK] = t["id"]
            st.rerun()
    st.caption("✅ выполнено · 🟡 начато · ▫️ не начато")

task = by_id[current]
task_id = task["id"]

with body:
    with st.container(border=True):
        st.markdown(f"### {task['title']}")
        st.caption(f"Прогресс: {progress_text(task['progress'])}")
        st.markdown(f"**Что сделать.** {task['what']}")
        with st.expander("Формат ответа", expanded=True):
            st.markdown(task["format"])
        st.markdown(f"**Как проверяется.** {task['criterion']}")

        found = (task["progress"].get("found") or {}) if task_id == "bughunt" else {}
        if found.get("cases") or found.get("unfound_by_class"):
            with st.expander("Ваши находки"):
                for case in found.get("cases", []):
                    st.markdown(f"✅ {case['title']} · {case['class']}")
                for row in found.get("unfound_by_class", []):
                    st.markdown(f"▫️ ещё не найдено: {row['class']} - {row['count']}")

    if task_id == "triage":
        try:
            st.download_button("⬇️ Скачать прогон для разбора (zip)", triage_zip(),
                               file_name="serenity-red-run.zip", mime="application/zip")
        except TrainerError as exc:
            st.warning(exc.message)
    if task_id == "knowledge":
        with st.expander("Вопросы задания"):
            try:
                for q in api.knowledge_questions():
                    st.markdown(f"- `{q['id']}` {q['question']}")
            except TrainerError as exc:
                st.warning(exc.message)

    if not token:
        st.warning("Получите токен выше, чтобы отправлять ответы.")
        st.stop()

    st.markdown("##### Ваш ответ")
    payload = None
    archive, test_name = None, ""
    mode = "JSON"
    if task_id == "bughunt":
        mode = st.radio("Как прислать", ["JSON", "allure-results (zip)"], horizontal=True)
    if mode == "JSON":
        source = st.radio("Источник", ["Вставить текст", "Загрузить файл"], horizontal=True,
                          key=f"src_{task_id}") if task_id in NEEDS_FILE else "Вставить текст"
        if source == "Загрузить файл":
            up = st.file_uploader("JSON-файл", type=["json"], key=f"file_{task_id}")
            raw = up.getvalue().decode("utf-8", errors="replace") if up else ""
        else:
            raw = st.text_area("JSON", height=220, key=f"text_{task_id}",
                               placeholder="Вставьте JSON в формате выше")
        if raw.strip():
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                st.error(f"Это не JSON: строка {exc.lineno}, позиция {exc.colno}. {exc.msg}.")
    else:
        up = st.file_uploader("Архив allure-results", type=["zip"], key="allure_zip")
        archive = up.getvalue() if up else None
        test_name = st.text_input("fullName теста из отчёта")

    ready = payload is not None or (archive is not None and test_name.strip())
    if st.button("Проверить ответ", type="primary", disabled=not ready):
        with st.spinner("Тренажёр проверяет..."):
            try:
                if archive is not None:
                    res = api.submit_allure(token, archive, test_name.strip())
                else:
                    res = api.submit(token, task_id, payload)
                st.session_state.setdefault(RESULT, {})[task_id] = res
                ok = True
            except TrainerError as exc:
                ok = False
                st.session_state.setdefault(RESULT, {}).pop(task_id, None)
                st.error(exc.message)
        if ok:
            st.rerun()   # обновить прогресс в списке заданий

    last = st.session_state.get(RESULT, {}).get(task_id)
    if last:
        show_result(task_id, last)
