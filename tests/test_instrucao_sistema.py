"""Testes do prompt de sistema enviado ao modelo de IA do chat."""

import pytest

from mnemo.cli.app import INSTRUCAO_SISTEMA, carregar_instrucao_sistema


def test_instrucao_nao_lista_comandos_da_ui():
    for comando in ("/salvar", "/historico", "/vault", "/modelo", "/limpar",
                    "/config", "/new", "/delete"):
        assert comando not in INSTRUCAO_SISTEMA
    assert "/ajuda" in INSTRUCAO_SISTEMA


def test_instrucao_respeita_a_lingua_do_utilizador():
    assert "Responde sempre em português" not in INSTRUCAO_SISTEMA
    assert "mesma língua em que o utilizador escreve" in INSTRUCAO_SISTEMA


def test_cria_soul_com_prompt_predefinido(tmp_path, monkeypatch):
    import mnemo.cli.app as app

    monkeypatch.setattr(app, "CONFIG_DIR", tmp_path)
    caminho = tmp_path / "soul.md"

    assert carregar_instrucao_sistema() == INSTRUCAO_SISTEMA
    assert caminho.read_text(encoding="utf-8") == INSTRUCAO_SISTEMA


def test_carrega_soul_personalizado(tmp_path):
    caminho = tmp_path / "soul.md"
    caminho.write_text("Instruções personalizadas.", encoding="utf-8")

    assert carregar_instrucao_sistema(caminho) == "Instruções personalizadas."


def test_erro_ao_carregar_soul_e_explicito(tmp_path):
    caminho = tmp_path / "soul.md"
    caminho.mkdir()

    with pytest.raises(OSError, match="Não foi possível carregar as instruções"):
        carregar_instrucao_sistema(caminho)
