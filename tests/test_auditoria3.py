"""Testes de regressão para a terceira auditoria (2026-12-19)."""

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from mnemo.api.app import Servicos, construir_servicos, criar_app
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
        assert client.get(
            "/memoria/tasks", headers={"Authorization": "Bearer errado"}
        ).status_code == 401


def test_sem_token_recusa_cliente_remoto_mas_aceita_local(servicos: Servicos, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MNEMO_API_TOKEN", raising=False)
    monkeypatch.delenv("MNEMO_ALLOW_REMOTE", raising=False)
    with TestClient(criar_app(servicos)) as local:
        assert local.get("/memoria/tasks").status_code == 200
        assert local.get("/health").status_code == 200
    with TestClient(criar_app(servicos), client=("203.0.113.8", 12345)) as remoto:
        assert remoto.get("/health").status_code == 200
        assert remoto.get("/memoria/tasks").status_code == 403


def test_timeout_fora_do_intervalo(servicos: Servicos) -> None:
    """timeout_seg fora de [1, 3600] deve dar 422."""
    with TestClient(criar_app(servicos)) as client:
        for valor in (0, -1, 3601):
            r = client.post(
                "/memoria/agentes/especializados/code_reviewer/executar",
                json={"task_id": f"t{valor}", "agent_id": "code_reviewer",
                      "input": {}, "timeout_seg": valor},
            )
            assert r.status_code == 422


def test_execucao_sincrona_fica_no_historico(servicos: Servicos) -> None:
    """Modo sync=true deve registar a execução no histórico."""
    with TestClient(criar_app(servicos)) as client:
        r = client.post(
            "/memoria/agentes/especializados/code_reviewer/executar?sync=true",
            json={"task_id": "sync-hist", "agent_id": "code_reviewer",
                  "input": {"query": "x"}},
        )
        assert r.status_code == 200
        h = client.get("/memoria/agentes/especializados/code_reviewer/execucoes/sync-hist")
        assert h.status_code == 200
        assert h.json()["status"] in ("completed", "failed")


def test_task_id_duplicado_da_409(servicos: Servicos) -> None:
    """task_id repetido deve ser erro controlado, não exceção SQL."""
    with TestClient(criar_app(servicos)) as client:
        payload = {"task_id": "dup", "agent_id": "code_reviewer", "input": {}}
        assert client.post(
            "/memoria/agentes/especializados/code_reviewer/executar?sync=true", json=payload
        ).status_code == 200
        assert client.post(
            "/memoria/agentes/especializados/code_reviewer/executar?sync=true", json=payload
        ).status_code == 409


def test_task_manager_retencao() -> None:
    """Tarefas ativas sobrevivem; terminadas antigas são removidas."""
    from mnemo.tarefas import TaskManager
    import tempfile
    tm = TaskManager(db_path=str(Path(tempfile.mkdtemp()) / "t.db"), max_historico=2)
    ids = []
    for i in range(5):
        rec = tm.create(tipo="t")
        tm.start(rec.task_id)
        tm.complete(rec.task_id, {"i": i})
        ids.append(rec.task_id)
    ativa = tm.create(tipo="t")
    tm.start(ativa.task_id)
    restantes = {t["task_id"] for t in tm.list()}
    assert ativa.task_id in restantes
    assert sum(1 for t in tm.list() if t["status"] == "completed") <= 2
    tm.shutdown()


def test_listar_tasks_com_limite(servicos: Servicos) -> None:
    """GET /memoria/tasks aceita limite."""
    with TestClient(criar_app(servicos)) as client:
        r = client.get("/memoria/tasks", params={"limite": 1})
        assert r.status_code == 200
        assert len(r.json()["tasks"]) <= 1
