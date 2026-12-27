"""Testes de protecção contra dimensões incompatíveis de embeddings (Tarefa 0.2)."""

import json

import numpy as np

from mnemo import FerramentasVault
from mnemo.memoria import FakeEmbeddings, Retain, Recall, IndiceVetorial
from mnemo.memoria.esquema import definir_modelo_emb


class ProviderIncompativel:
    """Devolve vetores de 512 mesmo quando o índice pede 2048."""

    def __init__(self, dim=512):
        self._local = FakeEmbeddings(dim=dim)
        self._modelo = "local-fake-512"

    @property
    def modelo(self):
        return self._modelo

    @property
    def dim(self):
        return 512

    def embed(self, textos, input_type="passage", dimensions=None):
        return self._local.embed(textos, input_type=input_type, dimensions=dimensions)


def _vault(tmp_path):
    (tmp_path / "notas" / "projetos").mkdir(parents=True)
    (tmp_path / ".vault").mkdir()
    (tmp_path / ".vault" / "config.json").write_text(
        json.dumps({"versao": 1, "todas_as_pastas": False, "pastas_permitidas": ["projetos"]}),
        encoding="utf-8",
    )
    (tmp_path / "notas" / "projetos" / "a.md").write_text("# A\n\nConteúdo de teste.\n", encoding="utf-8")
    return tmp_path


def test_retain_nao_grava_vetores_de_dimensao_errada(tmp_path):
    _vault(tmp_path)
    with FerramentasVault(tmp_path) as vault:
        modelo = "nvidia/nemotron-3.5-embed-1b"
        definir_modelo_emb(vault.indexador.con, modelo, 2048)
        provider = ProviderIncompativel()
        retain = Retain(
            vault.armazenamento.perms,
            vault.armazenamento,
            vault.indexador,
            provider,
            modelo,
            2048,
        )
        # O provider devolve 512 mas o índice é 2048: não gravar nada, não fechar
        retain.retain_vault()
        rows = vault.indexador.con.execute("SELECT COUNT(*) FROM vetores").fetchone()[0]
        assert rows == 0


def test_retain_recupera_vetores_corrompidos_no_arranque(tmp_path):
    _vault(tmp_path)
    with FerramentasVault(tmp_path) as vault:
        modelo = "nvidia/nemotron-3.5-embed-1b"
        definir_modelo_emb(vault.indexador.con, modelo, 2048)
        vault.indexador.con.execute(
            "INSERT INTO vetores (hash, modelo, dim, vetor) VALUES (?, ?, ?, ?)",
            ("corrompido", modelo, 2048, np.zeros(512, dtype=np.float32).tobytes()),
        )
        vault.indexador.con.commit()
        provider = FakeEmbeddings(dim=2048)
        retain = Retain(
            vault.armazenamento.perms,
            vault.armazenamento,
            vault.indexador,
            provider,
            modelo,
            2048,
        )
        rows = vault.indexador.con.execute("SELECT COUNT(*) FROM vetores").fetchone()[0]
        assert rows == 0  # vetor corrompido apagado, arranque seguinte OK


def test_recall_com_dimensao_incompativel_usa_so_fts5(tmp_path):
    _vault(tmp_path)
    with FerramentasVault(tmp_path) as vault:
        modelo = "nvidia/nemotron-3.5-embed-1b"
        definir_modelo_emb(vault.indexador.con, modelo, 2048)
        vault.indexador.reindexar_tudo()
        provider = ProviderIncompativel()  # 512
        recall = Recall(
            vault.indexador,
            vault.armazenamento.perms,
            provider,
            IndiceVetorial(2048),
        )
        # Não deve lançar ValueError; usa só FTS5
        resultados = recall.recall("Conteúdo", k=5, budget_tokens=2000)
        assert isinstance(resultados, list)
