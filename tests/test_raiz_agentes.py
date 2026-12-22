"""Regressão: a raiz de execução dos agentes é fixa, nunca vem do pedido.

Antes da correção, ``test_generator/coverage`` usava o próprio ``codebase_path``
do pedido como "raiz permitida", pelo que qualquer diretório era aceite e o
pytest carregava o ``conftest.py`` aí existente.
"""

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

from mnemo.agentes.especializados.base import SpecializedAgentConfig
from mnemo.agentes.especializados.test_generator import TestGeneratorAgent
from mnemo.agentes.test_profiles import raiz_agentes, resolver_na_raiz


class Task:
    def __init__(self, input_data: Dict[str, Any], dry_run: bool = False) -> None:
        self.id = "t"
        self.agent_id = "test_generator"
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
def chamadas(monkeypatch: pytest.MonkeyPatch) -> List[Dict[str, Any]]:
    """Espião de subprocess.run: regista cwd e não executa nada."""
    registo: List[Dict[str, Any]] = []

    def falso(args: Any, **kw: Any) -> "subprocess.CompletedProcess[str]":
        registo.append({"args": args, "cwd": kw.get("cwd")})
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", falso)
    return registo


def _coverage(entrada: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
    agente = TestGeneratorAgent(None, SpecializedAgentConfig(nome="test_generator"))
    resultado = asyncio.run(
        agente.execute_specialized(Task({"action": "coverage", **entrada}, dry_run))
    )
    return dict(resultado.output["output"])


# --- helper -----------------------------------------------------------------

def test_raiz_vem_da_configuracao(raiz: Path) -> None:
    assert raiz_agentes() == raiz.resolve()


def test_resolver_aceita_dentro_e_ancora_relativos_na_raiz(raiz: Path) -> None:
    (raiz / "proj").mkdir()
    assert resolver_na_raiz("proj") == (raiz / "proj").resolve()
    assert resolver_na_raiz(".") == raiz.resolve()
    assert resolver_na_raiz(None) == raiz.resolve()


def test_resolver_recusa_fora_da_raiz(raiz: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        resolver_na_raiz(str(tmp_path))
    with pytest.raises(ValueError):
        resolver_na_raiz("../fora")


def test_resolver_recusa_symlink_que_sai_da_raiz(raiz: Path, tmp_path: Path) -> None:
    fora = tmp_path / "fora"
    fora.mkdir()
    try:
        (raiz / "atalho").symlink_to(fora, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks indisponíveis neste sistema")
    with pytest.raises(ValueError):
        resolver_na_raiz("atalho")


# --- test_generator / coverage ----------------------------------------------

def test_coverage_recusa_codebase_fora_da_raiz(
    raiz: Path, tmp_path: Path, chamadas: List[Dict[str, Any]]
) -> None:
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "conftest.py").write_text("raise SystemExit('não devia correr')")

    saida = _coverage({"codebase_path": str(fora)})

    assert chamadas == []  # nenhum processo foi lançado
    assert "fora da raiz" in saida["erro"]


def test_coverage_aceita_codebase_dentro_da_raiz(
    raiz: Path, chamadas: List[Dict[str, Any]]
) -> None:
    (raiz / "proj").mkdir()

    saida = _coverage({"codebase_path": "proj"})

    assert len(chamadas) == 1
    assert Path(chamadas[0]["cwd"]) == (raiz / "proj").resolve()
    assert "erro" not in saida


def test_coverage_nao_le_xml_fora_da_raiz(
    raiz: Path, tmp_path: Path, chamadas: List[Dict[str, Any]]
) -> None:
    (tmp_path / "segredo.xml").write_text("<coverage/>")

    saida = _coverage({"codebase_path": ".", "coverage_file": "../segredo.xml"})

    assert "fora da raiz" in saida["erro"]


def test_coverage_dry_run_nao_executa(
    raiz: Path, chamadas: List[Dict[str, Any]]
) -> None:
    saida = _coverage({"codebase_path": "."}, dry_run=True)

    assert chamadas == []
    assert "erro" not in saida
