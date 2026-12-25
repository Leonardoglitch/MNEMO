"""Mascote pixel art do MNEMO para renderização no terminal (rich).

A matriz :data:`MASCOTE` é a fonte única de verdade do desenho, derivada do
mesmo pixel art de ``assets/mnemo.png`` (16 colunas × 22 linhas).
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

from rich.console import Console
from rich.style import Style
from rich.text import Text

# Cada símbolo corresponde a um nome de estilo da Theme do ChatUI.
SIMBOLOS: Tuple[str, ...] = ("N", "B", "C", "L", "F", ".")
ESTILOS_MASCOTE: Tuple[str, ...] = (
    "mascote.navy",
    "mascote.blue",
    "mascote.cyan",
    "mascote.light",
    "mascote.face",
)
ESTILO_POR_SIMBOLO: Dict[str, str] = dict(zip(SIMBOLOS[:5], ESTILOS_MASCOTE))

MASCOTE: Tuple[str, ...] = (
    "......NNN.......",
    "......NCLN......",
    ".......NLLN.....",
    "......NNBLN.....",
    ".....NCCCBBNN...",
    "....NCCCCCBCCN..",
    "...NCBBBCCCCCBN.",
    "..NBBBBFFFCFFCBN",
    ".NBBBBCFNFFFNFN.",
    "NNBBBBCFNFFFNFN.",
    "NBBBNBFFNFFFNFBN",
    ".NNNBBFFFFFFFFBN",
    "..NBBBBFFFFFFNN.",
    "...NNNNNNBBNN...",
    ".....NBBBNCNBN..",
    "....NBBBNCFCNBN.",
    "...NBBBCNCFCNLLN",
    "..NBBCCNLBCBNNLN",
    ".NCCCCNLLBBBNBN.",
    "..NCNNBLLNNBNNN.",
    "...N.NBLN.NLN...",
    "......NN..NNN...",
)


def suporta_meios_blocos(console: Console) -> bool:
    """Indica se a consola consegue imprimir os meio-blocos ``▀``/``▄``.

    Consolas Windows legacy (cp1252) não mapeiam estes caracteres; nesse caso
    o painel de boas-vindas é impresso sem o mascote, evitando UnicodeEncodeError.
    """
    try:
        encoding = console.encoding or "utf-8"
        "▀▄".encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def construir_texto_mascote(
    console: Console,
    matriz: Sequence[str] = MASCOTE,
) -> Text:
    """Constrói o mascote em ``Text`` com 11 linhas de meio-blocos e 16 colunas.

    As cores são resolvidas via ``console.get_style()``, pelo que respeitam a
    ``Theme`` ativa (``dark``/``light``). Células ``.`` permanecem transparentes.
    """
    if len(matriz) % 2 != 0 or not matriz:
        raise ValueError("A matriz do mascote deve ter um número par de linhas")

    largura = len(matriz[0])
    if any(len(linha) != largura for linha in matriz):
        raise ValueError("Todas as linhas da matriz devem ter a mesma largura")

    cores = {
        simbolo: console.get_style(nome)
        for simbolo, nome in ESTILO_POR_SIMBOLO.items()
    }

    resultado = Text()
    for i in range(0, len(matriz), 2):
        superior, inferior = matriz[i], matriz[i + 1]
        for c in range(largura):
            top = superior[c]
            bot = inferior[c]
            top_style = cores.get(top)
            bot_style = cores.get(bot)
            top_cor = top_style.color if top_style else None
            bot_cor = bot_style.color if bot_style else None

            if top_cor is not None and bot_cor is not None:
                resultado.append("▀", style=Style(color=top_cor, bgcolor=bot_cor))
            elif top_cor is not None:
                resultado.append("▀", style=Style(color=top_cor))
            elif bot_cor is not None:
                resultado.append("▄", style=Style(bgcolor=bot_cor))
            else:
                resultado.append(" ")
        if i + 2 < len(matriz):
            resultado.append("\n")
    return resultado
