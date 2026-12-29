"""Testes da formatação das barras estilo Hermes (sem rede, sem TTY)."""

from mnemo.barra import (
    MetricaTurno,
    abreviar_modelo,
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
    assert separador_linha(5, "cp1252") == "-----"
    assert len(formatar_boas_vindas("vault-teste", RESUMO, OFFLINE, "cp1252")) == 6
    assert "* " in formatar_barra_turno(MetricaTurno(MODELO, em_curso=True), "cp1252")
    assert "• " in formatar_barra_inicial(OFFLINE, RESUMO, MODELO, vault="vault-teste", encoding="cp1252")


def test_separador():
    assert separador_linha(4) == "────"


def test_boas_vindas_duas_linhas_sem_estado():
    linhas = formatar_boas_vindas("vault-teste", RESUMO, OFFLINE)
    assert linhas[0] == "MNEMO · vault-teste (main:24)"
    assert linhas[1] == "9 notas · 15 trechos · índice OK (260 KB)"
    assert "Atalhos:" in linhas
    assert "Offline" not in "\n".join(linhas)
    assert all(len(l) <= 60 for l in linhas)


def test_barra_inicial():
    barra = formatar_barra_inicial(OFFLINE, RESUMO, MODELO, vault="vault-teste")
    assert "● Pesquisa só por texto" in barra
    assert "vault-teste" in barra
    assert "nemotron-3.5-lightning-30b-a3b" in barra
    assert "/ commands" in barra
    assert "/online" in barra
    por_verificar = EstadoConexao(por_verificar=True)
    assert "● A verificar…" in formatar_barra_inicial(por_verificar, RESUMO, MODELO, vault="vault-teste")
    manual = EstadoConexao(offline_manual=True)
    assert "● Offline (manual) · /online" in formatar_barra_inicial(manual, RESUMO, MODELO, vault="vault-teste")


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
    assert "● Pesquisa só por texto" in barra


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
    assert "● Pesquisa só por texto" in barra
    assert "✦" not in barra
    assert "turn: 1.4k tok" in barra
    assert "▓" not in barra and "░" not in barra
    assert "/ commands" in barra


def test_clear_repete_ultimo_welcome():
    from io import StringIO
    from rich.console import Console
    from mnemo.cli.ui import ChatUI
    from mnemo.config import Config

    cfg = Config()
    cfg.data["show_mascote"] = False
    ui = ChatUI(cfg)
    buf = StringIO()
    ui.console = Console(file=buf, width=80, force_terminal=False, no_color=True)

    ui.welcome("vault-teste", MODELO, estado=OFFLINE, resumo=RESUMO)
    buf.truncate(0)
    buf.seek(0)
    ui.clear()

    saida = buf.getvalue()
    assert "MNEMO · vault-teste (main:24)" in saida
    assert "Bem-vindo" not in saida
    assert "nemotron-3-super-120b-a12b" not in saida
