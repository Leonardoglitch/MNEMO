"""Testes de retries visíveis e cancelamento imediato com Ctrl+C (Tarefa 3)."""

import time
import urllib.error

import pytest

from mnemo.modelo_nvidia import ClienteNVIDIA, ErroModeloNVIDIA
from mnemo.memoria.embeddings import NvidiaEmbeddings


def test_cliente_chama_ao_repetir_antes_de_dormir(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    vistos = []
    tentativas = {"n": 0}

    def urlopen(pedido, timeout=None):
        tentativas["n"] += 1
        raise urllib.error.URLError("sem rede")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    cliente = ClienteNVIDIA(
        max_retries=3,
        base_delay=0.05,
        fallback_models=[],
        ao_repetir=lambda n, m, e: vistos.append((n, m)),
    )
    with pytest.raises(ErroModeloNVIDIA):
        cliente.conversar([{"role": "user", "content": "oi"}])
    assert (1, 3) in vistos and (2, 3) in vistos


def test_ctrl_c_cancela_backoff_imediatamente(monkeypatch):
    import urllib.request

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda pedido, timeout=None: (_ for _ in ()).throw(urllib.error.URLError("sem rede")),
    )
    cliente = ClienteNVIDIA(max_retries=3, base_delay=10.0, fallback_models=[], ao_repetir=lambda *a: None)
    inicio = time.monotonic()
    # Simula Ctrl+C no callback do primeiro retry
    def _interrompe(n, m, espera):
        raise KeyboardInterrupt

    cliente.ao_repetir = _interrompe
    with pytest.raises(KeyboardInterrupt):
        cliente.conversar([{"role": "user", "content": "oi"}])
    assert time.monotonic() - inicio < 1.0


def test_embeddings_chama_ao_repetir(monkeypatch):
    import urllib.request
    import json

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    vistos = []

    def urlopen(pedido, timeout=None):
        raise urllib.error.URLError("sem rede")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    emb = NvidiaEmbeddings(max_retries=2, base_delay=0.05, ao_repetir=lambda n, m, e: vistos.append((n, m)))
    with pytest.raises(ErroModeloNVIDIA):
        emb.embed(["teste"])
    assert vistos == [(1, 2)]
