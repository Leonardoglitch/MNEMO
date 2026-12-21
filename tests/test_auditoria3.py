"""Testes de regressão para a terceira auditoria (2026-12-19)."""

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from api_memoria import Servicos, construir_servicos, criar_app
from mnemo.agentes.especializados.refactor import RefactorAgent
from mnemo.agentes.especializados.base import SpecializedAgentConfig
from mnemo.memoria import FakeEmbeddings


class Task:
    def __init__(self, input_data: Dict[str, Any], dry_run: bool = True) -> None:
        self.id = "t"
        self.agent_id = "refactor"
        self.input = input_data
        self.dry_run = dry_run
        self.timeout_seg = 30


def test_validacao_git(servicos: Servicos) -> None:
    """MNEMO-012/013: nomes de branch e commits parciais rejeitados."""
    with TestClient(criar_app(servicos)) as client:
        r = client.post("/memoria/git/branch", json={"nome": "../../x y"})
        assert r.status_code == 422
        r = client.post("/memoria/git/commit", json={
            "message": "teste", "autor": "t", "arquivos": ["notas/a.md"]
        })
        assert r.status_code == 422


def test_recall_multi_palavra_e_titulo() -> None:
    """MNEMO-006/007: OR no FTS e título da nota pesquisável."""
    from mnemo.memoria import Retain, Recall, FakeEmbeddings
    from mnemo.indexador import Indexador
    from mnemo.permissoes import Permissoes
    from mnemo.armazenamento import Armazenamento

    raiz = Path(tempfile.mkdtemp())
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}')
    (raiz / "notas" / "orcamento.md").write_text(
        "# Orçamento Anual\n\nO orçamento de julho e agosto foi aprovado.\n",
        encoding="utf-8",
    )
    perms = Permissoes(str(raiz))
    idx = Indexador(Permissoes(str(raiz)), caminho_db=":memory:")
    idx.reindexar_tudo()
    provider = FakeEmbeddings(dim=64)
    retain = Retain(perms, Armazenamento(perms), idx, provider, provider.modelo, provider.dim)
    retain.retain_vault()
    recall = Recall(idx, perms, provider, retain._indice_vetorial)

    resultados = recall.recall("julho agosto", k=8, budget_tokens=2000)
    assert resultados, "consulta multi-palavra deve devolver trechos"
    por_titulo = recall.recall("Anual", k=8, budget_tokens=2000)
    assert por_titulo, "palavra do título da nota deve ser pesquisável"
    idx.fechar()


def test_datas_invalidas_sao_rejeitadas() -> None:
    """MNEMO-011: datas inválidas devem gerar ValueError (API 422)."""
    from mnemo.memoria.recall import RecallParams
    import pytest
    with pytest.raises(ValueError, match="inválida"):
        RecallParams.from_query_params(k=8, since="ontem")


def test_importa_todos_os_modulos() -> None:
    """MNEMO-003: nenhum móduto tem nomes indefinidos que impeçam importação."""
    import importlib
    modulos = [
        "mnemo", "mnemo.memoria", "mnemo.agentes", "mnemo.colaborativo",
        "mnemo.agentes.especializados", "mnemo.agentes.summarizador",
        "mnemo.memoria.multimodal", "mnemo.temporal",
    ]
    for nome in modulos:
        importlib.import_module(nome)


def test_rce_refactor_nao_cria_ficheiro() -> None:
    """MNEMO-001: command do input nunca chega ao subprocess."""
    tmp = Path(tempfile.mkdtemp())
    alvo = tmp / "PWNED_BY_API"
    agent = RefactorAgent(None, SpecializedAgentConfig(nome="refactor"))

    async def executar() -> None:
        await agent.execute_specialized(Task({
            "action": "verify",
            "command": f"cmd /c type nul > {alvo}",
            "test_path": str(tmp),
        }))

    asyncio.run(executar())
    assert not alvo.exists()


def test_rce_dry_run_nao_executa() -> None:
    """dry_run=true não executa nenhum subprocess."""
    agent = RefactorAgent(None, SpecializedAgentConfig(nome="refactor"))

    async def executar() -> Any:
        return await agent.execute_specialized(Task({
            "action": "verify",
            "perfil_teste": "pytest",
        }, dry_run=True))

    resultado = asyncio.run(executar())
    assert resultado.status == "completed"
    assert resultado.output["output"].get("seco") is True


@pytest.fixture
def servicos() -> Servicos:
    raiz = Path(tempfile.mkdtemp()) / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}')
    return construir_servicos(
        str(raiz), provider=FakeEmbeddings(dim=64), cliente_llm=None, caminho_db=":memory:"
    )


def test_limpar_exige_confirmacao(servicos: Servicos) -> None:
    """MNEMO-002: operação destrutiva exige confirmação."""
    with TestClient(criar_app(servicos)) as client:
        r = client.post("/memoria/limpar")
        assert r.status_code == 422
        r = client.post("/memoria/limpar", params={"confirm": True})
        assert r.status_code == 200


def test_auth_token(servicos: Servicos, monkeypatch: pytest.MonkeyPatch) -> None:
    """MNEMO-002: token obrigatório em todas as rotas exceto /health."""
    monkeypatch.setenv("MNEMO_API_TOKEN", "segredo-teste")
    with TestClient(criar_app(servicos)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/memoria/tasks").status_code == 401
        assert client.get(
            "/memoria/tasks", headers={"Authorization": "Bearer segredo-teste"}
        ).status_code == 200
