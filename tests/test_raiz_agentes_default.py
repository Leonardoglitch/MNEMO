"""A raiz por omissão dos agentes não depende de onde a API foi arrancada.

Antes, sem ``MNEMO_AGENT_ROOT`` a raiz era ``Path.cwd()``: uma API arrancada a
partir da pasta do utilizador (por exemplo ``C:\\Users\\leona``) permitia
executar qualquer ``conftest.py`` dessa árvore inteira.
"""

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

import mnemo.agentes.test_profiles as perfis
from mnemo.agentes.especializados.base import SpecializedAgentConfig
from mnemo.agentes.especializados.refactor import RefactorAgent
from mnemo.agentes.especializados.test_generator import TestGeneratorAgent
from mnemo.agentes.test_profiles import raiz_agentes

REPO = Path(__file__).resolve().parents[1]


class Task:
    def __init__(self, input_data: Dict[str, Any]) -> None:
        self.id = "t"
        self.agent_id = "x"
        self.input = input_data
        self.dry_run = False
        self.timeout_seg = 30


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pasta de utilizador simulada, ex.: C:\\Users\\leona."""
    h = tmp_path / "Users" / "leona"
    h.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("MNEMO_AGENT_ROOT", raising=False)
    return h


@pytest.fixture
def chamadas(monkeypatch: pytest.MonkeyPatch) -> List[Any]:
    registo: List[Any] = []

    def falso(args: Any, **kw: Any) -> "subprocess.CompletedProcess[str]":
        registo.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", falso)
    return registo


# --- default -----------------------------------------------------------------

def test_default_e_a_raiz_do_projeto_e_ignora_o_cwd(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(home)  # API arrancada a partir da pasta do utilizador

    assert raiz_agentes() == REPO
    assert raiz_agentes() != home


def test_sem_checkout_exige_raiz_explicita(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(perfis, "_raiz_projeto", lambda: None)

    with pytest.raises(ValueError, match="MNEMO_AGENT_ROOT"):
        raiz_agentes()

    projeto = home / "projeto"
    projeto.mkdir()
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(projeto))
    assert raiz_agentes() == projeto.resolve()


# --- raízes demasiado largas -------------------------------------------------

def test_recusa_pasta_do_utilizador(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(home))

    with pytest.raises(ValueError, match="demasiado larga"):
        raiz_agentes()


def test_recusa_ancestrais_da_home_e_raiz_do_disco(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for largo in (home.parent, Path(home.anchor)):
        monkeypatch.setenv("MNEMO_AGENT_ROOT", str(largo))
        with pytest.raises(ValueError, match="demasiado larga"):
            raiz_agentes()


def test_aceita_subpasta_da_home(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projeto = home / "meu-projeto"
    projeto.mkdir()
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(projeto))

    assert raiz_agentes() == projeto.resolve()


# --- os agentes falham de forma controlada -----------------------------------

def test_agentes_devolvem_erro_se_a_raiz_for_demasiado_larga(
    home: Path, monkeypatch: pytest.MonkeyPatch, chamadas: List[Any]
) -> None:
    (home / "conftest.py").write_text("raise SystemExit('não devia correr')")
    monkeypatch.setenv("MNEMO_AGENT_ROOT", str(home))

    gerador = TestGeneratorAgent(None, SpecializedAgentConfig(nome="test_generator"))
    r1 = asyncio.run(gerador.execute_specialized(
        Task({"action": "coverage", "codebase_path": str(home)})))
    refactor = RefactorAgent(None, SpecializedAgentConfig(nome="refactor"))
    r2 = asyncio.run(refactor.execute_specialized(
        Task({"action": "verify", "test_path": str(home)})))

    assert "demasiado larga" in r1.output["output"]["erro"]
    assert "demasiado larga" in r2.output["output"]["erro"]
    assert chamadas == []
