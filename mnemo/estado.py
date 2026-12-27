"""Estado de conexão do MNEMO (online / offline) e indicador visual.

O sistema considera-se ``online`` quando tanto o LLM como os embeddings da
NVIDIA estão operacionais; caso contrário opera em modo local (``offline``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Optional

from rich.console import Console


@dataclass(frozen=True)
class EstadoConexao:
    """Retrato imutável do estado de ligação à API NVIDIA."""

    llm_ok: bool = False
    embeddings_ok: bool = False
    motivo: Optional[str] = None
    ultima_verificacao: float = 0.0
    por_verificar: bool = False
    offline_manual: bool = False

    @property
    def online(self) -> bool:
        return not self.por_verificar and not self.offline_manual and self.llm_ok and self.embeddings_ok

    @property
    def etiqueta(self) -> str:
        """Texto do estado para o utilizador (Tarefa 2)."""
        if self.offline_manual:
            return "Offline (manual) · /online"
        if self.por_verificar:
            return "A verificar…"
        if not self.llm_ok:
            return "Sem ligação ao modelo"
        if not self.embeddings_ok:
            return "Pesquisa só por texto"
        return "Online"

    def com(
        self,
        llm_ok: Optional[bool] = None,
        embeddings_ok: Optional[bool] = None,
        motivo: Optional[str] = None,
    ) -> "EstadoConexao":
        """Devolve um novo estado com os campos indicados e timestamp atualizado."""
        return replace(
            self,
            llm_ok=self.llm_ok if llm_ok is None else llm_ok,
            embeddings_ok=self.embeddings_ok if embeddings_ok is None else embeddings_ok,
            motivo=motivo,
            ultima_verificacao=time.monotonic(),
        )


@dataclass(frozen=True)
class ResumoPainel:
    """Dados úteis do arranque para expandir o painel de boas-vindas."""

    notas: int = 0
    trechos: int = 0
    fts_kb: int = 0
    vetores: int = 0
    vetores_modelo: str = ""
    pastas: str = ""
    git_ativo: bool = False
    git_branch: str = ""
    git_commits: int = 0

    @property
    def tem_dados(self) -> bool:
        return bool(self.pastas or self.git_ativo or self.notas or self.trechos)


def glifo_estado(console: Console) -> str:
    """Bolinha de estado compatível com o encoding da consola.

    ``●`` (U+25CF) não existe em ``cp1252`` (consolas Windows legacy), pelo que
    se usa ``•`` (U+2022, 0x95 nesse encoding) como fallback.
    """
    try:
        "●".encode(console.encoding or "utf-8")
    except (UnicodeEncodeError, LookupError):
        return "•"
    return "●"


def formatar_estado(console: Console, estado: EstadoConexao) -> str:
    """Markup rich da bolinha + etiqueta, usando as chaves ``success``/``error`` da Theme."""
    glifo = glifo_estado(console)
    estilo = "success" if estado.online else "error"
    return f"[{estilo}]{glifo} {estado.etiqueta}[/{estilo}]"
