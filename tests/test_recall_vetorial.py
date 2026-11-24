"""Testes para Recall Vetorial Puro (F8) - busca apenas semântica."""

from pathlib import Path
from typing import Any, List

import numpy as np
import pytest

from mnemo.armazenamento import Armazenamento
from mnemo.indexador import Indexador
from mnemo.memoria import FakeEmbeddings, Recall
from mnemo.permissoes import Permissoes


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    """Cria vault temporário com notas de teste."""
    raiz = tmp_path / "v"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}', encoding="utf-8")
    
    # Nota 1: facto sobre café
    (raiz / "notas" / "a.md").write_text("""---
titulo: Preferência Café
tipo: facto
status: ativo
entidade: João
tags: [bebidas, preferencia]
---
# Preferência Café

João prefere café forte sem açúcar de manhã.
""", encoding="utf-8")
    
    # Nota 2: decisão sobre arquitetura
    (raiz / "notas" / "b.md").write_text("""---
titulo: Decisão Arquitetura
tipo: decisao
status: ativo
entidade: Projeto Alpha
tags: [arquitetura, projeto]
---
# Decisão Arquitetura

Vamos usar microserviços com FastAPI e PostgreSQL.
""", encoding="utf-8")
    
    # Nota 3: observação rascunho
    (raiz / "notas" / "c.md").write_text("""---
titulo: Observação Maria
tipo: observacao
status: rascunho
entidade: Maria
tags: [pessoal]
---
# Observação Maria

Maria gosta de chá verde à tarde.
""", encoding="utf-8")
    
    return raiz


def montar_recall(vault: Path) -> Recall:
    """Cria Recall com FakeEmbeddings e base em memória, roda retain."""
    perms = Permissoes(str(vault))
    indexador = Indexador(perms, caminho_db=":memory:")
    indexador.reindexar_tudo()
    provider = FakeEmbeddings(dim=32)
    from mnemo.memoria import IndiceVetorial, Retain
    from mnemo.armazenamento import Armazenamento
    
    armazenamento = Armazenamento(perms)
    retain = Retain(perms, armazenamento, indexador, provider, provider.modelo, provider.dim)
    retain.retain_vault()  # Cria trechos e embeddings
    
    # Recall usa o mesmo índice vetorial
    indice_vetorial = retain._indice_vetorial
    return Recall(indexador, perms, provider, indice_vetorial)


def test_vetorial_sem_bm25(vault):
    """Busca vetorial pura retorna modo='semantica'."""
    recall = montar_recall(vault)
    
    resultados = recall.recall_vetorial("café", k=5)
    
    assert len(resultados) >= 1
    for r in resultados:
        assert r.modo == "semantica"
    # FakeEmbeddings pode não discriminar perfeitamente; o importante é o modo


def test_vetorial_filtros(vault):
    """Filtros tags/tipos/status/entidade/temporal funcionam no vetorial."""
    recall = montar_recall(vault)
    
    # Filtro por tipo
    resultados = recall.recall_vetorial("arquitetura", k=5, tipos=["decisao"])
    assert len(resultados) == 1
    assert resultados[0].nota_caminho == "b.md"
    
    # Filtro por status
    resultados = recall.recall_vetorial("", k=5, status=["ativo"])
    assert len(resultados) == 2  # a.md e b.md são ativos
    
    # Filtro por entidade
    resultados = recall.recall_vetorial("", k=5, entidade="João")
    assert len(resultados) == 1
    assert resultados[0].nota_caminho == "a.md"
    
    # Filtro por tags
    resultados = recall.recall_vetorial("", k=5, tags=["bebidas"])
    assert len(resultados) == 1
    assert resultados[0].nota_caminho == "a.md"


def test_vetorial_explicar(vault):
    """Parâmetro explicar=True inclui breakdown semântico."""
    recall = montar_recall(vault)
    
    resultados = recall.recall_vetorial("café", k=5, explicar=True)
    
    for r in resultados:
        assert "explicar" in r.origem
        explicar = r.origem["explicar"]
        assert "sem_count" in explicar
        assert "ids_permitidos" in explicar
        assert explicar["sem_count"] >= 1


def test_vetorial_vazio(vault):
    """Sem embeddings retorna vazio (graceful degradation)."""
    # Cria recall SEM rodar retain (sem embeddings)
    perms = Permissoes(str(vault))
    indexador = Indexador(perms, caminho_db=":memory:")
    indexador.reindexar_tudo()
    provider = FakeEmbeddings(dim=32)
    from mnemo.memoria import IndiceVetorial
    indice_vetorial = IndiceVetorial(provider.dim)  # Vazio - sem embeddings
    
    recall = Recall(indexador, perms, provider, indice_vetorial)
    
    resultados = recall.recall_vetorial("café", k=5)
    assert resultados == []  # graceful degradation


def test_vetorial_filtro_temporal(vault):
    """Filtros since/until funcionam."""
    recall = montar_recall(vault)
    
    # Since no futuro - não deve achar nada
    resultados = recall.recall_vetorial("café", k=5, since="2099-01-01")
    assert len(resultados) == 0
    
    # Until no passado - não deve achar nada
    resultados = recall.recall_vetorial("café", k=5, until="2020-01-01")
    assert len(resultados) == 0
    
    # Range amplo - deve achar
    resultados = recall.recall_vetorial("café", k=5, since="2020-01-01", until="2099-01-01")
    assert len(resultados) >= 1


def test_vetorial_filtros_combinados(vault):
    """Múltiplos filtros combinados funcionam juntos."""
    recall = montar_recall(vault)
    
    # Tipo + status + entidade
    resultados = recall.recall_vetorial("", k=5, tipos=["facto"], status=["ativo"], entidade="João")
    assert len(resultados) == 1
    assert resultados[0].nota_caminho == "a.md"
    
    # Filtro que não existe
    resultados = recall.recall_vetorial("", k=5, entidade="Inexistente")
    assert len(resultados) == 0