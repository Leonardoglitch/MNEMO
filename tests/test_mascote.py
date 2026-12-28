"""Testes do mascote pixel art e da sua integração na UI do chat."""

import io

import pytest
from rich.console import Console
from rich.theme import Theme

from mnemo.cli.ui import ChatUI
from mnemo.config import Config
from mnemo.mascote import (
    ESTILOS_MASCOTE,
    MASCOTE,
    SIMBOLOS,
    construir_texto_mascote,
    suporta_meios_blocos,
)


def _console(width: int = 80, theme: Theme | None = None) -> Console:
    return Console(
        file=io.StringIO(),
        width=width,
        force_terminal=False,
        theme=theme or Theme({nome: "cyan" for nome in ESTILOS_MASCOTE}),
    )


def test_matriz_dimensoes_e_simbolos():
    assert len(MASCOTE) == 22
    assert all(len(linha) == 16 for linha in MASCOTE)
    assert all(simbolo in SIMBOLOS for linha in MASCOTE for simbolo in linha)
    assert "." in SIMBOLOS
    assert len(ESTILOS_MASCOTE) == 5


def test_render_11_linhas_16_colunas():
    texto = construir_texto_mascote(_console())
    linhas = texto.plain.splitlines()
    assert len(linhas) == 11
    assert all(len(linha) == 16 for linha in linhas)
    assert not texto.plain.endswith("\n")


def test_transparencia_e_meios_blocos():
    # linha 20: "...N.NBLN.NLN..." / linha 21: "......NN..NNN..."
    matriz = ("..NN", "..NN")
    texto = construir_texto_mascote(_console(), matriz)
    assert texto.plain == "  ▀▀"

    matriz = ("....", "...N")
    texto = construir_texto_mascote(_console(), matriz)
    assert texto.plain == "   ▄"

    # Ambas transparentes -> espaço sem estilo
    texto = construir_texto_mascote(_console(), ("....", "...."))
    assert texto.plain == "    "
    assert texto.spans == []


def test_cores_vem_da_theme():
    t1 = Theme({
        "mascote.navy": "#111111",
        "mascote.blue": "#147AC2",
        "mascote.cyan": "#33CCD2",
        "mascote.light": "#20B0D0",
        "mascote.face": "#B7EFE6",
    })
    t2 = Theme({
        "mascote.navy": "#111111",
        "mascote.blue": "#FF0000",
        "mascote.cyan": "#33CCD2",
        "mascote.light": "#20B0D0",
        "mascote.face": "#B7EFE6",
    })
    s1 = construir_texto_mascote(_console(theme=t1))
    s2 = construir_texto_mascote(_console(theme=t2))
    assert s1.spans != s2.spans


def test_theme_do_chat_ui_tem_chaves_mascote():
    for tema in ("dark", "light"):
        ui = ChatUI(Config({"theme": tema}))
        for nome in ESTILOS_MASCOTE:
            estilo = ui.console.get_style(nome)
            assert estilo.color is not None


def test_construtor_chat_ui_nao_imprime_nada(capsys):
    ChatUI(Config())
    capturado = capsys.readouterr()
    assert capturado.out == ""
    assert capturado.err == ""


def _tema_ui(ui: ChatUI) -> Theme:
    return ui._build_theme()


def test_welcome_com_mascote_e_sem_mascote():
    buf = io.StringIO()
    ui = ChatUI(Config({"theme": "dark", "show_mascote": True}))
    ui.console = Console(file=buf, width=100, theme=_tema_ui(ui))
    ui.welcome("vault-teste", "modelo-teste")
    assert "▀" in buf.getvalue() or "▄" in buf.getvalue()
    assert "Mnemo" in buf.getvalue()

    buf2 = io.StringIO()
    ui2 = ChatUI(Config({"theme": "dark", "show_mascote": False}))
    ui2.console = Console(file=buf2, width=100, theme=_tema_ui(ui2))
    ui2.welcome("vault-teste", "modelo-teste")
    assert "▀" not in buf2.getvalue()
    assert "Mnemo" in buf2.getvalue()


def test_welcome_terminal_estreito_sem_mascote():
    buf = io.StringIO()
    ui = ChatUI(Config({"theme": "dark", "show_mascote": True}))
    ui.console = Console(file=buf, width=50, theme=_tema_ui(ui))
    ui.welcome("vault-teste", "modelo-teste")
    assert "▀" not in buf.getvalue()
    assert "Mnemo" in buf.getvalue()


def test_fallback_terminal_cp1252():
    class FluxoLegacy(io.StringIO):
        encoding = "cp1252"

    buf = FluxoLegacy()
    ui = ChatUI(Config({"theme": "dark", "show_mascote": True}))
    ui.console = Console(file=buf, force_terminal=False, width=100, theme=_tema_ui(ui))
    assert not suporta_meios_blocos(ui.console)
    ui.welcome("vault-teste", "modelo-teste")
    assert "▀" not in buf.getvalue()
    assert "Mnemo" in buf.getvalue()


def test_meio_bloco_inferior_usa_color():
    texto = construir_texto_mascote(_console(), ("....", "...N"))
    assert texto.plain == "   ▄"
    span = texto.spans[0]
    assert texto.plain[span.start:span.end] == "▄"
    estilo = _console().get_style(str(span.style))
    assert estilo.color is not None
    assert estilo.bgcolor is None


def test_matriz_invalida():
    with pytest.raises(ValueError):
        construir_texto_mascote(_console(), ("NN", "NN", "NN"))
    with pytest.raises(ValueError):
        construir_texto_mascote(_console(), ("NN", "N"))
