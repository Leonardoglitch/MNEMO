"""Testes de comandos e comportamento de arranque do chat.py (sem rede)."""

import io
import sys
from contextlib import nullcontext

import pytest
from rich.console import Console

from mnemo.config import Config


class SessionFalsa:
    def __init__(self, respostas):
        self.respostas = list(respostas)

    def prompt(self, texto=""):
        return self.respostas.pop(0)


class UIStub:
    def __init__(self, respostas):
        self.console = Console(file=io.StringIO(), width=100, force_terminal=False)
        self.saidas = []
        self.erros = []
        self._session = SessionFalsa(respostas)
        self.barra = ""

    @property
    def session(self):
        return self._session

    def update_completer(self, root):
        pass

    def welcome(self, vault, model, estado=None, resumo=None):
        pass

    def mostrar_estado(self, estado, detalhe=None):
        self.saidas.append(("estado", estado))

    def show_status(self, *args, **kwargs):
        pass

    def prompt(self, texto=None):
        return self._session.prompt(texto or "")

    def atualizar_barra(self, texto):
        self.barra = texto

    def thinking(self, detalhe=None, ao_repetir=None):
        return nullcontext(None)

    def print_response(self, texto):
        pass

    def print_error(self, msg):
        self.erros.append(msg)

    def confirm(self, *args, **kwargs):
        return True

    def clear(self):
        pass

    def print_panel(self, *args, **kwargs):
        pass


@pytest.fixture
def vault_tmp(tmp_path):
    vault = tmp_path / "vault"
    (vault / "notas" / "projetos").mkdir(parents=True)
    (vault / ".vault").mkdir()
    (vault / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )
    return vault


def preparar_main(monkeypatch, vault_tmp, respostas, offline=False):
    import mnemo.cli.app as chat
    ui = UIStub(respostas + ["sair"])
    argv = ["chat.py", "--vault", str(vault_tmp), "--theme", "dark", "--no-mascote"]
    if offline:
        argv.append("--offline")
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(chat, "ChatUI", lambda config: ui)
    monkeypatch.setattr(chat, "carregar_env", lambda *a, **k: None)
    monkeypatch.setattr(chat, "CONFIG_DIR", vault_tmp.parent / ".mnemo")
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark"})))
    monkeypatch.setattr(chat, "_salvar_historico", lambda *a, **k: None)
    return ui


@pytest.mark.parametrize("comando", [
    "/memoria stats", "/git branches", "/timeline", "/tag", "/tags", "/delete x",
])
def test_comandos_shlex_como_primeiro_comando(monkeypatch, vault_tmp, comando):
    import mnemo.cli.app as chat
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    # Sem rede: health check e embeddings falham logo (sem sleeps longos)
    monkeypatch.setattr(ClienteNVIDIA, "health_check", lambda self, timeout=None: (False, "offline"))
    monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, *a, **k: (_ for _ in ()).throw(
        __import__("mnemo.modelo_nvidia", fromlist=["ErroModeloNVIDIA"]).ErroModeloNVIDIA("offline")
    ))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    ui = preparar_main(monkeypatch, vault_tmp, [comando])
    chat.main()  # não deve lançar UnboundLocalError nem outra exceção
    assert ui.erros == []


def test_intervalo_reconexao_300s_e_online_imediato(monkeypatch, vault_tmp):
    import mnemo.cli.app as chat
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    health = {"n": 0}

    def _health(self, timeout=None):
        health["n"] += 1
        return False, "sem rede"

    monkeypatch.setattr(ClienteNVIDIA, "health_check", _health)
    monkeypatch.setattr(
        NvidiaEmbeddings, "embed",
        lambda self, *a, **k: (_ for _ in ()).throw(
            __import__("mnemo.modelo_nvidia", fromlist=["ErroModeloNVIDIA"]).ErroModeloNVIDIA("sem rede")
        ),
    )
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark", "intervalo_reconexao_s": 300})))

    ui = preparar_main(monkeypatch, vault_tmp, ["ola", "segunda", "/online", "terceira"])
    chat.main()
    # 1ª mensagem: 1 verificação; 2ª: bloqueada pelo intervalo; /online: força 2ª verificação
    assert health["n"] == 2


def test_sem_threads_em_segundo_plano(monkeypatch, vault_tmp):
    import threading
    import mnemo.cli.app as chat
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings

    antes = threading.active_count()
    monkeypatch.setattr(ClienteNVIDIA, "health_check", lambda self, timeout=None: (False, "offline"))
    monkeypatch.setattr(
        NvidiaEmbeddings, "embed",
        lambda self, *a, **k: (_ for _ in ()).throw(
            __import__("mnemo.modelo_nvidia", fromlist=["ErroModeloNVIDIA"]).ErroModeloNVIDIA("offline")
        ),
    )
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    preparar_main(monkeypatch, vault_tmp, ["sair"])
    chat.main()
    assert threading.active_count() <= antes


def test_arranque_sem_api_key_rapido_e_offline(monkeypatch, vault_tmp):
    """Critério 3: sem NVIDIA_API_KEY, arranque rápido e barra mostra offline."""
    import time
    import mnemo.cli.app as chat
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    barras = []
    ui = preparar_main(monkeypatch, vault_tmp, ["ola", "sair"])
    original = ui.atualizar_barra
    ui.atualizar_barra = lambda t: (barras.append(t), original(t))
    inicio = time.monotonic()
    chat.main()
    duracao = time.monotonic() - inicio
    assert duracao < 0.5  # arranque ≈ 0,3 s (sem rede, sem chave)
    assert "● Sem ligação ao modelo" in barras[0]
    assert "● Sem ligação ao modelo" in ui.barra


def test_arranque_sem_rede_e_verificacao_unica_na_primeira_mensagem(monkeypatch, vault_tmp):
    import mnemo.cli.app as chat
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings
    import numpy as np

    chamadas = {"health": 0, "conversar": 0, "embed": 0}

    def _health(self, timeout=None):
        chamadas["health"] += 1
        assert timeout == 3
        return True, None

    def _conversar(self, mensagens, ferramentas=None, stream=False):
        chamadas["conversar"] += 1
        return (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    def _embed(self, textos, input_type="passage", dimensions=None):
        chamadas["embed"] += 1
        return np.array([0.02] * 512, dtype=np.float32).reshape(1, 512)

    monkeypatch.setattr(ClienteNVIDIA, "health_check", _health)
    monkeypatch.setattr(ClienteNVIDIA, "conversar", _conversar)
    monkeypatch.setattr(NvidiaEmbeddings, "embed", _embed)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")

    ui = preparar_main(monkeypatch, vault_tmp, ["sair"])
    barra_inicial = []
    original_atualizar = ui.atualizar_barra
    ui.atualizar_barra = lambda t: (barra_inicial.append(t), original_atualizar(t))
    chat.main()
    assert "● A verificar…" in barra_inicial[0]
    assert chamadas == {"health": 0, "conversar": 0, "embed": 0}


def test_offline_forcado_sem_chamadas_rede_e_online_reativa(monkeypatch, vault_tmp):
    import mnemo.cli.app as chat
    from mnemo.modelo_nvidia import ClienteNVIDIA
    from mnemo.memoria.embeddings import NvidiaEmbeddings
    import numpy as np

    chamadas = {"llm": 0, "emb": 0}

    def _health(self, timeout=None):
        chamadas["llm"] += 1
        return True, None

    def _conversar(self, mensagens, ferramentas=None, stream=False):
        chamadas["llm"] += 1
        return (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    def _embed(self, textos, input_type="passage", dimensions=None):
        chamadas["emb"] += 1
        return np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048)

    monkeypatch.setattr(ClienteNVIDIA, "health_check", _health)
    monkeypatch.setattr(ClienteNVIDIA, "conversar", _conversar)
    monkeypatch.setattr(NvidiaEmbeddings, "embed", _embed)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")

    ui = preparar_main(monkeypatch, vault_tmp, ["ola", "/memorizar", "/refletir", "/offline", "ola", "/online", "ola"], offline=True)
    chat.main()

    # Com --offline e /offline: nenhuma chamada até /online; depois /online reativa
    assert chamadas["llm"] == 2  # health_check + conversar após /online
    assert chamadas["emb"] >= 1  # reativar em /online
    assert "Modo offline" in ui.console.file.getvalue()
    assert "● Online" in ui.barra

