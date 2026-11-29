"""Testes para Timeline de Memórias (F9)."""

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
    
    # Nota 1: facto antigo
    (raiz / "notas" / "a.md").write_text("""---
titulo: Reunião Projeto Alpha
tipo: facto
status: ativo
entidade: Projeto Alpha
tags: [projeto, reuniao]
---
# Reunião Projeto Alpha

Decidimos usar Python 3.11 para o projeto.
""", encoding="utf-8")
    
    # Nota 2: decisão
    (raiz / "notas" / "b.md").write_text("""---
titulo: Decisão Arquitetura
tipo: decisao
status: ativo
entidade: Arquitetura
tags: [arquitetura, decisao]
---
# Decisão Arquitetura

Vamos usar microserviços com FastAPI.
""", encoding="utf-8")
    
    # Nota 3: observação rascunho
    (raiz / "notas" / "c.md").write_text("""---
titulo: Observação João
tipo: observacao
status: rascunho
entidade: João
tags: [pessoal]
---
# Observação João

João prefere café forte de manhã.
""", encoding="utf-8")
    
    # Nota 4: preferência
    (raiz / "notas" / "d.md").write_text("""---
titulo: Preferência Maria
tipo: preferencia
status: ativo
entidade: Maria
tags: [pessoal]
---
# Preferência Maria

Maria gosta de chá verde.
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


def test_timeline_day(vault):
    """Agrupa por dia corretamente."""
    recall = montar_recall(vault)
    
    resultado = recall.timeline(granularidade="day")
    
    assert resultado["granularidade"] == "day"
    assert "periodo" in resultado
    assert "buckets" in resultado
    assert len(resultado["buckets"]) >= 1
    
    # Verifica estrutura do bucket
    bucket = resultado["buckets"][0]
    assert "periodo" in bucket
    assert "inicio" in bucket
    assert "fim" in bucket
    assert "total_notas" in bucket
    assert "tipos" in bucket
    assert "entidades_principais" in bucket
    assert "topicos" in bucket


def test_timeline_week_month(vault):
    """Granularidades week e month funcionam."""
    recall = montar_recall(vault)
    
    # Week
    resultado_week = recall.timeline(granularidade="week")
    assert resultado_week["granularidade"] == "week"
    assert len(resultado_week["buckets"]) >= 1
    
    # Month
    resultado_month = recall.timeline(granularidade="month")
    assert resultado_month["granularidade"] == "month"
    assert len(resultado_month["buckets"]) >= 1


def test_timeline_filtros(vault):
    """Filtros since/until/entidade/tipo funcionam."""
    recall = montar_recall(vault)
    
    # Filtro por tipo
    resultado = recall.timeline(granularidade="day", tipo="facto")
    assert len(resultado["buckets"]) >= 1
    for bucket in resultado["buckets"]:
        # Deve só ter factos
        assert all("facto" in bucket["tipos"] for bucket in resultado["buckets"] if bucket["tipos"])
    
    # Filtro por entidade
    resultado = recall.timeline(granularidade="day", entidade="João")
    assert len(resultado["buckets"]) >= 1
    for bucket in resultado["buckets"]:
        assert "João" in bucket["entidades_principais"]
    
    # Filtro por since/until (futuro - não deve achar nada)
    resultado = recall.timeline(granularidade="day", since="2099-01-01")
    assert len(resultado["buckets"]) == 0
    
    # Until passado - não deve achar
    resultado = recall.timeline(granularidade="day", until="2020-01-01")
    assert len(resultado["buckets"]) == 0


def test_timeline_topicos(vault):
    """Tópicos principais extraídos corretamente."""
    recall = montar_recall(vault)
    
    resultado = recall.timeline(granularidade="day", top_k_topicos=3)
    
    for bucket in resultado["buckets"]:
        assert "topicos" in bucket
        assert isinstance(bucket["topicos"], list)
        for topico in bucket["topicos"]:
            assert "termo" in topico
            assert "freq" in topico
            assert isinstance(topico["freq"], int)
            assert topico["freq"] > 0


def test_timeline_vazio(vault):
    """Período sem dados retorna buckets vazios."""
    recall = montar_recall(vault)
    
    # Período futuro
    resultado = recall.timeline(granularidade="day", since="2099-01-01")
    assert resultado["buckets"] == []
    
    # Período passado
    resultado = recall.timeline(granularidade="day", until="2020-01-01")
    assert resultado["buckets"] == []


def test_timeline_granularidade_invalida(vault):
    """Granularidade inválida levanta erro."""
    recall = montar_recall(vault)
    
    with pytest.raises(ValueError, match="Granularidade inválida"):
        recall.timeline(granularidade="invalid")


def test_timeline_filtros_combinados(vault):
    """Múltiplos filtros combinados funcionam."""
    recall = montar_recall(vault)
    
    # Tipo + entidade
    resultado = recall.timeline(granularidade="day", tipo="facto", entidade="Projeto Alpha")
    assert len(resultado["buckets"]) >= 1
    
    # Filtro que não existe
    resultado = recall.timeline(granularidade="day", entidade="Inexistente")
    assert resultado["buckets"] == []