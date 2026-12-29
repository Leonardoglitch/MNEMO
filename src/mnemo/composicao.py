"""Único sítio onde a memória é montada, usado pelo CLI e pela API."""

from __future__ import annotations

from typing import Any, Optional, cast

from mnemo.memoria import Recall, Retain, definir_modelo_emb


def montar_memoria(
    perms: Any,
    armazenamento: Any,
    indexador: Any,
    provider: Any,
    *,
    opcoes_retain: Optional[dict[str, Any]] = None,
    opcoes_recall: Optional[dict[str, Any]] = None,
) -> tuple[Retain, Recall]:
    """Cria Retain e Recall sobre o mesmo índice vetorial."""
    # Outro processo pode ter deixado outro (modelo, dim) ativo; os vetores coexistem.
    definir_modelo_emb(cast(Any, indexador.con), provider.modelo, provider.dim)
    retain = Retain(
        perms, armazenamento, indexador, provider, provider.modelo, provider.dim,
        **(opcoes_retain or {}),
    )
    recall = Recall(indexador, perms, provider, retain._indice_vetorial, **(opcoes_recall or {}))
    return retain, recall
