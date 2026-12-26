"""Testes da formatação das barras estilo Hermes (sem rede, sem TTY)."""

from mnemo.barra import (
    MetricaTurno,
    abreviar_modelo,
    barra_orcamento,
    formatar_barra_inicial,
    formatar_barra_turno,
    formatar_boas_vindas,
    formatar_tokens,
    separador_linha,
)
from mnemo.estado import EstadoConexao, ResumoPainel


RESUMO = ResumoPainel(
    notas=9,
    trechos=15,
    fts_kb=260,
    vetores=0,
    vetores_modelo="local-fake-512/512",
    pastas="projetos/, estudo/, historico/",
    git_ativo=True,
    git_branch="main",
    git_commits=24,
)
MODELO = "nvidia/nemotron-3.5-lightning-30b-a3b"
OFFLINE = EstadoConexao(True, False, motivo="HTTP Error 400: DEGRADED function cannot be invoked")


def test_abreviar_modelo_e_tokens():
    assert abreviar_modelo(MODELO) == "nemotron-3.5-lightning-30b-a3b"
    assert abreviar_modelo("(local)") == "(local)"
    assert formatar_tokens(842) == "842 tok"
    assert formatar_tokens(1400) == "1.4k tok"


def test_fallback_cp1252():
    assert barra_orcamento(1400, 2000, "cp1252") == "####.."
    assert separador_linha(5, "cp1252") == "-----"
    assert formatar_boas_vindas("vault-teste", RESUMO, OFFLINE, "cp1252")[2].startswith("• Offline")
    assert "* " in formatar_barra_turno(MetricaTurno(MODELO, em_curso=True), "cp1252")


def test_barra_orcamento_e_separador():
    assert barra_orcamento(0, 2000) == "░░░░░░"
    assert barra_orcamento(1000, 2000) == "▓▓▓░░░"
    assert barra_orcamento(5000, 2000) == "▓▓▓▓▓▓"
    assert separador_linha(4) == "────"


def test_boas_vindas_tres_linhas():
    linhas = formatar_boas_vindas("vault-teste", RESUMO, OFFLINE)
    assert len(linhas) == 3
    assert "Welcome to MNEMO — vault-teste · 9 notas · 15 tr. · main:24" == linhas[0]
    assert "Type your message or /help for commands." == linhas[1]
    assert "● Offline — NVIDIA degradada (HTTP 400) · /online" == linhas[2]
    assert all(len(l) <= 60 for l in linhas)


def test_barra_inicial():
    barra = formatar_barra_inicial(OFFLINE, RESUMO, MODELO, vault="vault-teste")
    assert "● Offline" in barra
    assert "vault-teste" in barra
    assert "nemotron-3.5-lightning-30b-a3b" in barra
    assert "/ commands" in barra
    assert "/online" in barra


def test_barra_turno_em_curso_com_dados_reais():
    m = MetricaTurno(
        modelo=MODELO,
        estado=EstadoConexao(True, False),
        recall_trechos=3,
        ferramentas=("search",),
        tokens_turno=1200,
        segundos=2.0,
        em_curso=True,
    )
    barra = formatar_barra_turno(m)
    assert "✦" in barra
    assert "recall: 3 trechos" in barra
    assert "tool: search(1)" in barra
    assert "2.0s" in barra
    assert "1.2k tok" in barra
    assert "● LLM" in barra


def test_barra_turno_em_curso_omite_campos_sem_valor():
    barra = formatar_barra_turno(MetricaTurno(MODELO, em_curso=True))
    assert "recall" not in barra
    assert "tool:" not in barra
    assert "tok" not in barra


def test_barra_turno_concluida():
    m = MetricaTurno(
        modelo=MODELO,
        estado=OFFLINE,
        tokens_turno=1400,
        segundos=2.0,
        em_curso=False,
    )
    barra = formatar_barra_turno(m)
    assert "● Offline" in barra
    assert "✦" not in barra
    assert "turn: 1.4k tok [▓▓▓▓░░]" in barra
    assert "/ commands" in barra
