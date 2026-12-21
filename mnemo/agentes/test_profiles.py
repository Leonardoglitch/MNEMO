"""Perfis de execução de testes autorizados para agentes especializados.

Nunca aceitar comandos arbitrários do input do pedido. Apenas perfis
registados, executados com shell=False, timeout e cwd validado.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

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
