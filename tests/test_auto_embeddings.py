"""Testes do provider adaptativo AutoEmbeddings (online <-> offline)."""

import json
import urllib.request

import numpy as np
import pytest

from mnemo.memoria.embeddings import AutoEmbeddings, EmbeddingsIndisponiveis, NvidiaEmbeddings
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
    monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048))
    provider = AutoEmbeddings(dim=512)
    assert provider.online is True
    assert provider.dim == 2048  # dimensão natural do modelo NVIDIA
    assert provider.modelo.startswith("nvidia/")
    assert provider.embed(["a"]).shape == (1, 2048)


def test_auto_embeddings_degrada_e_recupera(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    estado = {"falha": True}
    transicoes = []

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        if estado["falha"]:
            raise ErroModeloNVIDIA("HTTP Error 400: DEGRADED function cannot be invoked")
        return np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048)

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    provider = AutoEmbeddings(dim=512, ao_mudar_estado=lambda ok, motivo: transicoes.append(ok))
    assert provider.online is False
    assert provider.motivo and "DEGRADED" in provider.motivo
    assert provider.dim == 512
    with pytest.raises(EmbeddingsIndisponiveis):
        provider.embed(["ola"])
    assert provider.modelo == "local-fake-512"

    estado["falha"] = False
    assert provider.reativar() is True
    assert provider.online is True
    assert provider.dim == 2048
    assert provider.modelo.startswith("nvidia/")
    assert transicoes == [True]  # começou offline, só houve transição para online


def test_auto_embeddings_cai_para_local_durante_embed(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    chamadas = {"n": 0}
    avisos = []

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        chamadas["n"] += 1
        if chamadas["n"] <= 2:  # init + 1º embed OK
            return np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048)
        raise ErroModeloNVIDIA("DEGRADED")

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    provider = AutoEmbeddings(dim=512, ao_mudar_estado=lambda ok, motivo: avisos.append(ok))
    assert provider.online is True
    assert provider.embed(["a"]).shape == (1, 2048)
    with pytest.raises(EmbeddingsIndisponiveis):
        provider.embed(["b"])  # sem vetores falsos
    assert provider.online is False
    assert avisos == [True, False]


def test_forcar_local_nao_reativa_mesmo_com_api_disponivel(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    chamadas = {"n": 0}

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        chamadas["n"] += 1
        return np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048)

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    provider = AutoEmbeddings(dim=512)
    assert provider.dim == 2048
    provider.forcar_local()
    assert provider.online is False
    assert provider.forcado_local is True
    assert provider.motivo == "modo local forçado"
    assert provider.dim == 512
    with pytest.raises(EmbeddingsIndisponiveis):
        provider.embed(["a"])
    assert provider.tentar_reconexao() is False
    assert chamadas["n"] == 1  # apenas a chamada inicial, antes de forcar_local
    # /online pode reativar explicitamente
    assert provider.reativar() is True
    assert provider.online is True


def test_mudanca_dimensao_nvidia_notifica_config(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
    dim = {"valor": 2048}

    def embed_nvidia(self, textos, input_type="passage", dimensions=None):
        return np.array([0.02] * dim["valor"], dtype=np.float32).reshape(1, dim["valor"])

    monkeypatch.setattr(NvidiaEmbeddings, "embed", embed_nvidia)
    mudancas = []
    provider = AutoEmbeddings(dim=512)
    provider._ao_mudar_config = lambda modelo, d: mudancas.append((modelo, d))
    assert provider.dim == 2048

    dim["valor"] = 1024
    assert provider.embed(["a"]).shape == (1, 1024)
    assert provider.dim == 1024
    assert mudancas[-1] == (provider.modelo, 1024)


def test_construir_memoria_com_indice_nvidia_2048_e_fallback_local(monkeypatch, tmp_path):
    """Cenário real: índice NVIDIA/2048 existente + queda para local-fake-512/512."""
    import mnemo.cli.app as chat
    from mnemo.config import Config
    from mnemo import FerramentasVault
    from mnemo.memoria import definir_modelo_emb, verificar_modelo_emb

    (tmp_path / "notas" / "projetos").mkdir(parents=True)
    (tmp_path / ".vault").mkdir()
    (tmp_path / ".vault" / "config.json").write_text(
        '{"versao": 1, "todas_as_pastas": false, "pastas_permitidas": ["projetos"]}',
        encoding="utf-8",
    )
    with FerramentasVault(tmp_path) as vault:
        definir_modelo_emb(vault.indexador.con, "nvidia/nemotron-3.5-embed-1b", 2048)
        vault.indexador.con.execute(
            "INSERT OR REPLACE INTO vetores (hash, modelo, dim, vetor) VALUES (?, ?, ?, ?)",
            ("abc", "nvidia/nemotron-3.5-embed-1b", 2048, np.zeros(2048, dtype=np.float32).tobytes()),
        )
        vault.indexador.con.commit()

        # Provider que nasce offline (DEGRADED)
        monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-teste-falso")
        monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: (_ for _ in ()).throw(ErroModeloNVIDIA("DEGRADED")))
        provider = chat.inicializar_embeddings(Config({"dim_embeddings": 512}))
        indice, retain, recall, reflect = chat.construir_memoria(vault, Config(), provider)

        assert provider.modelo == "local-fake-512"
        assert provider.dim == 512
        assert verificar_modelo_emb(vault.indexador.con, "local-fake-512", 512)
        assert retain.modelo_emb == "local-fake-512"

        # Volta a online: vetores NVIDIA originais intactos e meta reatualizado
        monkeypatch.setattr(NvidiaEmbeddings, "embed", lambda self, textos, input_type="passage", dimensions=None: np.array([0.02] * 2048, dtype=np.float32).reshape(1, 2048))
        assert provider.reativar() is True
        indice2, retain2, recall2, reflect2 = chat.construir_memoria(vault, Config(), provider)
        assert verificar_modelo_emb(vault.indexador.con, "nvidia/nemotron-3.5-embed-1b", 2048)
        assert retain2.modelo_emb == "nvidia/nemotron-3.5-embed-1b"
        rows = vault.indexador.con.execute("SELECT hash FROM vetores WHERE modelo = ? AND dim = ?", ("nvidia/nemotron-3.5-embed-1b", 2048)).fetchall()
        assert rows == [("abc",)]
