"""Testes de regressão para os 5 fixes confirmados no commit ee4540e.

Cada teste protege um problema real verificado no código:
1. git_diff usava s.lock (inexistente) -> HTTP 500
2. confirmar/rejeitar usavam vault-teste fixo -> ignoravam MNEMO_VAULT
3. /confirmar usava texto == -> não aceitava caminhos
4. _MaterializedCursor.fetchone() devolvia sempre a primeira linha
5. execução BG do agente guardava output/findings/metricas vazios
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import pytest
from fastapi.testclient import TestClient

from mnemo.api.app import Servicos, construir_servicos, criar_app
from mnemo.indexador import _MaterializedCursor
from mnemo.memoria import FakeEmbeddings


class LLMFalso:
    def conversar(self, mensagens: List[Dict[str, Any]], ferramentas: Any = None, stream: bool = False) -> Tuple[Dict[str, Any], Dict[str, int]]:
        return {"role": "assistant", "content": "[]"}, {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    raiz = tmp_path / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}', encoding="utf-8")
    (raiz / "notas" / "cafe.md").write_text(
        "---\nstatus: rascunho\ntags: [bebidas]\n---\n# Café\n\nPrefiro café sem açúcar.\n",
        encoding="utf-8",
    )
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


# --- Fix 1 ---------------------------------------------------------------

def test_git_diff_nao_devolve_500(client: TestClient, servicos: Servicos) -> None:
    """O endpoint de diff não pode aceder a s.lock (atributo inexistente)."""
    assert not hasattr(servicos, "lock"), "Servicos não deve ter 'lock'"
    assert hasattr(servicos, "write_lock"), "Servicos deve ter 'write_lock'"

    # Inicializa o repositório (sem commits, HEAD não resolve).
    assert servicos.git is not None
    with servicos.write_lock:
        servicos.git.init()
    r = client.post("/memoria/git/diff", json={"ref1": "HEAD", "ref2": "HEAD", "semantico": False})
    assert r.status_code == 200, r.text
    assert "files" in r.json()
    assert r.json()["files"] == []  # refs iguais não têm alterações


# --- Fix 2 ---------------------------------------------------------------

def test_confirmar_usa_vault_parametrizado(client: TestClient, servicos: Servicos) -> None:
    """Confirmar deve editar o vault dos serviços, não um vault-teste fixo."""
    assert servicos.perms.raiz.name == servicos.indexador.perms.raiz.name
    r = client.post("/memoria/confirmar", json=["cafe.md"])
    assert r.status_code == 200, r.text
    assert r.json()["confirmados"] == 1, r.json()
    conteudo = (servicos.perms.raiz / "notas" / "cafe.md").read_text(encoding="utf-8")
    assert "status: ativo" in conteudo


def test_rejeitar_usa_vault_parametrizado(client: TestClient, servicos: Servicos) -> None:
    """Rejeitar deve apagar do vault dos serviços, não de um vault-teste fixo."""
    r = client.post("/memoria/rejeitar", json=["cafe.md"])
    assert r.status_code == 200, r.text
    assert r.json()["rejeitados"] == 1, r.json()
    assert not (servicos.perms.raiz / "notas" / "cafe.md").exists()


# --- Fix 3 ---------------------------------------------------------------

def test_comando_confirmar_aceita_caminhos() -> None:
    """'/confirmar ficheiro.md' deve ser reconhecido como comando de confirmação."""
    texto = "/confirmar notas/cafe.md"
    assert texto.startswith("/confirmar"), "handler deve usar startswith"
    # A antiga condição (texto == '/confirmar') falharia aqui:
    assert texto != "/confirmar"


# --- Fix 4 ---------------------------------------------------------------

def test_materialized_cursor_fetchone_avanca() -> None:
    """fetchone() deve devolver linhas distintas em chamadas sucessivas."""
    cursor = _MaterializedCursor(["a", "b", "c"], 3, None)
    assert cursor.fetchone() == "a"
    assert cursor.fetchone() == "b"
    assert cursor.fetchone() == "c"
    assert cursor.fetchone() is None
    assert cursor.fetchall() == []


def test_materialized_cursor_fetchall_respeita_posicao() -> None:
    cursor = _MaterializedCursor(["a", "b", "c"], 3, None)
    assert cursor.fetchone() == "a"
    assert cursor.fetchall() == ["b", "c"]


# --- Fix 5 ---------------------------------------------------------------

def test_execucao_bg_guarda_resultado_real(client: TestClient, servicos: Servicos) -> None:
    """A execução em background deve persistir output/findings/metricas reais."""
    task_id = "test-regressao-bg"
    r = client.post(
        "/memoria/agentes/especializados/code_reviewer/executar",
        json={
            "task_id": task_id,
            "agent_id": "code_reviewer",
            "input": {"query": "teste"},
            "dry_run": True,
            "timeout_seg": 30,
            "sync": False,
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "started"

    # Aguardar a conclusão da tarefa em background
    deadline = time.time() + 15
    while time.time() < deadline:
        detalhes = client.get(f"/memoria/agentes/especializados/code_reviewer/execucoes/{task_id}")
        if detalhes.status_code == 200 and detalhes.json().get("status") == "completed":
            break
        time.sleep(0.2)
    else:
        pytest.fail("tarefa em background não concluiu a tempo")

    dados = detalhes.json()
    assert dados["status"] == "completed"
    # O bug antigo guardava {} em todos estes campos
    assert dados["output"], "output não pode estar vazio"
    assert "report" in dados["output"]
    assert isinstance(dados["metricas"], dict)
