"""Perfis de execução de testes autorizados para agentes especializados.

Nunca aceitar comandos arbitrários do input do pedido. Apenas perfis
registados, executados com shell=False, timeout e cwd validado.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

PERFIS: Dict[str, List[str]] = {
    "pytest": [sys.executable, "-m", "pytest", "-q"],
    "pytest_verbose": [sys.executable, "-m", "pytest", "-xvs"],
    "pytest_unit": [sys.executable, "-m", "pytest", "-q", "tests/"],
    "pytest_cov": [sys.executable, "-m", "pytest", "--cov", "--cov-report=xml:coverage.xml", "-q"],
}

# Ferramentas de profiling permitidas (programa fixo; args adicionados validados)
PROFILERS: Dict[str, str] = {
    "py-spy": "py-spy",
    "memray": "memray",
}


def _raiz_projeto() -> Optional[Path]:
    """Raiz do checkout do MNEMO (onde está o ``pyproject.toml``), se existir.

    Num pacote instalado em ``site-packages`` não há checkout e devolve ``None``.
    """
    candidata = Path(__file__).resolve().parents[3]
    if (candidata / "pyproject.toml").is_file() and (candidata / "src" / "mnemo" / "agentes").is_dir():
        return candidata
    return None


def _raiz_demasiado_larga(raiz: Path) -> bool:
    """Raiz do sistema de ficheiros, pasta do utilizador ou um ancestral dela."""
    if raiz == Path(raiz.anchor):
        return True
    home = Path.home().resolve()
    return raiz == home or raiz in home.parents


def raiz_agentes() -> Path:
    """Raiz fixa onde os agentes podem executar código.

    Vem da configuração do servidor e **nunca** do pedido:

    1. ``MNEMO_AGENT_ROOT``, se definida;
    2. senão, a raiz do checkout do MNEMO (não o diretório de trabalho, que
       depende de onde a API foi arrancada);
    3. senão (pacote instalado sem checkout), falha: é preciso definir
       ``MNEMO_AGENT_ROOT``.

    Raízes demasiado largas (raiz do disco, pasta do utilizador ou ancestrais)
    são recusadas. Levanta ``ValueError`` em qualquer destes casos.
    """
    valor = os.environ.get("MNEMO_AGENT_ROOT")
    if valor:
        raiz = Path(valor).expanduser().resolve()
    else:
        projeto = _raiz_projeto()
        if projeto is None:
            raise ValueError(
                "Raiz dos agentes não definida: defina MNEMO_AGENT_ROOT "
                "para a pasta do projeto"
            )
        raiz = projeto
    if _raiz_demasiado_larga(raiz):
        raise ValueError(
            f"Raiz dos agentes demasiado larga ({raiz}): defina MNEMO_AGENT_ROOT "
            "para a pasta do projeto, não para a pasta do utilizador nem para a raiz do disco"
        )
    return raiz


def resolver_na_raiz(
    caminho: Optional[Union[str, Path]], raiz: Optional[Path] = None
) -> Path:
    """Resolve ``caminho`` (relativo à raiz) e garante que fica dentro dela.

    Segue symlinks (``resolve``), por isso uma ligação dentro da raiz que aponte
    para fora é recusada. Levanta ``ValueError`` se o destino sair da raiz.
    """
    raiz_fixa = (raiz if raiz is not None else raiz_agentes()).resolve()
    alvo = Path(caminho) if caminho else raiz_fixa
    if not alvo.is_absolute():
        alvo = raiz_fixa / alvo
    alvo = alvo.resolve()
    if alvo != raiz_fixa and raiz_fixa not in alvo.parents:
        raise ValueError(f"Caminho fora da raiz permitida dos agentes: {caminho}")
    return alvo


def executar_perfil(
    perfil: str,
    cwd: Optional[Path] = None,
    timeout: float = 120.0,
    *,
    raiz_permitida: Optional[Path] = None,
    seco: bool = False,
) -> Dict[str, Any]:
    """Executa um perfil registado. Nunca usa dados livres do pedido.

    Args:
        perfil: nome do perfil em PERFIS.
        cwd: diretório de trabalho (validado dentro de raiz_permitida).
        timeout: limite de execução.
        raiz_permitida: se fornecida, cwd tem de estar dentro dela.
        seco: se True, não executa nada (dry_run).
    """
    if perfil not in PERFIS:
        raise ValueError(
            f"Perfil de teste desconhecido: '{perfil}'. "
            f"Disponíveis: {', '.join(sorted(PERFIS))}"
        )
    if seco:
        return {"stdout": "", "stderr": "", "returncode": 0, "seco": True}

    diretorio = Path(cwd) if cwd is not None else Path.cwd()
    if raiz_permitida is not None:
        raiz = raiz_permitida.resolve()
        destino = (diretorio.resolve() / ".").resolve()
        if raiz != destino and raiz not in destino.parents:
            raise ValueError(f"Diretório de teste fora do permitido: {diretorio}")

    # Keep only process/runtime settings needed to launch Python and tools;
    # project credentials must not flow into code executed by a test profile.
    nomes_ambiente = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
        "HOME", "USERPROFILE", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME",
    }
    ambiente = {k: v for k, v in os.environ.items() if k.upper() in nomes_ambiente}
    ambiente["PYTHONDONTWRITEBYTECODE"] = "1"
    resultado = subprocess.run(
        PERFIS[perfil],
        shell=False,
        cwd=str(diretorio),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=ambiente,
    )
    return {
        "stdout": resultado.stdout[-2000:],
        "stderr": resultado.stderr[-2000:],
        "returncode": resultado.returncode,
        "seco": False,
    }
