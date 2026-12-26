"""Testes do provider adaptativo AutoEmbeddings (online <-> offline)."""

import json
import urllib.request

import numpy as np
import pytest

from mnemo.memoria.embeddings import AutoEmbeddings, NvidiaEmbeddings
from mnemo.modelo_nvidia import ErroModeloNVIDIA


def _vetor(dim: int = 512) -> dict:
    return {"data": [{"embedding": [0.01] * dim}], "usage": {"total_tokens": 1}}


def test_dimensions_512_no_corpo_do_pedido(monkeypatch):
    capturado = {}

    class Resposta:
        def read(self) -> bytes:
            return json.dumps(_vetor(512)).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen(pedido, timeout=None):
        capturado["corpo"] = json.loads(pedido.data.decode())
        return Resposta()

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    provider = NvidiaEmbeddings(dimensions=512)
    vecs = provider.embed(["teste"])
    assert vecs.shape == (1, 512)
    assert capturado["corpo"]["dimensions"] == 512


def test_auto_embeddings_online(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 512, dtype=np.float32).reshape(1, 512))
    provider = AutoEmbeddings(dim=512)
    assert provider.online is True
    assert provider.dim == 512
    assert provider.modelo.startswith("nvidia/")
    assert provider.embed(["a"]).shape == (1, 512)


def test_auto_embeddings_degrada_e_recupera(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    estado = {"falha": True}
    transicoes = []

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        if estado["falha"]:
            raise ErroModeloNVIDIA("HTTP Error 400: DEGRADED function cannot be invoked")
        return np.array([0.02] * 512, dtype=np.float32).reshape(1, 512)

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    provider = AutoEmbeddings(dim=512, ao_mudar_estado=lambda ok, motivo: transicoes.append(ok))
    assert provider.online is False
    assert provider.motivo and "DEGRADED" in provider.motivo
    assert provider.embed(["ola"]).shape == (1, 512)
    assert provider.modelo == "local-fake-512"

    estado["falha"] = False
    assert provider.reativar() is True
    assert provider.online is True
    assert provider.modelo.startswith("nvidia/")
    assert transicoes == [True]  # começou offline, só houve transição para online


def test_auto_embeddings_cai_para_local_durante_embed(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    chamadas = {"n": 0}
    avisos = []

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        chamadas["n"] += 1
        if chamadas["n"] <= 2:  # init + 1º embed OK
            return np.array([0.02] * 512, dtype=np.float32).reshape(1, 512)
        raise ErroModeloNVIDIA("DEGRADED")

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    provider = AutoEmbeddings(dim=512, ao_mudar_estado=lambda ok, motivo: avisos.append(ok))
    assert provider.online is True
    assert provider.embed(["a"]).shape == (1, 512)
    assert provider.embed(["b"]).shape == (1, 512)  # fallback local, sem exceção
    assert provider.online is False
    assert avisos == [True, False]


def test_forcar_local_e_reativar(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 512, dtype=np.float32).reshape(1, 512))
    provider = AutoEmbeddings(dim=512)
    provider.forcar_local()
    assert provider.online is False
    assert provider.motivo == "modo local forçado"
    assert provider.embed(["a"]).shape == (1, 512)
    assert provider.reativar() is True


def test_dimensao_inesperada_cai_para_local(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 1024, dtype=np.float32).reshape(1, 1024))
    provider = AutoEmbeddings(dim=512)
    assert provider.online is False
    assert "1024" in (provider.motivo or "")
    assert provider.embed(["a"]).shape == (1, 512)
