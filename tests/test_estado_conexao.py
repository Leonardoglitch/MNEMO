"""Testes do estado online/offline e do indicador visual no painel."""

import io

import pytest
from rich.console import Console
from rich.theme import Theme

from chat_ui import ChatUI
from config import Config
from mnemo.estado import EstadoConexao, formatar_estado, glifo_estado


class FluxoLegacy(io.StringIO):
    encoding = "cp1252"


def _console(width: int = 100, legacy: bool = False) -> Console:
    return Console(
        file=FluxoLegacy() if legacy else io.StringIO(),
        width=width,
        force_terminal=False,
    )


def test_estado_agregado():
    assert EstadoConexao(True, True).online is True
    assert EstadoConexao(True, True).etiqueta == "Online"
    assert EstadoConexao(True, False).online is False
    assert EstadoConexao(False, True).online is False
    assert EstadoConexao(False, False).etiqueta == "Sem ligação ao modelo"
    assert EstadoConexao(por_verificar=True).etiqueta == "A verificar…"
    assert EstadoConexao(offline_manual=True).etiqueta == "Offline (manual) · /online"


def test_estado_com_imutavel():
    original = EstadoConexao(True, True)
    alterado = original.com(embeddings_ok=False, motivo="DEGRADED")
    assert original.online is True
    assert alterado.online is False
    assert alterado.motivo == "DEGRADED"


def test_atualizar_estado_por_eventos():
    from mnemo.estado import atualizar_estado

    inicial = EstadoConexao(por_verificar=True)
    assert atualizar_estado(inicial, "primeira_mensagem").etiqueta == "A verificar…"
    assert atualizar_estado(inicial, "resposta_ok").etiqueta == "Pesquisa só por texto"
    assert atualizar_estado(inicial, "erro_llm", motivo="timeout").etiqueta == "Sem ligação ao modelo"
    com_llm = EstadoConexao(llm_ok=True)
    assert atualizar_estado(com_llm, "erro_embeddings").etiqueta == "Pesquisa só por texto"
    assert atualizar_estado(inicial, "online").etiqueta == "Online"
    assert atualizar_estado(inicial, "offline").etiqueta == "Sem ligação ao modelo"
    for evento in ("resposta_ok", "online", "offline", "erro_llm", "erro_embeddings", "primeira_mensagem"):
        assert atualizar_estado(inicial, evento, offline_forcado=True).etiqueta == "Offline (manual) · /online"
    with pytest.raises(ValueError):
        atualizar_estado(inicial, "desconhecido")


def test_glifo_e_formatacao():
    assert glifo_estado(_console()) == "●"
    assert glifo_estado(_console(legacy=True)) == "•"
    assert formatar_estado(_console(), EstadoConexao(True, True)) == "[success]● Online[/success]"
    assert formatar_estado(_console(), EstadoConexao(True, False)) == "[error]● Pesquisa só por texto[/error]"
    assert formatar_estado(_console(legacy=True), EstadoConexao(False, False)) == "[error]• Sem ligação ao modelo[/error]"


def test_welcome_sem_estado_no_topo():
    from mnemo.estado import ResumoPainel
    resumo = ResumoPainel(notas=9, trechos=15, git_ativo=True, git_branch="main", git_commits=24)
    for estado in (EstadoConexao(True, True), EstadoConexao(True, False, motivo="DEGRADED")):
        buf = io.StringIO()
        ui = ChatUI(Config({"theme": "dark"}))
        ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
        ui.welcome("vault-teste", "modelo", estado=estado, resumo=resumo)
        assert "Online" not in buf.getvalue()
        assert "Offline" not in buf.getvalue()
        assert "MNEMO · vault-teste" in buf.getvalue()


def test_welcome_cp1252_sem_erro():
    buf = FluxoLegacy()
    ui = ChatUI(Config({"theme": "dark"}))
    ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
    ui.welcome("vault-teste", "modelo", estado=EstadoConexao(False, False))
    assert "Mnemo" in buf.getvalue()
    assert "▀" not in buf.getvalue()


def test_main_arranca_offline_sem_sair(monkeypatch, tmp_path):
    import sys
    from mnemo.modelo_nvidia import ClienteNVIDIA, ErroModeloNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    vault = tmp_path / "vault"
    (vault / "notas" / "projetos").mkdir(parents=True)
    (vault / ".vault").mkdir()
    (vault / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )

    monkeypatch.setattr(ClienteNVIDIA, "health_check", lambda self, timeout=None: (False, "API DEGRADED"))
    monkeypatch.setattr(
        NvidiaEmbeddings,
        "embed",
        lambda self, textos, input_type="passage", dimensions=None: (_ for _ in ()).throw(
            ErroModeloNVIDIA("DEGRADED")
        ),
    )
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(sys, "argv", ["chat.py", "--vault", str(vault), "--theme", "dark", "--no-mascote"])

    # Simula PromptSession (sem TTY) e interação mínima: /status, /offline, /online, sair
    class SessionFalsa:
        def __init__(self, respostas):
            self.respostas = list(respostas)
            self.ordem = []

        def prompt(self, texto=""):
            self.ordem.append(texto)
            return self.respostas.pop(0)

    class UIStub:
        def __init__(self):
            self.console = Console(file=io.StringIO(), width=100, force_terminal=False)
            self.saidas = []
            self.respostas = ["/status", "/offline", "/online", "sair"]
            self.ordem = []
            self._session = SessionFalsa(self.respostas)
            self.ordem = self._session.ordem

        @property
        def session(self):
            return self._session

        def update_completer(self, root):
            pass

        def welcome(self, vault, model, estado=None, resumo=None):
            self.saidas.append(("welcome", estado.online if estado else None, estado.motivo if estado else None))

        def mostrar_estado(self, estado, detalhe=None):
            self.saidas.append(("estado", estado.online, detalhe))

        def show_status(self, *args, **kwargs):
            self.saidas.append(("status", kwargs.get("estado").online))

        def prompt(self, texto=None):
            return self._session.prompt(texto or "")

        def atualizar_barra(self, texto):
            self.barra = texto

        def thinking(self, detalhe=None, ao_repetir=None):
            from contextlib import nullcontext
            return nullcontext()

        def print_response(self, texto):
            self.saidas.append(("resposta", texto))

        def print_token_usage(self, *args, **kwargs):
            pass

        def print_error(self, msg):
            self.saidas.append(("erro", msg))

        def confirm(self, *args, **kwargs):
            return True

    import chat
    ui_stub = UIStub()
    monkeypatch.setattr(chat, "ChatUI", lambda config: ui_stub)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark"})))
    monkeypatch.setattr(chat, "_salvar_historico", lambda *a, **k: None)

    chat.main()  # não deve levantar SystemExit

    assert ui_stub.saidas[0][0] == "welcome"
    assert ui_stub.saidas[0][1] is False
    assert any(s[0] == "status" and s[1] is False for s in ui_stub.saidas)
    assert any(s[0] == "estado" and s[1] is False for s in ui_stub.saidas)


def test_estado_muda_para_online_apos_resposta_llm_e_embeddings(monkeypatch, tmp_path):
    """Arranque 'A verificar', 1.ª mensagem reativa embeddings e LLM responde -> ● Online."""
    import sys
    from contextlib import nullcontext
    from mnemo.modelo_nvidia import ClienteNVIDIA, ErroModeloNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    vault = tmp_path / "vault"
    (vault / "notas" / "projetos").mkdir(parents=True)
    (vault / ".vault").mkdir()
    (vault / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )

    # health_check falha no arranque, mas conversar() funciona
    monkeypatch.setattr(ClienteNVIDIA, "health_check", lambda self, timeout=None: (False, "HTTP 400 DEGRADED"))
    monkeypatch.setattr(
        ClienteNVIDIA,
        "conversar",
        lambda self, mensagens, ferramentas=None, stream=False: (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    )
    # embeddings recuperam após a 1.ª pergunta
    import numpy as np
    monkeypatch.setattr(
        NvidiaEmbeddings,
        "embed",
        lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048),
    )
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(sys, "argv", ["chat.py", "--vault", str(vault), "--theme", "dark", "--no-mascote"])

    class SessionFalsa:
        def __init__(self, respostas):
            self.respostas = list(respostas)

        def prompt(self, texto=""):
            return self.respostas.pop(0)

    class UIStub:
        def __init__(self):
            self.console = Console(file=io.StringIO(), width=100, force_terminal=False)
            self.saidas = []
            self._session = SessionFalsa(["ola", "sair"])

        @property
        def session(self):
            return self._session

        def update_completer(self, root):
            pass

        def welcome(self, vault, model, estado=None, resumo=None):
            self.saidas.append(("welcome", estado.online if estado else None))

        def mostrar_estado(self, estado, detalhe=None):
            self.saidas.append(("estado", estado.online))

        def show_status(self, *args, **kwargs):
            pass

        def prompt(self, texto=None):
            return self._session.prompt(texto or "")

        def atualizar_barra(self, texto):
            self.barra = texto

        def thinking(self, detalhe=None, ao_repetir=None):
            return nullcontext()

        def print_response(self, texto):
            self.saidas.append(("resposta", texto))

        def confirm(self, *args, **kwargs):
            return True

    import chat
    ui_stub = UIStub()
    monkeypatch.setattr(chat, "ChatUI", lambda config: ui_stub)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark"})))
    monkeypatch.setattr(chat, "_salvar_historico", lambda *a, **k: None)

    chat.main()

    assert ui_stub.saidas[0] == ("welcome", False)
    assert ("resposta", "Olá!") in ui_stub.saidas
    # avaliar_estado na 1.ª mensagem reativou embeddings e conversar() respondeu -> Online
    assert "● Online" in ui_stub.barra


def test_offline_forcado_so_reativa_com_online_explicito(monkeypatch, tmp_path):
    """--offline não faz chamadas nem reativa sozinho; /online reativa explicitamente."""
    import sys
    from contextlib import nullcontext
    import numpy as np
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    vault = tmp_path / "vault"
    (vault / "notas" / "projetos").mkdir(parents=True)
    (vault / ".vault").mkdir()
    (vault / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )

    chamadas_rede = {"n": 0}

    def _health(self, timeout=None):
        chamadas_rede["n"] += 1
        return True, None

    monkeypatch.setattr(ClienteNVIDIA, "health_check", _health)
    monkeypatch.setattr(
        ClienteNVIDIA,
        "conversar",
        lambda self, mensagens, ferramentas=None, stream=False: (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    )

    def _embed(self, textos, input_type="passage", dimensions=None):
        chamadas_rede["n"] += 1
        return np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048)

    monkeypatch.setattr(NvidiaEmbeddings, "embed", _embed)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(
        sys, "argv",
        ["chat.py", "--vault", str(vault), "--theme", "dark", "--no-mascote", "--offline"],
    )

    class SessionFalsa:
        def __init__(self, respostas):
            self.respostas = list(respostas)

        def prompt(self, texto=""):
            return self.respostas.pop(0)

    class UIStub:
        def __init__(self):
            self.console = Console(file=io.StringIO(), width=100, force_terminal=False)
            self.saidas = []
            self._session = SessionFalsa(["ola", "/online", "ola", "sair"])

        @property
        def session(self):
            return self._session

        def update_completer(self, root):
            pass

        def welcome(self, vault, model, estado=None, resumo=None):
            self.saidas.append(("welcome", estado.online if estado else None))

        def mostrar_estado(self, estado, detalhe=None):
            self.saidas.append(("estado", estado.online))

        def show_status(self, *args, **kwargs):
            pass

        def prompt(self, texto=None):
            return self._session.prompt(texto or "")

        def atualizar_barra(self, texto):
            self.barra = texto

        def thinking(self, detalhe=None, ao_repetir=None):
            return nullcontext()

        def print_response(self, texto):
            self.saidas.append(("resposta", texto))

        def confirm(self, *args, **kwargs):
            return True

    import chat
    ui_stub = UIStub()
    monkeypatch.setattr(chat, "ChatUI", lambda config: ui_stub)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark"})))
    monkeypatch.setattr(chat, "_salvar_historico", lambda *a, **k: None)

    chat.main()

    assert chamadas_rede["n"] > 0  # /online reativou explicitamente
    assert ui_stub.saidas[0] == ("welcome", False)
    assert ("estado", True) in ui_stub.saidas
    assert "● Online" in ui_stub.barra


def test_config_validate_sem_chave_api(monkeypatch, tmp_path):
    from config import Config

    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    (tmp_path / "notas" / "projetos").mkdir(parents=True)
    (tmp_path / ".vault").mkdir()
    (tmp_path / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )
    assert Config().validate(str(tmp_path)) == []


def test_welcome_barra_hermes_estatica_sem_estado():
    from mnemo.estado import ResumoPainel

    buf = io.StringIO()
    ui = ChatUI(Config({"theme": "dark"}))
    ui.console = Console(file=buf, width=120, force_terminal=False, theme=ui._build_theme())
    resumo = ResumoPainel(
        notas=9,
        trechos=15,
        fts_kb=260,
        vetores=0,
        vetores_modelo="local-fake-512/512",
        pastas="projetos/, estudo/, historico/",
        git_ativo=True,
        git_branch="main",
        git_commits=24,
    )
    ui.welcome(
        "vault-teste",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        estado=EstadoConexao(True, False, motivo="HTTP Error 400: DEGRADED function cannot be invoked"),
        resumo=resumo,
    )
    texto = buf.getvalue()
    # Painel aberto com métricas, atalhos e separador, sem caixa fechada
    assert "MNEMO · vault-teste (main:24)" in texto
    assert "9 notas · 15 trechos · índice OK (260 KB)" in texto
    assert "Atalhos:" in texto
    assert "● Offline" not in texto  # Opção A: estado só na barra inferior
    assert "───" in texto
    assert "┌" not in texto and "│" not in texto
    # Secção 6 (Dica) ausente
    assert "Dica" not in texto
    assert "funcionam sem a NVIDIA" not in texto


def test_layout_tem_separador_abaixo_do_prompt_e_fundo_default(monkeypatch):
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.layout import HSplit, Window
    from prompt_toolkit.output import DummyOutput
    import chat_ui

    original = chat_ui.PromptSession

    class PromptSemTTY(original):
        def __init__(self, *args, **kwargs):
            kwargs["output"] = DummyOutput()
            kwargs["input"] = DummyInput()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(chat_ui, "PromptSession", PromptSemTTY)
    ui = ChatUI(Config({"theme": "dark"}))
    ui._setup_prompt_session()
    container = ui.session.layout.container
    assert isinstance(container, HSplit)
    # Separador logo antes do bottom_toolbar (último filho)
    assert isinstance(container.children[-2], Window)
    assert ui.session.layout.current_control is not None
    attrs = ui.session.style.get_attrs_for_style_str("class:bottom-toolbar")
    assert attrs.bgcolor == "default"
    assert attrs.reverse is False
    assert "000000" not in str(ui.session.style.style_rules)
    # Separador adapta-se à largura real do terminal
    control = container.children[-2].content
    ui.console.width = 140
    texto = "".join(fragment for _, fragment in control.create_content(140, 1).get_line(0))
    assert len(texto) == 140
    assert set(texto) <= {"─", " "}


def test_atualizar_barra_sem_tty():
    ui = ChatUI(Config({"theme": "dark"}))
    ui.atualizar_barra("● Offline · vault-teste")
    assert ui._barra_texto == "● Offline · vault-teste"


def test_welcome_sem_estado_mantem_comportamento():
    buf = io.StringIO()
    ui = ChatUI(Config({"theme": "dark"}))
    ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
    ui.welcome("vault-teste", "modelo")
    texto = buf.getvalue()
    assert "Online" not in texto
    assert "Offline" not in texto
    assert "Bem-vindo" in texto
