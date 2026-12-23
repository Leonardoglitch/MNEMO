"""Regressão: deduplicações e import lazy (auditoria 2026-12-23)."""

from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.parametrize("conteudo", [
    "---\ntitle: T\ntags: [a, b]\n---\nCorpo",
    "sem frontmatter",
    "---\na: 1\n---\n---\ncorpo com separador",
    "---\r\na: 1\r\n---\r\nCRLF",
])
def test_separar_frontmatter_unificado(conteudo: str) -> None:
    from mnemo.indexador import separar_frontmatter
    esperado = separar_frontmatter(conteudo)
    from mnemo.agentes.consistencia import ConsistencyAgent
    from mnemo.agentes.summarizador import SummarizerAgent
    from mnemo.agentes.curador import CuratorAgent
    from mnemo.colaborativo.conflicts import ConflictResolver
    for cls in (ConsistencyAgent, SummarizerAgent, CuratorAgent, ConflictResolver):
        obj = object.__new__(cls)
        assert obj._separar_frontmatter(conteudo) == esperado


def test_esquema_sql_fonte_unica() -> None:
    from mnemo.indexador import _ESQUEMA
    from mnemo.memoria.esquema import ESQUEMA_MEMORIA
    assert _ESQUEMA is ESQUEMA_MEMORIA


def test_import_lazy_de_colaborativo() -> None:
    codigo = (
        "import sys; import mnemo.memoria; "
        "assert 'mnemo.colaborativo' not in sys.modules, 'eager import'; "
        "from mnemo.memoria import Workspace; "
        "assert Workspace is not None"
    )
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
