"""Serviço partilhado de diff semântico entre referências do GitLikeStore.

Centraliza: resolução de refs, leitura de conteúdos reais, deteção de
linguagem por extensão e invocação do SemanticDiff. API, TUI e agentes
devem usar este serviço em vez de chamar SemanticDiff com strings vazias.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from mnemo.temporal.diff_semantico import SemanticDiff
from mnemo.temporal.git_like import GitLikeStore

_EXTENSOES: Dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
}


def linguagem_por_extensao(caminho: str) -> str:
    """Determina a linguagem a partir da extensão; 'texto' como alternativa."""
    ponto = caminho.rfind(".")
    if ponto == -1:
        return "texto"
    return _EXTENSOES.get(caminho[ponto:].lower(), "texto")


def diff_semantico_entre_refs(
    store: GitLikeStore,
    ref1: str,
    ref2: str,
    arquivo: str,
) -> Dict[str, Any]:
    """Compara o mesmo ficheiro em duas refs usando conteúdos reais.

    Levanta ValueError quando o ficheiro não existe numa das versões.
    """
    antigo = store.read_file(ref1, arquivo)
    novo = store.read_file(ref2, arquivo)
    if antigo is None or novo is None:
        faltam = []
        if antigo is None:
            faltam.append(ref1)
        if novo is None:
            faltam.append(ref2)
        raise ValueError(f"Ficheiro '{arquivo}' não encontrado em: {', '.join(faltam)}")

    linguagem = linguagem_por_extensao(arquivo)
    resultado = SemanticDiff().diff(
        antigo.decode("utf-8", errors="replace"),
        novo.decode("utf-8", errors="replace"),
        linguagem,
        arquivo,
    )
    return {
        "semantico": True,
        "ref1": ref1,
        "ref2": ref2,
        "arquivo": arquivo,
        "linguagem": linguagem,
        "mudancas": [m.__dict__ for m in resultado.mudancas],
        "estatisticas": resultado.estatisticas,
    }
