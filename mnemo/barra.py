"""Formatação das barras de boas-vindas e de estado do MNEMO (layout estilo Hermes).

Módulo puro: não faz I/O nem depende de TTY. Todos os valores mostrados vêm de
dados reais fornecidos pelo chamador (vault, git, TokenCounter, Recall, tools).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from mnemo.estado import EstadoConexao, ResumoPainel


@dataclass(frozen=True)
class MetricaTurno:
    """Dados reais do turno em curso ou concluído."""

    modelo: str
    estado: Optional[EstadoConexao] = None
    recall_trechos: int = 0
    ferramentas: Tuple[str, ...] = ()
    tokens_turno: int = 0
    tokens_sessao: int = 0
    segundos: float = 0.0
    em_curso: bool = False
    orcamento_tokens: int = 2000


def abreviar_modelo(modelo: str) -> str:
    """Remove o prefixo 'nvidia/' para caber na barra inferior."""
    return modelo[len("nvidia/"):] if modelo.startswith("nvidia/") else modelo


def formatar_tokens(n: int) -> str:
    """Abrevia contagens de tokens: 842 -> '842 tok', 1400 -> '1.4k tok'."""
    if n >= 1000:
        return f"{n / 1000:.1f}k tok"
    return f"{n} tok"


def bolinha(encoding: str = "utf-8") -> str:
    """Bolinha de estado com fallback para terminais cp1252."""
    try:
        "●".encode(encoding or "utf-8")
    except (UnicodeEncodeError, LookupError):
        return "•"
    return "●"


def suporta_barras(encoding: str) -> bool:
    """Indica se o encoding suporta os blocos ▓/░ e o traço ─."""
    try:
        "▓░─".encode(encoding or "utf-8")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def barra_orcamento(tokens: int, orcamento: int, encoding: str = "utf-8") -> str:
    """Barra de progresso de 6 células para o orçamento de tokens do turno."""
    cheio, vazio = ("▓", "░") if suporta_barras(encoding) else ("#", ".")
    fracao = min(1.0, max(0.0, tokens / orcamento)) if orcamento > 0 else 0.0
    n = round(fracao * 6)
    return cheio * n + vazio * (6 - n)


def separador_linha(largura: int, encoding: str = "utf-8") -> str:
    """Linha divisória com fallback de encoding."""
    char = "─" if suporta_barras(encoding) else "-"
    return char * max(1, largura)


def formatar_boas_vindas(
    vault: str,
    resumo: ResumoPainel,
    estado: Optional[EstadoConexao],
    encoding: str = "utf-8",
) -> list[str]:
    """As 3 linhas da barra de boas-vindas (sem caixa fechada)."""
    glifo = bolinha(encoding)

    pecas = [vault]
    if resumo.notas:
        pecas.append(f"{resumo.notas} notas")
    if resumo.trechos:
        pecas.append(f"{resumo.trechos} tr.")
    if resumo.git_ativo and resumo.git_branch:
        pecas.append(f"{resumo.git_branch}:{resumo.git_commits}")
    linha1 = "Welcome to MNEMO — " + " · ".join(pecas)
    linha2 = "Type your message or /help for commands."
    if estado is not None and not estado.online:
        motivo = estado.motivo or "modo local ativo"
        if "DEGRADED" in motivo or "HTTP Error 400" in motivo or "tentativas" in motivo:
            motivo = "NVIDIA degradada (HTTP 400)"
        elif "Falta NVIDIA_API_KEY" in motivo:
            motivo = "sem NVIDIA_API_KEY"
        linha3 = f"{glifo} Offline — {motivo} · /online"
    else:
        linha3 = f"{glifo} Online — API NVIDIA operacional"
    return [linha1, linha2, linha3]


def formatar_barra_inicial(
    estado: Optional[EstadoConexao],
    resumo: ResumoPainel,
    modelo: str,
    vault: str = "vault",
    encoding: str = "utf-8",
) -> str:
    """Barra inferior antes da primeira pergunta (modelo/estado)."""
    glifo = bolinha(encoding)
    estado_txt = f"{glifo} Online" if (estado is not None and estado.online) else f"{glifo} Offline"
    pecas = [estado_txt, vault]
    if resumo.notas:
        pecas.append(f"{resumo.notas} notas")
    pecas.append(abreviar_modelo(modelo) if modelo else "(local)")
    pecas.append("/ commands")
    if estado is None or not estado.online:
        pecas.append("/online")
    return " · ".join(p for p in pecas if p)


def formatar_barra_turno(m: MetricaTurno, encoding: str = "utf-8") -> str:
    """Barra inferior durante ou após um turno, com métricas reais."""
    glifo = bolinha(encoding)
    partes = ["✦" if suporta_barras(encoding) else "*", abreviar_modelo(m.modelo)]

    if m.em_curso:
        if m.recall_trechos:
            partes.append(f"recall: {m.recall_trechos} trechos")
        if m.ferramentas:
            contagens: dict[str, int] = {}
            for nome in m.ferramentas:
                contagens[nome] = contagens.get(nome, 0) + 1
            partes.append(" · ".join(f"tool: {nome}({n})" for nome, n in contagens.items()))
        if m.segundos > 0:
            partes.append(f"{m.segundos:.1f}s")
        if m.tokens_turno:
            partes.append(formatar_tokens(m.tokens_turno))
        estado_txt = f"{glifo} LLM" if (m.estado is not None and m.estado.llm_ok) else f"{glifo} Offline"
        partes.append(estado_txt)
    else:
        if m.estado is not None:
            partes.insert(0, f"{glifo} {'Online' if m.estado.online else 'Offline'}")
        partes.append(f"turn: {formatar_tokens(m.tokens_turno)} [{barra_orcamento(m.tokens_turno, m.orcamento_tokens, encoding)}]")
        partes.append("/ commands")

    # Remove o marcador ✦ do ramo concluído (o estado já abre a linha)
    if not m.em_curso:
        partes = [p for p in partes if p not in ("✦", "*")]

    return " · ".join(partes)
