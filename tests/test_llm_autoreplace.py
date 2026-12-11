"""Тесты AI-автозамены слова через LLM: хоткей Ctrl+Pause и режим по пробелу.

Хоткей ai_convert_last_word (Ctrl+Pause) исправляет последнее набранное
слово через LLM — раскладка и опечатки, которых нет в словарях.
Галочка ai.autoreplace_llm включает автоматическую правку слова по
пробелу, если слово неизвестно словарю текущего языка.
"""

from __future__ import annotations

import dataclasses

from pswitcher.core.ai import AIProfile
from pswitcher.core.hotkeys import KEY_NAMES
from pswitcher.runtime import Runtime
from test_runtime import GHBDTN_VKS, FakePorts, manual_settings


class FakeLLM:
    """AI-корректор-заглушка: ask() возвращает заданный ответ."""

    def __init__(self, answer: str, base_url: str = "http://localhost:11434/v1") -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []
        self.profile = AIProfile(name="Ollama", base_url=base_url, model="llama3.1")

    def ask(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        self.calls.append((system_prompt, user_prompt))
        return self.answer, "llama3.1"


def _runtime(llm: FakeLLM, ports: FakePorts | None = None, **settings_kwargs):
    """Runtime с синхронным run_async (async-действия выполняются сразу)."""
    settings = manual_settings()
    for key, value in settings_kwargs.items():
        if "." in key:
            section, attr = key.split(".", 1)
            setattr(getattr(settings, section), attr, value)
        else:
            setattr(settings, key, value)
    fake = ports if ports is not None else FakePorts()
    ports_obj = dataclasses.replace(fake.to_ports(), run_async=lambda job: job())
    return Runtime(settings, ports=ports_obj, ai_corrector=llm), fake


class TestAIConvertLastWordHotkey:
    """Ctrl+Pause: LLM исправляет последнее слово."""

    def test_fixes_wrong_layout_word(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        # стёрто слово+пробел (7), напечатано «привет »; раскладка -> RU
        assert fake.replacements == [(7, "привет ")]
        assert fake.switch_calls == ["ru"]
        user_prompt = llm.calls[0][1]
        assert "ghbdtn" in user_prompt

    def test_word_without_space(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет")]

    def test_same_answer_no_replacement(self) -> None:
        llm = FakeLLM("ghbdtn")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []

    def test_garbage_answer_no_replacement(self) -> None:
        llm = FakeLLM("исправлено слово\nвторая строка")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []

    def test_answer_cleaned_from_quotes(self) -> None:
        llm = FakeLLM("«привет»")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет")]

    def test_no_word_noop(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(llm)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []
        assert llm.calls == []

    def test_no_ai_configured_noop(self) -> None:
        """AI не настроен (пустой список профилей) — слово не заменяется."""
        settings = manual_settings()
        settings.ai.profiles = []
        fake = FakePorts()
        ports_obj = dataclasses.replace(fake.to_ports(), run_async=lambda job: job())
        runtime = Runtime(settings, ports=ports_obj)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []

    def test_external_profile_blocked_in_local_only(self) -> None:
        llm = FakeLLM("привет", base_url="https://api.groq.com/openai/v1")
        runtime, fake = _runtime(
            llm, **{"network.local_network_only": True}
        )
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []
        assert llm.calls == []


class TestAIAutoreplaceOnSpace:
    """Галочка ai.autoreplace_llm: слово неизвестно словарю — правит LLM."""

    def test_unknown_word_fixed_automatically(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(
            llm, autoreplace_enabled=False, **{"ai.autoreplace_llm": True}
        )
        # «ghbdtn» (EN-раскладка) — в словаре английского такого слова нет
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert llm.calls  # слово ушло в LLM
        assert fake.replacements == [(7, "привет ")]

    def test_known_word_not_sent(self) -> None:
        llm = FakeLLM("hello")
        runtime, fake = _runtime(
            llm, autoreplace_enabled=False, **{"ai.autoreplace_llm": True}
        )
        hello_vks = [ord(c) for c in "HELLO"]
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=hello_vks)
        assert llm.calls == []  # обычное слово не отправляется
        assert fake.replacements == []

    def test_disabled_by_default(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(llm, autoreplace_enabled=False)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert llm.calls == []
        assert fake.replacements == []

    def test_local_autoreplace_takes_priority(self) -> None:
        """Локальная автозамена сработала — LLM не вызывается."""
        llm = FakeLLM("привет")
        runtime, fake = _runtime(
            llm, autoreplace_enabled=True, **{"ai.autoreplace_llm": True}
        )
        assert runtime.settings.autoreplace_enabled
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert llm.calls == []
        assert fake.replacements == [(6, "привет ")]

    def test_typing_during_llm_wait_cancels(self) -> None:
        """Пользователь продолжил печатать — замена отменяется."""
        llm = FakeLLM("привет")
        runtime, fake = _runtime(
            llm, autoreplace_enabled=False, **{"ai.autoreplace_llm": True}
        )
        # фоновая замена стартует со «старым» seq: пользователь печатал
        runtime._ai_autoreplace_job("ghbdtn", "en", seq=runtime._input_seq + 5)
        assert fake.replacements == []

    def test_wrong_layout_result_switches_layout(self) -> None:
        llm = FakeLLM("привет")
        runtime, fake = _runtime(
            llm, autoreplace_enabled=False, **{"ai.autoreplace_llm": True}
        )
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.switch_calls == ["ru"]

    def test_short_word_skipped(self) -> None:
        llm = FakeLLM("ок")
        runtime, _fake = _runtime(
            llm, autoreplace_enabled=False, **{"ai.autoreplace_llm": True}
        )
        runtime.handle_event("down", ord("O"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=[ord("O")])
        assert llm.calls == []


class DeferredRunner:
    """run_async-порт с отложенным исполнением: копит задачи, исполняет по release().

    Имитирует живую систему: LLM отвечает не мгновенно, а после того,
    как хук уже пропустил keyup пробела (и, возможно, следующие нажатия).
    """

    def __init__(self) -> None:
        self.pending: list = []

    def __call__(self, job) -> None:
        self.pending.append(job)

    def release(self) -> None:
        jobs, self.pending = self.pending, []
        for job in jobs:
            job()


class TestAIAutoreplaceRealisticStream:
    """Регрессия #38: живой поток событий содержит keyup каждой клавиши.

    Раньше _input_seq инкрементился и на keyup: keyup пробела,
    запустившего замену, отменял AI-задачу ещё до ответа модели —
    замена не выполнялась никогда, а при «мгновенном» ответе
    стреляла ровно в момент лага ввода.
    """

    VKS = GHBDTN_VKS

    def _type_word(self, runtime, vks) -> None:
        """Реалистичный ввод слова с пробелом: down+up каждой клавиши."""
        for vk in vks:
            runtime.handle_event("down", vk)
            runtime.handle_event("up", vk)
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=vks)
        runtime.handle_event("up", KEY_NAMES["space"])

    def _runtime_deferred(self, llm, **settings_kwargs):
        settings = manual_settings()
        for key, value in settings_kwargs.items():
            if "." in key:
                section, attr = key.split(".", 1)
                setattr(getattr(settings, section), attr, value)
            else:
                setattr(settings, key, value)
        fake = FakePorts()
        runner = DeferredRunner()
        ports_obj = dataclasses.replace(fake.to_ports(), run_async=runner)
        return Runtime(settings, ports=ports_obj, ai_corrector=llm), fake, runner

    def test_space_keyup_does_not_cancel_replacement(self) -> None:
        """Пробел отпущен, затем LLM ответила — замена обязана сработать."""
        llm = FakeLLM("привет")
        runtime, fake, runner = self._runtime_deferred(
            llm, **{"ai.autoreplace_llm": True}
        )
        self._type_word(runtime, self.VKS)
        runner.release()  # LLM ответила после отпускания пробела
        assert fake.replacements == [(7, "привет ")]

    def test_next_real_keypress_cancels_replacement(self) -> None:
        """Пользователь начал печатать следующее слово — замена отменена."""
        llm = FakeLLM("привет")
        runtime, fake, runner = self._runtime_deferred(
            llm, **{"ai.autoreplace_llm": True}
        )
        self._type_word(runtime, self.VKS)
        # начало следующего слова: живое нажатие ПОСЛЕ отпускания пробела
        runtime.handle_event("down", ord("V"))
        runner.release()
        assert fake.replacements == []
        assert fake.switch_calls == []

    def test_single_flight_latest_word_wins(self) -> None:
        """Серия неизвестных слов: LLM зовётся только для последнего (#36).

        Раньше каждое слово порождало свой фоновый поток с запросом
        до 30 с — наводнение потоков душило LL-хук (зависание ввода).
        """
        llm = FakeLLM("привет")
        runtime, fake, runner = self._runtime_deferred(
            llm, **{"ai.autoreplace_llm": True}
        )
        second = [ord(c) for c in "VKFJL"]  # «млошд» — тоже неизвестно словарю
        self._type_word(runtime, self.VKS)
        self._type_word(runtime, second)
        # job запущен один: второе слово легло в почтовый ящик — его
        # обрабатывает тот же job; LLM-запрос уходит только для свежего
        # слова, устаревшее отбрасывается по seq ещё до сети
        runner.release()
        assert len(llm.calls) == 1
        assert "vkfjl" in llm.calls[0][1]
        assert fake.replacements == [(6, "привет ")]

    def test_layout_switches_only_after_successful_replace(self) -> None:
        """Замена отменена — раскладка не переключается.

        Раньше AI-задача переключала раскладку ДО замены: при отмене
        (пользователь печатает) ввод посреди слова переворачивался и
        порождал «нераспознанные» слова (#36).
        """
        llm = FakeLLM("привет")
        fake = FakePorts()
        runner = DeferredRunner()
        replaced: list[tuple[int, str]] = []

        def _refuse(count: int, text: str, expected_focus: object = None) -> bool:
            replaced.append((count, text))
            return False

        ports_obj = dataclasses.replace(
            fake.to_ports(), run_async=runner, replace_word=_refuse
        )
        settings = manual_settings()
        settings.ai.autoreplace_llm = True
        runtime = Runtime(settings, ports=ports_obj, ai_corrector=llm)
        self._type_word(runtime, self.VKS)
        runner.release()
        assert replaced == [(7, "привет ")]  # замена была запрошена…
        assert fake.switch_calls == []  # …но отменена — раскладка не тронута

    def test_backoff_after_llm_failure(self, monkeypatch) -> None:
        """Сбой LLM — пауза: следующий пробел не дёргает сервер тут же."""
        from pswitcher.core.ai import AICorrectionError

        class FailingLLM(FakeLLM):
            def ask(self, system_prompt, user_prompt):
                self.calls.append((system_prompt, user_prompt))
                raise AICorrectionError("все модели не ответили")

        llm = FailingLLM("x")
        runtime, fake, runner = self._runtime_deferred(
            llm, **{"ai.autoreplace_llm": True}
        )
        fake_clock = {"now": 1000.0}
        monkeypatch.setattr(
            "pswitcher.runtime.time.monotonic", lambda: fake_clock["now"]
        )
        self._type_word(runtime, self.VKS)
        runner.release()
        assert len(llm.calls) == 1  # первая попытка была
        # сразу следующее слово — запрос не уходит: пауза активна
        self._type_word(runtime, self.VKS)
        runner.release()
        assert len(llm.calls) == 1
        assert fake.replacements == []
        # пауза прошла — запрос снова уходит
        fake_clock["now"] += runtime._AI_FAIL_BACKOFF_S + 1
        self._type_word(runtime, self.VKS)
        runner.release()
        assert len(llm.calls) == 2

    def test_local_autoreplace_clears_last_word_for_pause(self) -> None:
        """После локальной автозамены Pause не конвертирует «призрак».

        Раньше _last_word_vks хранил ДО-замены слово: Pause стирал
        len('ghbdtn')+1=7 символов, хотя в редакторе уже «привет ».
        """
        llm = FakeLLM("привет")
        runtime, fake, runner = self._runtime_deferred(
            llm, autoreplace_enabled=True, **{"ai.autoreplace_llm": True}
        )
        self._type_word(runtime, self.VKS)
        # буфер «последнего слова» уже невалиден сразу после решения
        assert runtime._last_word_vks is None
        assert runtime._last_word_spaced is False
        runner.release()  # фоновая замена слова выполнена
        assert fake.replacements == [(6, "привет ")]
        # Pause: не должен стирать ничего — слово в редакторе другое
        runtime.handle_event("down", KEY_NAMES["pause"])
        runner.release()
        assert len(fake.replacements) == 1  # новых замен нет
