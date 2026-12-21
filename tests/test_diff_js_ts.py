"""Regressões do diff estrutural JS/TS com tree-sitter."""
import pytest

pytest.importorskip("tree_sitter")
pytest.importorskip("tree_sitter_javascript")
pytest.importorskip("tree_sitter_typescript")

from mnemo.temporal.diff_semantico import SemanticDiff


def _mudancas(antigo: str, novo: str, linguagem: str = "javascript", arquivo: str = "x.js"):
    diff = SemanticDiff().diff(antigo, novo, linguagem, arquivo)
    return sorted((mudanca.tipo.value, mudanca.nome) for mudanca in diff.mudancas)


def test_codigo_trivial_e_recursao_de_raiz():
    assert _mudancas("const x = 1;\n", "const x = 1;\n// comentário\n") == []


def test_funcao_adicionada_modificada_e_removida():
    assert _mudancas("function soma(){return 1}\n", "function soma(){return 2}\nfunction nova(){}\n") == [
        ("adicionado", "nova"), ("modificado", "soma")
    ]
    assert _mudancas("function velha(){}", "") == [("removido", "velha")]


def test_arrow_function_e_metodo_qualificado():
    assert _mudancas("const dobro = x => x*2;", "const dobro = x => x*3;") == [("modificado", "dobro")]
    assert ("modificado", "A.n") in _mudancas("class A { m(){} n(){return 1} }", "class A { m(){} n(){return 2} }")


def test_offsets_utf8_nao_deslocam_codigo():
    diff = SemanticDiff().diff("// ação\nfunction ola(){return 'ç'}", "// ação\nfunction ola(){return 'ç!'}", "javascript", "x.js")
    assert [mudanca.nome for mudanca in diff.mudancas] == ["ola"]
    assert diff.mudancas[0].codigo_novo.startswith("function ola")


def test_typescript_interface():
    assert _mudancas("interface U { id: number }", "interface U { id: number; nome: string }", "typescript", "x.ts") == [
        ("modificado", "U")
    ]
