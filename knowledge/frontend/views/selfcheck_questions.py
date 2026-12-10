"""Вопросы для самопроверки: рабочие ситуации с разбором каждого варианта.

Один вопрос на экране: кто пришёл с задачей, зачем этот шаг, входные
данные, варианты. После проверки у каждого варианта видно, верный он
или нет и почему. Справа - прогресс и список всех шагов.
"""

import html

import streamlit as st

from components.icons import page_header
from components.theme import ACID_GREEN, INK, PINK, VIOLET
from selfcheck.questions import QUESTIONS, score

STATE = "selfcheck_answers"      # {question_id: выбранный индекс}, только проверенные
STEP = "selfcheck_step"

answers: dict[str, int] = st.session_state.setdefault(STATE, {})
total = len(QUESTIONS)
step = min(st.session_state.setdefault(STEP, 0), total)   # total = экран итогов


def go(index: int) -> None:
    st.session_state[STEP] = index


def reset() -> None:
    st.session_state[STATE] = {}
    st.session_state[STEP] = 0
    for q in QUESTIONS:
        st.session_state.pop(f"pick_{q.id}", None)


st.markdown(f"""
<style>
.sc-hero {{ background: {INK}; color: #fff; border-radius: 18px;
           padding: 18px 22px; margin-bottom: 14px; }}
.sc-hero b {{ color: #fff; }}
.sc-hero p {{ margin: 4px 0 0; color: #DCD6F7; font-size: .95rem; }}
.sc-kicker {{ font-size: .8rem; letter-spacing: .08em; text-transform: uppercase;
             color: {VIOLET}; font-weight: 700; }}
.sc-who {{ display: inline-block; background: {VIOLET}14; color: {VIOLET}; border-radius: 999px;
          padding: 3px 12px; font-size: .85rem; font-weight: 600; margin-bottom: 8px; }}
.sc-why {{ border-left: 4px solid {VIOLET}; background: {VIOLET}0D; padding: 8px 12px;
          border-radius: 0 10px 10px 0; margin: 10px 0; font-size: .93rem; }}
.sc-opt {{ border-radius: 12px; padding: 10px 14px; margin: 8px 0;
          border: 1.5px solid #E4DEF5; background: #fff; }}
.sc-opt.ok {{ border-color: {ACID_GREEN}; background: {ACID_GREEN}14; }}
.sc-opt.bad {{ border-color: {PINK}; background: {PINK}10; }}
.sc-opt .t {{ font-weight: 600; }}
.sc-opt .w {{ margin-top: 4px; font-size: .92rem; color: #3B3355; }}
.sc-opt .me {{ font-size: .78rem; font-weight: 700; color: {VIOLET}; margin-left: 6px; }}
</style>
""", unsafe_allow_html=True)

page_header("quiz", "Вопросы для самопроверки",
            "Рабочие ситуации на проекте Serenity. После ответа разбираем каждый вариант.")

main, side = st.columns([2.6, 1], gap="large")

# ── правая колонка: прогресс и список шагов ──────────────────────────
with side, st.container(border=True):
    right, done = score(answers)
    st.markdown(f"**Пройдено {done} из {total}**")
    st.progress(done / total)
    if done:
        st.caption(f"Верных ответов: {right} из {done}")
    st.markdown('<div class="sc-kicker">Все шаги</div>', unsafe_allow_html=True)
    for i, q in enumerate(QUESTIONS):
        if q.id in answers:
            mark = "✅" if answers[q.id] == q.correct_index else "❌"
        else:
            mark = "▫️"
        label = f"{mark} {i + 1}. {q.topic}"
        st.button(label, key=f"jump_{q.id}", on_click=go, args=(i,), use_container_width=True,
                  type="primary" if i == step else "secondary")
    st.button("🏁 Итоги", key="jump_summary", on_click=go, args=(total,), use_container_width=True,
              type="primary" if step == total else "secondary")
    st.button("↺ Начать заново", key="reset", on_click=reset, use_container_width=True)


# ── экран итогов ─────────────────────────────────────────────────────
def summary() -> None:
    right, done = score(answers)
    st.markdown(
        f'<div class="sc-hero"><b>Итоги: {right} из {total}</b>'
        f'<p>Отвечено {done} из {total}. Ниже темы, которые стоит перечитать.</p></div>',
        unsafe_allow_html=True,
    )
    wrong = [q for q in QUESTIONS if q.id in answers and answers[q.id] != q.correct_index]
    skipped = [q for q in QUESTIONS if q.id not in answers]
    if not wrong and not skipped:
        st.success("Все ответы верные. Дальше - практика: "
                   "задания тренажёра во вкладке \"Практика\".")
    for q in wrong:
        with st.container(border=True):
            st.markdown(f"❌ **{q.topic}**")
            st.markdown(q.revisit)
            if q.page:
                try:
                    st.page_link(q.page, label=f"Открыть: {q.page_label}", icon="➡️")
                except Exception:  # страница вне навигации (например, в тестах)
                    st.caption(f"Страница: {q.page_label}")
    if skipped:
        st.info("Без ответа: " + ", ".join(q.topic for q in skipped))
    if done < total:
        first = next(i for i, q in enumerate(QUESTIONS) if q.id not in answers)
        st.button("Вернуться к неотвеченным", on_click=go, args=(first,), type="primary")


# ── экран вопроса ────────────────────────────────────────────────────
def question(i: int) -> None:
    q = QUESTIONS[i]
    st.markdown(
        f'<div class="sc-hero"><b>Шаг {i + 1} из {total} · {html.escape(q.topic)}</b>'
        f'<p>{html.escape(q.situation)}</p></div>',
        unsafe_allow_html=True,
    )
    with st.container(border=True):
        st.markdown(f'<span class="sc-who">{html.escape(q.who)}</span>', unsafe_allow_html=True)
        st.markdown(f'<div class="sc-why"><b>Зачем этот шаг.</b> {html.escape(q.purpose)}</div>',
                    unsafe_allow_html=True)
        if q.data:
            with st.expander("Изучить входные данные", expanded=True):
                st.code(q.data, language=q.data_lang)

        st.markdown(f"#### {q.prompt}")
        checked = q.id in answers
        if not checked:
            pick = st.radio(
                "Ваш ответ", range(len(q.options)), index=None, key=f"pick_{q.id}",
                format_func=lambda k: q.options[k].text, label_visibility="collapsed",
            )
            if st.button("Проверить ответ", type="primary", disabled=pick is None,
                         key=f"check_{q.id}"):
                answers[q.id] = pick
                st.rerun()
        else:
            mine = answers[q.id]
            if mine == q.correct_index:
                st.success("Верно!")
            else:
                st.error("Не совсем. Разбор всех вариантов ниже.")
            for k, opt in enumerate(q.options):
                cls = "ok" if opt.correct else "bad"
                mark = "✅" if opt.correct else "❌"
                me = '<span class="me">ваш ответ</span>' if k == mine else ""
                st.markdown(
                    f'<div class="sc-opt {cls}">'
                    f'<div class="t">{mark} {html.escape(opt.text)}{me}</div>'
                    f'<div class="w">{html.escape(opt.why)}</div></div>',
                    unsafe_allow_html=True,
                )
            if mine != q.correct_index:
                st.info(f"Что перечитать: {q.revisit}")

    back, forward = st.columns(2)
    back.button("← Назад", disabled=i == 0, on_click=go, args=(i - 1,), use_container_width=True)
    forward.button("Далее →" if i + 1 < total else "К итогам →", on_click=go, args=(i + 1,),
                   use_container_width=True, type="primary" if q.id in answers else "secondary")


with main:
    if step >= total:
        summary()
    else:
        question(step)
