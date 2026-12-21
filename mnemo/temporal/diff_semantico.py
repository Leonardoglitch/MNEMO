"""SemanticDiff - Diff semântico baseado em AST."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, Set
from dataclasses import dataclass
from enum import Enum
import ast
import difflib
import re

try:
    from tree_sitter import Parser, Language
    import tree_sitter_javascript
    import tree_sitter_typescript
    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False
    import logging
    logging.getLogger(__name__).warning(
        "tree-sitter não disponível: diff JS/TS usa fallback textual. "
        "Instale o extra 'ts' para análise estrutural."
    )


class TipoMudanca(Enum):
    """Tipos de mudança semântica."""
    ADICIONADO = "adicionado"
    REMOVIDO = "removido"
    MODIFICADO = "modificado"
    MOVIDO = "movido"
    REFAATORADO = "refatorado"


@dataclass
class MudancaSemantica:
    """Mudança semântica detectada."""
    tipo: TipoMudanca
    node_type: str
    nome: str
    arquivo: str
    linha_inicio: int
    linha_fim: int
    codigo_antigo: str = ""
    codigo_novo: str = ""
    descricao: str = ""
    confianca: float = 1.0


@dataclass
class DiffSemantico:
    """Resultado de diff semântico."""
    mudancas: List[MudancaSemantica]
    estatisticas: Dict[str, int]
    arquivos_afetados: List[str]


class SemanticDiff:
    """Diff semântico baseado em AST."""

    def __init__(self) -> None:
        self._parsers: Dict[str, Any] = {}
        self._init_tree_sitter()

    def _init_tree_sitter(self) -> None:
        """Inicializa parsers tree-sitter."""
        self._parsers = {}
        if TREE_SITTER_AVAILABLE:
            try:
                from tree_sitter import Language, Parser
                import tree_sitter_javascript
                import tree_sitter_typescript

                # JavaScript
                JS_LANGUAGE = Language(tree_sitter_javascript.language())
                js_parser = Parser(JS_LANGUAGE)
                self._parsers["javascript"] = js_parser
                self._parsers["jsx"] = js_parser

                # TypeScript
                TS_LANGUAGE = Language(tree_sitter_typescript.language_typescript())
                ts_parser = Parser(TS_LANGUAGE)
                self._parsers["typescript"] = ts_parser
                self._parsers["tsx"] = ts_parser
            except ImportError:
                # tree-sitter não disponível, usa fallback textual
                self._parsers = {}

    def diff(
        self,
        codigo_antigo: str,
        codigo_novo: str,
        linguagem: str = "python",
        arquivo: str = "",
    ) -> "DiffSemantico":
        """Calcula diff semântico entre duas versões."""

        if linguagem == "python":
            return self._diff_python(codigo_antigo, codigo_novo, arquivo)
        elif linguagem in {"javascript", "typescript"}:
            return self._diff_js_ts(codigo_antigo, codigo_novo, arquivo)
        else:
            # Fallback: diff textual
            return self._diff_textual(codigo_antigo, codigo_novo, arquivo)

    def _diff_python(
        self,
        codigo_antigo: str,
        codigo_novo: str,
        arquivo: str,
    ) -> "DiffSemantico":
        """Diff semântico para Python usando AST."""
        try:
            tree_antigo = ast.parse(codigo_antigo)
            tree_novo = ast.parse(codigo_novo)
        except SyntaxError:
            return self._diff_textual(codigo_antigo, codigo_novo, arquivo)

        # Extrai símbolos
        simbolos_antigos = self._extrair_simbolos_python(tree_antigo, codigo_antigo)
        simbolos_novos = self._extrair_simbolos_python(tree_novo, codigo_novo)

        # Compara
        mudancas = self._comparar_simbolos(simbolos_antigos, simbolos_novos, arquivo)

        return DiffSemantico(
            mudancas=mudancas,
            estatisticas=self._calcular_estatisticas(mudancas),
            arquivos_afetados=[arquivo] if mudancas else [],
        )

    def _extrair_simbolos_python(self, tree: ast.AST, source_code: str) -> Dict[str, Dict[str, Any]]:
        """Extrai símbolos (funções, classes, variáveis) da AST."""
        simbolos: Dict[str, Dict[str, Any]] = {}

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                simbolos[node.name] = {
                    "tipo": "function",
                    "linha_inicio": node.lineno,
                    "linha_fim": node.end_lineno or node.lineno,
                    "codigo": ast.get_source_segment(source_code, node) or "",
                }
            elif isinstance(node, ast.ClassDef):
                simbolos[node.name] = {
                    "tipo": "class",
                    "linha_inicio": node.lineno,
                    "linha_fim": node.end_lineno or node.lineno,
                    "codigo": ast.get_source_segment(source_code, node) or "",
                }
        return simbolos

    def _comparar_simbolos(
        self,
        antigos: Dict[str, Dict[str, Any]],
        novos: Dict[str, Dict[str, Any]],
        arquivo: str,
    ) -> List[MudancaSemantica]:
        """Compara símbolos Python e detecta mudanças."""
        mudancas = []
        todos_nomes = set(antigos.keys()) | set(novos.keys())

        for nome in todos_nomes:
            antigo = antigos.get(nome)
            novo = novos.get(nome)

            if antigo is None and novo is not None:
                # Adicionado
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.ADICIONADO,
                    node_type="function",
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=novo.get("linha_inicio", 0),
                    linha_fim=novo.get("linha_fim", 0),
                    codigo_novo=novo.get("codigo", ""),
                    descricao=f"Função '{nome}' adicionada",
                ))
            elif novo is None and antigo is not None:
                # Removido
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.REMOVIDO,
                    node_type="function",
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=antigo.get("linha_inicio", 0),
                    linha_fim=antigo.get("linha_fim", 0),
                    codigo_antigo=antigo.get("codigo", ""),
                    descricao=f"Função '{nome}' removida",
                ))
            elif antigo is not None and novo is not None:
                # Modificado - verifica se mudou
                if self._simbolos_diferentes(antigo, novo):
                    mudancas.append(MudancaSemantica(
                        tipo=TipoMudanca.MODIFICADO,
                        node_type="function",
                        nome=nome,
                        arquivo=arquivo,
                        linha_inicio=novo.get("linha_inicio", antigo.get("linha_inicio", 0)),
                        linha_fim=novo.get("linha_fim", antigo.get("linha_fim", 0)),
                        codigo_antigo=antigo.get("codigo", ""),
                        codigo_novo=novo.get("codigo", ""),
                        descricao=f"Função '{nome}' modificada",
                    ))

        return mudancas

    def _simbolos_diferentes(self, a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        """Verifica se dois símbolos Python são diferentes."""
        if a.get("tipo") != b.get("tipo"):
            return True
        if "codigo" in a and "codigo" in b:
            if a["codigo"] != b["codigo"]:
                return True
        return False

    def _diff_js_ts(self, antigo: str, novo: str, arquivo: str) -> "DiffSemantico":
        """Diff para JavaScript/TypeScript usando tree-sitter quando disponível."""
        # Determina a linguagem pela extensão
        linguagem = "javascript"
        if arquivo.endswith(".ts") or arquivo.endswith(".tsx"):
            linguagem = "typescript"
        elif arquivo.endswith(".jsx"):
            linguagem = "javascript"

        # Usa tree-sitter se disponível
        if linguagem in self._parsers:
            return self._diff_tree_sitter(antigo, novo, arquivo, linguagem)

        # Fallback para diff textual
        return self._diff_textual(antigo, novo, arquivo)

    def _diff_tree_sitter(self, antigo: str, novo: str, arquivo: str, linguagem: str) -> "DiffSemantico":
        """Diff semântico usando tree-sitter para JavaScript/TypeScript."""
        from tree_sitter import Parser, Language

        parser = self._parsers[linguagem]

        try:
            tree_antigo = parser.parse(antigo.encode("utf-8"))
            tree_novo = parser.parse(novo.encode("utf-8"))
        except Exception:
            return self._diff_textual(antigo, novo, arquivo)

        # Se a gramática devolver uma estrutura inesperada, mantém o diff textual disponível.
        try:
            simbolos_antigos = self._extrair_simbolos_ts(tree_antigo, antigo, linguagem)
            simbolos_novos = self._extrair_simbolos_ts(tree_novo, novo, linguagem)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Falha no diff estrutural; a usar diff textual")
            return self._diff_textual(antigo, novo, arquivo)

        # Compara
        mudancas = self._comparar_simbolos_ts(simbolos_antigos, simbolos_novos, arquivo, linguagem)

        return DiffSemantico(
            mudancas=mudancas,
            estatisticas=self._calcular_estatisticas(mudancas),
            arquivos_afetados=[arquivo] if mudancas else [],
        )

    def _extrair_simbolos_ts(self, tree: Any, codigo: str, linguagem: str) -> Dict[str, Dict[str, Any]]:
        """Extrai símbolos da AST; offsets tree-sitter são bytes UTF-8."""
        simbolos: Dict[str, Dict[str, Any]] = {}
        dados = codigo.encode("utf-8")
        funcoes = {"function_declaration", "generator_function_declaration", "method_definition"}
        classes = {"class_declaration", "abstract_class_declaration"}
        tipos_ts = {"interface_declaration": "interface", "type_alias_declaration": "type"}
        valores_anonimos = {"arrow_function", "function_expression", "function", "generator_function"}

        def texto(node: Any) -> str:
            return dados[node.start_byte:node.end_byte].decode("utf-8", errors="replace")

        def visitar(node: Any, prefixo: str = "") -> None:
            tipo: Optional[str] = None
            nome: Optional[str] = None
            if node.type in funcoes:
                tipo = "method" if node.type == "method_definition" else "function"
                campo = node.child_by_field_name("name")
                nome = texto(campo) if campo is not None else None
            elif node.type in classes:
                tipo = "class"
                campo = node.child_by_field_name("name")
                nome = texto(campo) if campo is not None else None
            elif node.type in tipos_ts:
                tipo = tipos_ts[node.type]
                campo = node.child_by_field_name("name")
                nome = texto(campo) if campo is not None else None
            elif node.type == "variable_declarator":
                valor = node.child_by_field_name("value")
                campo = node.child_by_field_name("name")
                if campo is not None and valor is not None and valor.type in valores_anonimos:
                    tipo, nome = "function", texto(campo)
                elif campo is not None and valor is not None and valor.type == "class":
                    tipo, nome = "class", texto(campo)

            novo_prefixo = prefixo
            if tipo is not None and nome:
                qualificado = f"{prefixo}{nome}"
                chave = qualificado
                sufixo = 2
                while chave in simbolos:
                    chave = f"{qualificado}#{sufixo}"
                    sufixo += 1
                simbolos[chave] = {
                    "tipo": tipo,
                    "linha_inicio": node.start_point[0] + 1,
                    "linha_fim": node.end_point[0] + 1,
                    "codigo": texto(node),
                }
                if tipo in {"class", "function", "method"}:
                    novo_prefixo = f"{qualificado}."

            for child in node.children:
                visitar(child, novo_prefixo)

        visitar(tree.root_node)
        return simbolos

    def _comparar_simbolos_ts(
        self,
        antigos: Dict[str, Dict[str, Any]],
        novos: Dict[str, Dict[str, Any]],
        arquivo: str,
        linguagem: str,
    ) -> List[MudancaSemantica]:
        """Compara símbolos TypeScript/JavaScript e detecta mudanças."""
        mudancas: List[MudancaSemantica] = []
        todos_nomes = set(antigos.keys()) | set(novos.keys())

        for nome in todos_nomes:
            ant = antigos.get(nome)
            nov = novos.get(nome)

            if ant is None and nov is not None:
                # Adicionado
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.ADICIONADO,
                    node_type=nov.get("tipo", "unknown"),
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=nov.get("linha_inicio", 0),
                    linha_fim=nov.get("linha_fim", 0),
                    codigo_novo=nov.get("codigo", ""),
                    descricao=f"{nov.get('tipo', 'símbolo')} '{nome}' adicionado",
                ))
            elif nov is None and ant is not None:
                # Removido
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.REMOVIDO,
                    node_type=ant.get("tipo", "unknown"),
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=ant.get("linha_inicio", 0),
                    linha_fim=ant.get("linha_fim", 0),
                    codigo_antigo=ant.get("codigo", ""),
                    descricao=f"{ant.get('tipo', 'símbolo')} '{nome}' removido",
                ))
            elif ant is not None and nov is not None:
                # Modificado - verifica se mudou
                if self._simbolos_diferentes_ts(ant, nov):
                    mudancas.append(MudancaSemantica(
                        tipo=TipoMudanca.MODIFICADO,
                        node_type=nov.get("tipo", ant.get("tipo", "unknown")),
                        nome=nome,
                        arquivo=arquivo,
                        linha_inicio=nov.get("linha_inicio", ant.get("linha_inicio", 0)),
                        linha_fim=nov.get("linha_fim", ant.get("linha_fim", 0)),
                        codigo_antigo=ant.get("codigo", ""),
                        codigo_novo=nov.get("codigo", ""),
                        descricao=f"{ant.get('tipo', 'símbolo')} '{nome}' modificado",
                    ))

        return mudancas

    def _simbolos_diferentes_ts(self, a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        """Verifica se dois símbolos TypeScript/JS são diferentes."""
        if a.get("tipo") != b.get("tipo"):
            return True
        if "codigo" in a and "codigo" in b:
            if a["codigo"] != b["codigo"]:
                return True
        return False

    def _diff_textual(self, antigo: str, novo: str, arquivo: str) -> "DiffSemantico":
        """Fallback: diff textual simples."""
        diff = list(difflib.unified_diff(
            antigo.splitlines(keepends=True),
            novo.splitlines(keepends=True),
            fromfile="antigo",
            tofile="novo",
        ))

        mudancas = []
        if diff:
            old_lines = antigo.splitlines()
            new_lines = novo.splitlines()
            linha_inicio = 1
            linha_fim = max(len(old_lines), len(new_lines))

            mudancas.append(MudancaSemantica(
                tipo=TipoMudanca.MODIFICADO,
                node_type="text",
                nome=arquivo,
                arquivo=arquivo,
                linha_inicio=linha_inicio,
                linha_fim=linha_fim,
                codigo_antigo=antigo,
                codigo_novo=novo,
                descricao="Mudança textual detectada",
            ))

        return DiffSemantico(
            mudancas=mudancas,
            estatisticas=self._calcular_estatisticas(mudancas),
            arquivos_afetados=[arquivo] if mudancas else [],
        )

    def _calcular_estatisticas(self, mudancas: List[MudancaSemantica]) -> Dict[str, int]:
        stats: Dict[str, int] = {t.value: 0 for t in TipoMudanca}
        for m in mudancas:
            stats[m.tipo.value] += 1
        return stats
