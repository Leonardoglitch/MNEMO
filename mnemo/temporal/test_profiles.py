"""Perfis de teste autorizados para Git Bisect.

Nunca aceitar comandos shell arbitrários: apenas perfis registados, executados
com `shell=False`, timeout e num working tree isolado correspondente ao commit.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

# Perfis estáticos: lista de argumentos (nunca interpretada por uma shell).
TEST_PROFILES: Dict[str, List[str]] = {
    # Testes triviais usados em testes e demonstrações.
    "sempre_bom": ["cmd", "/c", "exit 0"] if os.name == "nt" else ["true"],
    "sempre_mau": ["cmd", "/c", "exit 1"] if os.name == "nt" else ["false"],
    # Regressão real: falha se o ficheiro notas/h.md contiver "linha3".
    "sem_linha3": [
        sys.executable,
        str(Path(__file__).with_name("check_regressao.py")),
    ],
}


def registar_perfil(nome: str, argv: List[str]) -> None:
    """Regista um perfil de teste (argv, sem shell)."""
    if not nome or not argv:
        raise ValueError("Perfil requer nome e argv não vazio")
    if any("\x00" in a for a in argv):
        raise ValueError("Argumento inválido no perfil")
    TEST_PROFILES[nome] = list(argv)


def executar_perfil(
    nome: str,
    commit: str,
    raiz_vault: Optional[Path] = None,
    timeout: float = 30.0,
) -> int:
    """Executa um perfil num diretório temporário com o snapshot do commit.

    Devolve o código de saída (0 = bom). Nunca usa shell=True.
    """
    if nome not in TEST_PROFILES:
        raise ValueError(f"Perfil de teste desconhecido: {nome}")
    argv = list(TEST_PROFILES[nome])

    # Whitelist: perfis de bisect não devem herdar credenciais do servidor
    # (NVIDIA_API_KEY, MNEMO_API_TOKEN, etc.).
    nomes_ambiente = {
        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
        "HOME", "USERPROFILE", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in nomes_ambiente}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MNEMO_COMMIT"] = commit
    if raiz_vault is not None:
        env["MNEMO_VAULT"] = str(raiz_vault)

    # Se foi preparado um vault com o snapshot, usa-o como cwd; senão cria
    # um diretório temporário isolado.
    if raiz_vault is not None:
        try:
            return subprocess.run(
                argv, shell=False, cwd=str(raiz_vault), env=env,
                capture_output=True, timeout=timeout,
            ).returncode
        except subprocess.TimeoutExpired:
            raise

    with tempfile.TemporaryDirectory(prefix="mnemo-bisect-") as tmp:
        try:
            return subprocess.run(
                argv, shell=False, cwd=tmp, env=env,
                capture_output=True, timeout=timeout,
            ).returncode
        except subprocess.TimeoutExpired:
            # Timeout é um resultado inválido, não um commit "mau".
            raise
