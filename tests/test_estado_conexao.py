"""Testes do estado online/offline e do indicador visual no painel."""

import io

from rich.console import Console
from rich.theme import Theme

from chat_ui import ChatUI
from config import Config
from mnemo.estado import EstadoConexao, formatar_estado, glifo_estado


class FluxoLegacy(io.StringIO):
    encoding = "cp1252"


def _console(width: int = 100, legacy: bool = False) -> Console:
    return Console(
        file=FluxoLegacy() if legacy else io.StringIO(),
        width=width,
        force_terminal=False,
    )


def test_estado_agregado():
    assert EstadoConexao(True, True).online is True
    assert EstadoConexao(True, True).etiqueta == "Online"
    assert EstadoConexao(True, False).online is False
    assert EstadoConexao(False, True).online is False
    assert EstadoConexao(False, False).etiqueta == "Offline"


def test_estado_com_imutavel():
    original = EstadoConexao(True, True)
    alterado = original.com(embeddings_ok=False, motivo="DEGRADED")
    assert original.online is True
    assert alterado.online is False
    assert alterado.motivo == "DEGRADED"


def test_glifo_e_formatacao():
    assert glifo_estado(_console()) == "●"
    assert glifo_estado(_console(legacy=True)) == "•"
    assert formatar_estado(_console(), EstadoConexao(True, True)) == "[success]● Online[/success]"
    assert formatar_estado(_console(), EstadoConexao(True, False)) == "[error]● Offline[/error]"
    assert formatar_estado(_console(legacy=True), EstadoConexao(False, False)) == "[error]• Offline[/error]"


def test_welcome_com_bolinha_online_e_offline():
    for estado, esperado in (
        (EstadoConexao(True, True), "● Online"),
        (EstadoConexao(True, False, motivo="DEGRADED"), "● Offline"),
    ):
        buf = io.StringIO()
        ui = ChatUI(Config({"theme": "dark"}))
        ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
        ui.welcome("vault-teste", "modelo", estado=estado)
        assert esperado in buf.getvalue()
        assert "Mnemo" in buf.getvalue()


def test_welcome_cp1252_sem_erro():
    buf = FluxoLegacy()
    ui = ChatUI(Config({"theme": "dark"}))
    ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
    ui.welcome("vault-teste", "modelo", estado=EstadoConexao(False, False))
    assert "• Offline" in buf.getvalue()
    assert "▀" not in buf.getvalue()


def test_welcome_sem_estado_mantem_comportamento():
    buf = io.StringIO()
    ui = ChatUI(Config({"theme": "dark"}))
    ui.console = Console(file=buf, width=100, force_terminal=False, theme=ui._build_theme())
    ui.welcome("vault-teste", "modelo")
    texto = buf.getvalue()
    assert "Online" not in texto
    assert "Offline" not in texto
    assert "Bem-vindo" in texto
