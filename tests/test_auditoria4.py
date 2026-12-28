"""Regressão: auditoria de 2026-12-23 (pontos REAIS confirmados)."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, Tuple

import pytest
from fastapi.testclient import TestClient

from mnemo.api.app import construir_servicos, criar_app
from mnemo.memoria import FakeEmbeddings
from mnemo.temporal import TimeTravel
import mnemo.temporal.test_profiles as bp


@pytest.fixture
def cliente(tmp_path: Path) -> Iterator[Tuple[TestClient, Path]]:
    raiz = tmp_path / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}')
    servicos = construir_servicos(str(raiz), provider=FakeEmbeddings(dim=64), cliente_llm=None)
    with TestClient(criar_app(servicos), raise_server_exceptions=False) as c:
        assert c.post("/memoria/git/init", json={}).status_code == 200
        yield c, raiz


# --- 1. task_id UNIQUE -------------------------------------------------------

def test_task_id_unico_na_bd(cliente: Tuple[TestClient, Path]) -> None:
    c, _ = cliente
    con = c.app.state.servicos.git._get_connection()  # type: ignore[attr-defined]
    con.execute(
        """INSERT INTO agente_especializado_execucoes
           (agente_id, task_id, input, output, findings, metricas, status)
           VALUES ('code_reviewer', 'dup-1', '{}', '{}', '[]', '{}', 'running')"""
    )
    con.commit()
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            """INSERT INTO agente_especializado_execucoes
               (agente_id, task_id, input, output, findings, metricas, status)
               VALUES ('security_analyst', 'dup-1', '{}', '{}', '[]', '{}', 'running')"""
        )
    con.rollback()
    linhas = con.execute(
        "SELECT agente_id FROM agente_especializado_execucoes WHERE task_id='dup-1'"
    ).fetchall()
    assert [r[0] for r in linhas] == ["code_reviewer"]


def test_migracao_remove_duplicados_e_cria_indice(tmp_path: Path) -> None:
    from mnemo.temporal import GitLikeStore
    raiz = tmp_path / "vault"
    (raiz / "notas").mkdir(parents=True)
    (raiz / ".vault").mkdir()
    (raiz / ".vault" / "config.json").write_text('{"todas_as_pastas": true}')
    # Simula BD antiga: tabela sem UNIQUE e sem índice único, com duplicados
    db = raiz / ".gitlike" / "gitlike.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute("""
        CREATE TABLE agente_especializado_execucoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agente_id TEXT NOT NULL, task_id TEXT NOT NULL,
            input JSON NOT NULL, output JSON, findings JSON, metricas JSON,
            status TEXT NOT NULL, erro TEXT, tempo_ms INTEGER, dry_run BOOLEAN DEFAULT 1,
            criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP, concluido_em TIMESTAMP
        )
    """)
    for i in range(2):
        con.execute(
            """INSERT INTO agente_especializado_execucoes
               (agente_id, task_id, input, output, findings, metricas, status)
               VALUES ('code_reviewer', 'antigo', '{}', '{}', '[]', '{}', 'running')"""
        )
    con.commit()
    con.close()

    store2 = GitLikeStore(raiz)
    con2 = store2._get_connection()
    linhas = con2.execute(
        "SELECT status FROM agente_especializado_execucoes WHERE task_id = 'antigo'"
    ).fetchall()
    assert len(linhas) == 1
    with pytest.raises(sqlite3.IntegrityError):
        con2.execute(
            """INSERT INTO agente_especializado_execucoes
               (agente_id, task_id, input, output, findings, metricas, status)
               VALUES ('code_reviewer', 'antigo', '{}', '{}', '[]', '{}', 'running')"""
        )
    con2.rollback()


# --- 2. Whitelist de ambiente no bisect --------------------------------------

def test_bisect_nao_vaza_credenciais(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "segredo-nvidia")
    monkeypatch.setenv("MNEMO_API_TOKEN", "segredo-token")
    registos: list[Dict[str, Any]] = []

    def falso(args: Any, **kw: Any) -> "subprocess.CompletedProcess[str]":
        registos.append(kw["env"])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", falso)
    assert bp.executar_perfil("sempre_bom", "abc123", tmp_path, 5) == 0
    assert len(registos) == 1
    env = registos[0]
    assert "NVIDIA_API_KEY" not in env
    assert "MNEMO_API_TOKEN" not in env
    assert env["MNEMO_COMMIT"] == "abc123"
    assert env["MNEMO_VAULT"] == str(tmp_path)
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"


# --- 3. Teto no timeout do bisect --------------------------------------------

@pytest.mark.parametrize("valor", [0, 0.05, 301, 1e9])
def test_bisect_timeout_fora_do_limite(cliente: Tuple[TestClient, Path], valor: float) -> None:
    c, _ = cliente
    r = c.post(
        "/memoria/git/bisect",
        json={"inicio": "HEAD", "fim": "HEAD", "teste_id": "sempre_bom", "timeout": valor},
    )
    assert r.status_code == 422


def test_timetravel_bisect_rejeita_timeout_invalido(cliente: Tuple[TestClient, Path]) -> None:
    tt = TimeTravel(cliente[0].app.state.servicos.git)  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="timeout"):
        tt.bisect("HEAD", "HEAD", "sempre_bom", timeout=1e9)
