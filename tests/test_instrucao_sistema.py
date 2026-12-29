"""Testes do prompt de sistema enviado ao modelo de IA do chat."""

from mnemo.cli.app import INSTRUCAO_SISTEMA


def test_instrucao_nao_lista_comandos_da_ui():
    for comando in ("/salvar", "/historico", "/vault", "/modelo", "/limpar",
                    "/config", "/new", "/delete"):
        assert comando not in INSTRUCAO_SISTEMA
    assert "/ajuda" in INSTRUCAO_SISTEMA


def test_instrucao_respeita_a_lingua_do_utilizador():
    assert "Responde sempre em português" not in INSTRUCAO_SISTEMA
    assert "mesma língua em que o utilizador escreve" in INSTRUCAO_SISTEMA
