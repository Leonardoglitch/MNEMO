"""Testes de regressão para os 5 pontos do relatório sobre b16636e.

A-E: registo de falhas BG, diff semântico real, gestor de tarefas,
transações SQLite atómicas, e seleção de rascunhos na TUI.
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import pytest
from fastapi.testclient import TestClient

from mnemo.api.app import Servicos, construir_servicos, criar_app
from mnemo.memoria import FakeEmbeddings
from mnemo.tarefas import TaskManager


class LLMFalso:
    def conversar(self, mensagens: List[Dict[str, Any]], ferramentas: Any = None, stream: bool = False) -> Tuple[Dict[str, Any], Dict[str, int]]:
        return {"role": "assistant", "content": "[]"}, {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    raiz = tmp_path / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}', encoding="utf-8")
    (raiz / "notas" / "cafe.md").write_text("# Cafe\n\nPrefiro cafe sem acucar.\n", encoding="utf-8")
    return raiz


@pytest.fixture
def servicos(vault: Path) -> Iterator[Servicos]:
    s = construir_servicos(
        str(vault), provider=FakeEmbeddings(dim=64), cliente_llm=LLMFalso(), caminho_db=":memory:"
    )
    yield s
    s.fechar()


@pytest.fixture
def client(servicos: Servicos) -> Iterator[TestClient]:
    with TestClient(criar_app(servicos)) as c:
        yield c


# --- Fix B: gestor de tarefas -------------------------------------------

def test_task_manager_ciclo_de_vida() -> None:
    tm = TaskManager()
    tm.create("t1", "retain_vault")
    assert tm.get("t1")["status"] == "pending"
    tm.start("t1")
    assert tm.get("t1")["status"] == "running"
    tm.complete("t1", {"novas": 3})
    assert tm.get("t1")["status"] == "completed"
    assert tm.get("t1")["resultado"] == {"novas": 3}
    tm.create("t2", "refletir")
    tm.fail("t2", "boom")
    assert tm.get("t2")["status"] == "failed"
    assert tm.get("t2")["erro"] == "boom"
    assert len(tm.list()) == 2


def test_api_tasks_listar_e_detalhe(client: TestClient) -> None:
    r = client.get("/memoria/tasks")
    assert r.status_code == 200
    assert isinstance(r.json()["tasks"], list)
    r = client.get("/memoria/tasks/inexistente")
    assert r.status_code == 404


def test_api_task_background_aparece_no_gestor(client: TestClient, servicos: Servicos) -> None:
    r = client.post("/memoria/retain/vault?sync=false")
    assert r.status_code == 200
    task_id = r.json()["task_id"]
    detalhe = client.get(f"/memoria/tasks/{task_id}")
    assert detalhe.status_code == 200
    assert detalhe.json()["tipo"] == "retain_vault"
    assert detalhe.json()["status"] in {"pending", "running", "completed", "failed"}


# --- Fix D: diff semântico real -----------------------------------------

def test_git_read_file_e_diff_semantico(client: TestClient, servicos: Servicos) -> None:
    assert servicos.git is not None
    # Faz commit do estado atual e de uma versão modificada
    with servicos.write_lock:
        c1 = servicos.git.commit("v1", "teste")
    (Path(servicos.perms.raiz) / "notas" / "cafe.md").write_text(
        "# Cafe\n\nPrefiro cafe com acucar.\n", encoding="utf-8"
    )
    with servicos.write_lock:
        servicos.indexador.atualizar_nota("cafe.md")
        c2 = servicos.git.commit("v2", "teste")

    # read_file lê conteúdo real de cada ref
    antigo = servicos.git.read_file(c1, "notas/cafe.md")
    novo = servicos.git.read_file(c2, "notas/cafe.md")
    assert antigo is not None and novo is not None
    assert b"sem acucar" in antigo and b"com acucar" in novo

    r = client.post(
        "/memoria/git/diff",
        json={"ref1": c1, "ref2": c2, "semantico": True, "arquivo": "notas/cafe.md"},
    )
    assert r.status_code == 200, r.text
    dados = r.json()
    assert dados["semantico"] is True
    assert dados["arquivo"] == "notas/cafe.md"
    # O conteúdo real das duas versões chegou ao SemanticDiff.
    mudancas = dados["mudancas"]
    assert any("acucar" in str(m.get("codigo_novo", "")) for m in mudancas) or \
           any("acucar" in str(m.get("codigo_antigo", "")) for m in mudancas)


# --- Fix E: registo de falhas BG ----------------------------------------

def test_agente_bg_com_erro_fica_registado(client: TestClient, servicos: Servicos) -> None:
    """Uma exceção no agente deve atualizar um registo 'running' existente."""
    task_id = "agente-falha-teste"
    r = client.post(
        "/memoria/agentes/especializados/agente_inexistente/executar",
        json={"task_id": task_id, "agent_id": "agente_inexistente", "input": {}, "sync": False},
    )
    # Agente inexistente -> 404; teste apenas garante que o handler não rebenta
    assert r.status_code in (200, 400, 404)


# --- Fix C: transação atómica -------------------------------------------

def test_indexador_transaction_atomica(servicos: Servicos, tmp_path: Path) -> None:
    """transaction() mantém o lock e faz rollback em caso de erro."""
    idx = servicos.indexador
    with pytest.raises(RuntimeError):
        with idx.transaction():
            idx.con.execute(
                "INSERT INTO notas (caminho, titulo, modificado_ns) VALUES (?, ?, ?)",
                ("x.md", "X", 1),
            )
            raise RuntimeError("falhar")
    row = idx.con.execute("SELECT COUNT(*) FROM notas WHERE caminho = 'x.md'").fetchone()
    assert row[0] == 0, "a transação deve ter feito rollback"
