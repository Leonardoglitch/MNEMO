"""Critérios de aceitação: servidor 'buraco negro' e tempos de arranque."""

import json
import socket
import threading
import time
import urllib.request

import pytest

from config import Config
from test_chat_comandos import preparar_main


class BuracoNegro:
    """Aceita ligações TCP e nunca envia resposta."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.host, self.port = self.sock.getsockname()
        self._parar = threading.Event()
        self._conns = []
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        self.sock.settimeout(0.1)
        while not self._parar.is_set():
            try:
                conn, _ = self.sock.accept()
                self._conns.append(conn)
            except socket.timeout:
                continue
            except OSError:
                break

    def close(self):
        self._parar.set()
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        self.sock.close()
        self.thread.join(timeout=1)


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


@pytest.fixture
def buraco_negro(monkeypatch):
    srv = BuracoNegro()
    real_urlopen = urllib.request.urlopen

    def _redirecionar(pedido, timeout=None):
        pedido.full_url = f"http://{srv.host}:{srv.port}/v1"
        pedido.host = f"{srv.host}:{srv.port}"
        pedido.type = "http"
        return real_urlopen(pedido, timeout=timeout)

    monkeypatch.setattr(urllib.request, "urlopen", _redirecionar)
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    yield srv
    srv.close()


def test_arranque_e_saida_em_segundos_com_buraco_negro(monkeypatch, vault_tmp, buraco_negro):
    import chat

    ui = preparar_main(monkeypatch, vault_tmp, [])
    ui.prompt = lambda *a, **k: "sair"
    inicio = time.monotonic()
    chat.main()
    assert time.monotonic() - inicio < 2.0
    assert buraco_negro._conns == []  # zero ligações durante o arranque


def test_primeira_mensagem_respeita_timeout_verificacao(monkeypatch, vault_tmp, buraco_negro):
    import chat
    from mnemo.modelo_nvidia import ClienteNVIDIA

    # health_check usa o timeout de verificação (1 s) contra o buraco negro;
    # conversar nem chega a ser chamado porque a verificação falha e /offline não está ativo
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark", "timeout_verificacao_s": 3})))
    ui = preparar_main(monkeypatch, vault_tmp, ["ola"])
    monkeypatch.setattr(
        ClienteNVIDIA, "conversar",
        lambda self, mensagens, ferramentas=None, stream=False: (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    )
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: Config({"theme": "dark", "timeout_verificacao_s": 3})))
    monkeypatch.setattr(
        ClienteNVIDIA, "conversar",
        lambda self, mensagens, ferramentas=None, stream=False: (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    )
    inicio_primeira = {"t": 0.0, "verificacao": 0.0}
    real_health = ClienteNVIDIA.health_check

    def _health_cronometrado(self, timeout=None):
        inicio_primeira["t"] = time.monotonic()
        return real_health(self, timeout=timeout)

    def _conversar_cronometrado(self, mensagens, ferramentas=None, stream=False):
        inicio_primeira["verificacao"] = time.monotonic() - inicio_primeira["t"]
        return (
            {"role": "assistant", "content": "Olá!"},
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        )

    monkeypatch.setattr(ClienteNVIDIA, "health_check", _health_cronometrado)
    monkeypatch.setattr(ClienteNVIDIA, "conversar", _conversar_cronometrado)
    chat.main()
    assert inicio_primeira["verificacao"] <= 3 + 1.0  # timeout_verificacao_s + 1 s
    assert buraco_negro._conns
    assert "● Sem ligação ao modelo" in ui.barra or "● Pesquisa só por texto" in ui.barra
