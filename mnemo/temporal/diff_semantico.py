"""SemanticDiff - Diff semântico baseado em AST."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple, Set
from dataclasses import dataclass
from enum import Enum
import ast
import difflib
import re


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
    node_type: str           # function, class, variable, etc.
    nome: str                # nome do símbolo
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
        # Nota: Requer tree-sitter instalado
        pass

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
            if isinstance(node, ast.FunctionDef):
                simbolos[node.name] = {
                    "tipo": "function",
                    "linha_inicio": node.lineno,
                    "linha_fim": node.end_lineno,
                    "args": [arg.arg for arg in node.args.args],
                    "returns": ast.get_docstring(node),
                    "decorators": [d.id if isinstance(d, ast.Name) else str(d) for d in node.decorator_list],
                    "codigo": ast.get_source_segment(source_code, node) or "",
                }
            elif isinstance(node, ast.ClassDef):
                simbolos[node.name] = {
                    "tipo": "class",
                    "linha_inicio": node.lineno,
                    "linha_fim": node.end_lineno,
                    "bases": [b.id if isinstance(b, ast.Name) else str(b) for b in node.bases],
                    "metodos": [n.name for n in node.body if isinstance(n, ast.FunctionDef)],
                    "codigo": ast.get_source_segment(source_code, node) or "",
                }
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        simbolos[target.id] = {
                            "tipo": "variable",
                            "linha_inicio": node.lineno,
                            "valor": ast.get_source_segment(source_code, node.value) or "",
                        }
        return simbolos

    def _comparar_simbolos(
        self,
        antigos: Dict[str, Dict[str, Any]],
        novos: Dict[str, Dict[str, Any]],
        arquivo: str,
    ) -> List[MudancaSemantica]:
        """Compara símbolos e detecta mudanças."""
        mudancas: List[MudancaSemantica] = []
        todos_nomes = set(antigos.keys()) | set(novos.keys())
        
        for nome in todos_nomes:
            antigo: Optional[Dict[str, Any]] = antigos.get(nome)
            novo: Optional[Dict[str, Any]] = novos.get(nome)
            
            if antigo is None and novo is not None:
                # Adicionado
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.ADICIONADO,
                    node_type=novo.get("tipo", "unknown"),
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=novo.get("linha_inicio", 0),
                    linha_fim=novo.get("linha_fim", 0),
                    codigo_novo=novo.get("codigo", ""),
                    descricao=f"{novo.get('tipo', 'símbolo')} '{nome}' adicionado",
                ))
            elif novo is None and antigo is not None:
                # Removido
                mudancas.append(MudancaSemantica(
                    tipo=TipoMudanca.REMOVIDO,
                    node_type=antigo.get("tipo", "unknown"),
                    nome=nome,
                    arquivo=arquivo,
                    linha_inicio=antigo.get("linha_inicio", 0),
                    linha_fim=antigo.get("linha_fim", 0),
                    codigo_antigo=antigo.get("codigo", ""),
                    descricao=f"{antigo.get('tipo', 'símbolo')} '{nome}' removido",
                ))
            elif antigo is not None and novo is not None:
                # Modificado - verifica se mudou
                if self._simbolos_diferentes(antigo, novo):
                    mudancas.append(MudancaSemantica(
                        tipo=TipoMudanca.MODIFICADO,
                        node_type=novo.get("tipo", antigo.get("tipo", "unknown")),
                        nome=nome,
                        arquivo=arquivo,
                        linha_inicio=novo.get("linha_inicio", antigo.get("linha_inicio", 0)),
                        linha_fim=novo.get("linha_fim", antigo.get("linha_fim", 0)),
                        codigo_antigo=antigo.get("codigo", ""),
                        codigo_novo=novo.get("codigo", ""),
                        descricao=f"{antigo.get('tipo', 'símbolo')} '{nome}' modificado",
                    ))
        
        return mudancas

    def _simbolos_diferentes(self, a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        """Verifica se dois símbolos são diferentes."""
        # Números de linha não indicam mudança semântica: inserir linhas acima
        # de um símbolo não altera o seu comportamento.
        if a.get("tipo") != b.get("tipo"):
            return True
        if "codigo" in a and "codigo" in b:
            if a["codigo"] != b["codigo"]:
                return True
        return False

    def _diff_js_ts(self, antigo: str, novo: str, arquivo: str) -> "DiffSemantico":
        """Diff para JavaScript/TypeScript."""
        # Fallback para diff textual
        return self._diff_textual(antigo, novo, arquivo)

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
            # Parse the diff to get line numbers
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