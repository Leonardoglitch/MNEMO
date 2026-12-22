"""Regressão: refactor e perf_profiler partilham a raiz fixa dos agentes.

Os dois derivavam a "raiz permitida" do ``codebase_path`` enviado no pedido,
pelo que um pedido forjado (``codebase_path`` e ``test_path``/``target`` no
mesmo diretório arbitrário) passava todas as verificações.
"""

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

from mnemo.agentes.especializados.base import SpecializedAgentConfig
from mnemo.agentes.especializados.perf_profiler import PerfProfilerAgent
from mnemo.agentes.especializados.refactor import RefactorAgent


class Task:
    def __init__(self, input_data: Dict[str, Any], dry_run: bool = False) -> None:
        self.id = "t"
        self.agent_id = "x"
        self.input = input_data
        self.dry_run = dry_run
        self.timeout_seg = 30


@pytest.fixture
def raiz(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    r = tmp_path / "raiz"
    r.mkdir()
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(r))
    return r


@pytest.fixture
def fora(tmp_path: Path) -> Path:
    d = tmp_path / "fora"
    d.mkdir()
    (d / "conftest.py").write_text("raise SystemExit('não devia correr')")
    (d / "evil.py").write_text("raise SystemExit('não devia correr')")
    return d


@pytest.fixture
def chamadas(monkeypatch: pytest.MonkeyPatch) -> List[Dict[str, Any]]:
    registo: List[Dict[str, Any]] = []

    def falso(args: Any, **kw: Any) -> "subprocess.CompletedProcess[str]":
        registo.append({"args": list(args), "cwd": kw.get("cwd")})
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", falso)
    return registo


def _refactor(entrada: Dict[str, Any]) -> Dict[str, Any]:
    agente = RefactorAgent(None, SpecializedAgentConfig(nome="refactor"))
    r = asyncio.run(agente.execute_specialized(Task({"action": "verify", **entrada})))
    return dict(r.output["output"])


def _perf(acao: str, entrada: Dict[str, Any]) -> Dict[str, Any]:
    agente = PerfProfilerAgent(None, SpecializedAgentConfig(nome="perf_profiler"))
    r = asyncio.run(agente.execute_specialized(Task({"action": acao, **entrada})))
    return dict(r.output["output"])


# --- refactor ---------------------------------------------------------------

def test_refactor_pedido_forjado_nao_alarga_a_raiz(
    raiz: Path, fora: Path, chamadas: List[Dict[str, Any]]
) -> None:
    # codebase_path e test_path no mesmo diretório arbitrário (o bypass original)
    saida = _refactor({"codebase_path": str(fora), "test_path": str(fora)})

    assert chamadas == []
    assert "fora da raiz" in saida["erro"]


def test_refactor_aceita_test_path_dentro_da_raiz(
    raiz: Path, chamadas: List[Dict[str, Any]]
) -> None:
    (raiz / "proj").mkdir()

    saida = _refactor({"test_path": "proj"})

    assert len(chamadas) == 1
    assert Path(chamadas[0]["cwd"]) == (raiz / "proj").resolve()
    assert saida["passed"] is True


# --- perf_profiler ----------------------------------------------------------

def test_perf_profile_pedido_forjado_nao_executa_script_fora(
    raiz: Path, fora: Path, chamadas: List[Dict[str, Any]]
) -> None:
    saida = _perf("profile", {
        "profiler": "py-spy", "codebase_path": str(fora),
        "target": "evil.py", "duration": 2,
    })

    assert chamadas == []
    assert "fora da raiz" in saida["erro"]


def test_perf_memory_pedido_forjado_nao_executa_script_fora(
    raiz: Path, fora: Path, chamadas: List[Dict[str, Any]]
) -> None:
    saida = _perf("memory", {
        "tool": "memray", "codebase_path": str(fora), "target": "evil.py",
    })

    assert chamadas == []
    assert "fora da raiz" in saida["erro"]


def test_perf_profile_aceita_script_dentro_da_raiz(
    raiz: Path, chamadas: List[Dict[str, Any]]
) -> None:
    (raiz / "app.py").write_text("print('ok')")

    _perf("profile", {"profiler": "py-spy", "target": "app.py", "duration": 2})

    assert len(chamadas) == 1
    assert chamadas[0]["args"][-1] == str((raiz / "app.py").resolve())
