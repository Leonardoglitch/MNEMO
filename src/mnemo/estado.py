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
        por_verificar_novo: Optional[bool] = None,
        offline_manual_novo: Optional[bool] = None,
    ) -> "EstadoConexao":
        """Devolve um novo estado com os campos indicados e timestamp atualizado."""
        return replace(
            self,
            llm_ok=self.llm_ok if llm_ok is None else llm_ok,
            embeddings_ok=self.embeddings_ok if embeddings_ok is None else embeddings_ok,
            motivo=motivo,
            por_verificar=self.por_verificar if por_verificar_novo is None else por_verificar_novo,
            offline_manual=self.offline_manual if offline_manual_novo is None else offline_manual_novo,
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
    recentes: tuple[str, ...] = ()

    @property
    def tem_dados(self) -> bool:
        return bool(self.pastas or self.git_ativo or self.notas or self.trechos)


EVENTOS = (
    "resposta_ok",
    "erro_llm",
    "erro_embeddings",
    "online",
    "offline",
    "primeira_mensagem",
)


def atualizar_estado(
    estado: EstadoConexao,
    evento: str,
    *,
    offline_forcado: bool = False,
    motivo: Optional[str] = None,
) -> EstadoConexao:
    """Decide o novo estado a partir de um evento, sem loops nem threads.

    Quando ``offline_forcado`` é True devolve sempre Offline manual e não
    reativa nada. Caso contrário:
    - ``primeira_mensagem``: mantém "por verificar" até haver verificação;
    - ``resposta_ok``: LLM online; embeddings ficam como estavam (ou são
      reativados pelo chamador após verificaçãobem-sucedida);
    - ``erro_llm``: LLM em baixo;
    - ``erro_embeddings``: LLM como estava, embeddings em baixo;
    - ``online``: ambos online;
    - ``offline``: ambos em baixo.
    """
    if evento not in EVENTOS:
        raise ValueError(f"Evento de estado desconhecido: {evento}")
    if offline_forcado:
        return EstadoConexao(
            llm_ok=False,
            embeddings_ok=False,
            motivo="modo local forçado",
            ultima_verificacao=time.monotonic(),
            offline_manual=True,
        )
    if evento == "primeira_mensagem":
        return estado.com(por_verificar_novo=True) if estado.por_verificar else estado
    if evento == "resposta_ok":
        return estado.com(llm_ok=True, motivo=None, por_verificar_novo=False)
    if evento == "erro_llm":
        return estado.com(llm_ok=False, motivo=motivo, por_verificar_novo=False)
    if evento == "erro_embeddings":
        return estado.com(embeddings_ok=False, motivo=motivo, por_verificar_novo=False)
    if evento == "online":
        return EstadoConexao(llm_ok=True, embeddings_ok=True, motivo=None, ultima_verificacao=time.monotonic())
    # offline
    return EstadoConexao(
        llm_ok=False,
        embeddings_ok=False,
        motivo=motivo or "modo local",
        ultima_verificacao=time.monotonic(),
    )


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
