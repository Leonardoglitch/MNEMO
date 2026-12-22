"""TestGeneratorAgent - Geração de testes."""

from __future__ import annotations

import ast
import json
import re
import subprocess
from collections import defaultdict
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from datetime import datetime

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class TestCase:
    """Caso de teste gerado."""
    nome: str
    codigo: str
    tipo: str  # unit, integration, property, mutation
    funcao_alvo: str
    arquivo_alvo: str
    fixtures: List[str] = field(default_factory=list)
    markers: List[str] = field(default_factory=list)


@dataclass
class CoverageGap:
    """Gap de cobertura."""
    arquivo: str
    funcao: str
    linha_inicio: int
    linha_fim: int
    tipo_gap: str  # branch, line, condition
    descricao: str


class TestGeneratorAgent(SpecializedAgent):
    """Agente especializado em geração de testes."""

    __test__ = False

    @property
    def agent_id(self) -> str:
        return "test_generator"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "analyze_code_for_tests",
            "generate_unit_tests",
            "generate_integration_tests",
            "generate_property_tests",
            "find_coverage_gaps",
            "mutate_tests",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._test_templates = self._init_templates()

    def _init_templates(self) -> Dict[str, str]:
        """Templates de testes."""
        return {
            "unit_pytest": '''def test_{nome}({fixtures}):
    """Test {descricao}."""
    # Arrange
    {arrange}
    
    # Act
    {act}
    
    # Assert
    {asserts}
''',
            "unit_unittest": '''class Test{nome}(unittest.TestCase):
    def test_{nome}(self):
        """Test {descricao}."""
        # Arrange
        {arrange}
        
        # Act
        {act}
        
        # Assert
        {asserts}
''',
            "property_test": '''@given({strategies})
@settings(max_examples=100)
def test_{nome}_property({params}):
    """Property-based test: {propriedade}."""
    # Act
    resultado = {funcao}({args})
    
    # Assert - propriedade
    assert {propriedade_assert}
''',
            "integration_test": '''@pytest.mark.integration
def test_{nome}_integration({fixtures}):
    """Integration test: {descricao}."""
    # Setup
    {setup}
    
    # Execute
    {execute}
    
    # Verify
    {verify}
    
    # Cleanup
    {cleanup}
''',
        }

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa geração de testes."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "generate")  # generate, coverage, property, mutate
        
        metricas = {"action": action}

        try:
            if action == "generate":
                result = await self._generate_tests(input_data, seco=task.dry_run)
            elif action == "coverage":
                result = await self._analyze_coverage(input_data, seco=task.dry_run)
            elif action == "property":
                result = await self._generate_property_tests(input_data)
            elif action == "mutate":
                result = await self._mutation_testing(input_data, seco=task.dry_run)
            elif action == "integration":
                result = await self._generate_integration_tests(input_data)
            else:
                raise ValueError(f"Ação desconhecida: {action}")

            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
            metricas.update(result.get("metricas", {}))
            
            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="completed",
                output=result,
                metricas=metricas,
                tempo_ms=tempo_ms,
            )

        except Exception as e:
            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="failed",
                output={},
                erro=str(e),
                tempo_ms=tempo_ms,
            )

    async def _generate_tests(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Gera testes unitários para código."""
        codebase_path = input_data.get("codebase_path", ".")
        target_files = input_data.get("files", [])
        framework = input_data.get("framework", "pytest")  # pytest, unittest
        test_types = input_data.get("types", ["unit"])  # unit, edge_cases, error_cases
        output_dir = input_data.get("output_dir", "tests/generated")

        all_tests = []
        metricas = {
            "arquivos_analisados": 0,
            "funcoes_encontradas": 0,
            "testes_gerados": 0,
            "por_tipo": defaultdict(int),
        }

        root = Path(codebase_path).resolve()
        files_to_process = target_files if target_files else \
            [str(f) for f in root.rglob("*.py") if "__pycache__" not in str(f)]

        for filepath in files_to_process:
            source_path = Path(filepath).resolve()
            source_path.relative_to(root)
            try:
                content = source_path.read_text(encoding="utf-8")
                metricas["arquivos_analisados"] += 1
                
                tests = self._gerar_testes_arquivo(filepath, content, framework, test_types)
                all_tests.extend(tests)
                metricas["funcoes_encontradas"] += len(set(t.funcao_alvo for t in tests))
                for t in tests:
                    metricas["por_tipo"][t.tipo] += 1
            except Exception:
                pass

        metricas["testes_gerados"] = len(all_tests)

        # Salva testes se output_dir especificado
        saved_files = []
        if output_dir and all_tests and not seco:
            destino = (root / output_dir).resolve() if not Path(output_dir).is_absolute() else Path(output_dir).resolve()
            destino.relative_to(root)
            saved_files = self._salvar_testes(all_tests, str(destino), framework)

        return {
            "output": {
                "tests": [t.__dict__ for t in all_tests],
                "saved_files": saved_files,
                "dry_run": seco,
                "summary": self._gerar_resumo_testes(all_tests),
            },
            "metricas": dict(metricas),
        }

    def _gerar_testes_arquivo(
        self, 
        filepath: str, 
        content: str, 
        framework: str, 
        test_types: List[str]
    ) -> List[TestCase]:
        """Gera testes para um arquivo."""
        tests = []
        
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return tests

        # Extrai funções e classes públicas
        targets = self._extrair_targets(tree)
        
        for target in targets:
            if target["tipo"] == "funcao":
                func_tests = self._gerar_testes_funcao(
                    filepath, content, target, framework, test_types
                )
                tests.extend(func_tests)
            elif target["tipo"] == "classe":
                class_tests = self._gerar_testes_classe(
                    filepath, content, target, framework, test_types
                )
                tests.extend(class_tests)

        return tests

    def _extrair_targets(self, tree: ast.AST) -> List[Dict]:
        """Extrai funções/classes que devem ser testadas."""
        targets = []
        
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Só funções públicas (não começam com _)
                if not node.name.startswith("_"):
                    targets.append({
                        "tipo": "funcao",
                        "nome": node.name,
                        "linha": node.lineno,
                        "args": [a.arg for a in node.args.args if a.arg not in ("self", "cls")],
                        "returns": ast.unparse(node.returns) if node.returns else None,
                        "docstring": ast.get_docstring(node),
                        "complexidade": self._calcular_complexidade(node),
                    })
            elif isinstance(node, ast.ClassDef):
                if not node.name.startswith("_"):
                    # Métodos públicos da classe
                    methods = []
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            if not item.name.startswith("_") or item.name in ("__init__", "__str__", "__repr__"):
                                methods.append(item.name)
                    
                    targets.append({
                        "tipo": "classe",
                        "nome": node.name,
                        "linha": node.lineno,
                        "metodos": methods,
                        "bases": [ast.unparse(b) if hasattr(ast, 'unparse') else str(b) for b in node.bases],
                    })

        return targets

    def _gerar_testes_funcao(
        self,
        filepath: str,
        content: str,
        target: Dict,
        framework: str,
        test_types: List[str],
    ) -> List[TestCase]:
        """Gera testes para uma função."""
        tests = []
        func_name = target["nome"]
        args = target["args"]
        docstring = target["docstring"] or f"Test {func_name}"
        
        # Gera testes por tipo
        if "unit" in test_types:
            tests.append(self._criar_teste_basico(filepath, func_name, args, framework, docstring))
            tests.append(self._criar_teste_tipos(filepath, func_name, args, framework))
        
        if "edge_cases" in test_types:
            tests.append(self._criar_teste_edge_cases(filepath, func_name, args, framework))
        
        if "error_cases" in test_types:
            tests.append(self._criar_teste_erros(filepath, func_name, args, framework))

        return tests

    def _criar_teste_basico(self, filepath: str, func_name: str, args: List[str], framework: str, docstring: str) -> TestCase:
        """Cria teste básico happy path."""
        if framework == "pytest":
            fixtures = ", ".join(args) if args else ""
            arrange = "\n    ".join([f"{arg} = create_{arg}()  # TODO: implement fixture" for arg in args]) if args else "pass"
            act = f"result = {func_name}({', '.join(args)})"
            asserts = "assert result is not None  # TODO: add specific assertions"
            
            codigo = self._test_templates["unit_pytest"].format(
                nome=f"{func_name}_happy_path",
                fixtures=fixtures,
                descricao=docstring[:80],
                arrange=arrange,
                act=act,
                asserts=asserts,
            )
        else:
            codigo = self._test_templates["unit_unittest"].format(
                nome=f"{func_name}_happy_path",
                descricao=docstring[:80],
                arrange=arrange if 'arrange' in locals() else "pass",
                act=act if 'act' in locals() else "pass",
                asserts=asserts if 'asserts' in locals() else "pass",
            )

        return TestCase(
            nome=f"test_{func_name}_happy_path",
            codigo=codigo,
            tipo="unit",
            funcao_alvo=func_name,
            arquivo_alvo=filepath,
            fixtures=args,
            markers=["unit"],
        )

    def _criar_teste_tipos(self, filepath: str, func_name: str, args: List[str], framework: str) -> TestCase:
        """Cria teste de validação de tipos."""
        # Simplificado - em produção usaria type hints
        if framework == "pytest":
            codigo = f'''def test_{func_name}_tipos():
    """Testa validação de tipos de entrada."""
    # TODO: Adicionar testes com tipos inválidos
    with pytest.raises(TypeError):
        {func_name}(*["invalid"] * {len(args)})
'''
        else:
            codigo = f'''    def test_{func_name}_tipos(self):
        """Testa validação de tipos de entrada."""
        with self.assertRaises(TypeError):
            {func_name}(*["invalid"] * {len(args)})
'''

        return TestCase(
            nome=f"test_{func_name}_tipos",
            codigo=codigo,
            tipo="unit",
            funcao_alvo=func_name,
            arquivo_alvo=filepath,
            markers=["unit", "types"],
        )

    def _criar_teste_edge_cases(self, filepath: str, func_name: str, args: List[str], framework: str) -> TestCase:
        """Cria testes de edge cases."""
        edge_cases = [
            "None",
            "[]",
            "{}",
            "''",
            "0",
            "-1",
        ]
        
        if framework == "pytest":
            cases = "\n".join([f'    {func_name}(*[{case}] * {len(args)})  # TODO: assert expected' for case in edge_cases])
            codigo = f'''@pytest.mark.parametrize("input_val", {edge_cases})
def test_{func_name}_edge_cases(input_val):
    """Testa edge cases."""
    # TODO: Implementar validações específicas
    result = {func_name}(*[input_val] * {len(args)})
    assert result is not None
'''
        else:
            codigo = f'''    def test_{func_name}_edge_cases(self):
        """Testa edge cases."""
        for val in {edge_cases}:
            with self.subTest(val=val):
                result = {func_name}(*[val] * {len(args)})
                self.assertIsNotNone(result)
'''

        return TestCase(
            nome=f"test_{func_name}_edge_cases",
            codigo=codigo,
            tipo="unit",
            funcao_alvo=func_name,
            arquivo_alvo=filepath,
            markers=["unit", "edge_cases"],
        )

    def _criar_teste_erros(self, filepath: str, func_name: str, args: List[str], framework: str) -> TestCase:
        """Cria testes de tratamento de erros."""
        if framework == "pytest":
            codigo = f'''def test_{func_name}_erros():
    """Testa tratamento de erros."""
    # TODO: Identificar exceções esperadas
    with pytest.raises(ValueError):
        {func_name}(*["invalid_input"] * {len(args)})
    
    with pytest.raises(TypeError):
        {func_name}(*[None] * {len(args)})
'''
        else:
            codigo = f'''    def test_{func_name}_erros(self):
        """Testa tratamento de erros."""
        with self.assertRaises(ValueError):
            {func_name}(*["invalid_input"] * {len(args)})
        
        with self.assertRaises(TypeError):
            {func_name}(*[None] * {len(args)})
'''

        return TestCase(
            nome=f"test_{func_name}_erros",
            codigo=codigo,
            tipo="unit",
            funcao_alvo=func_name,
            arquivo_alvo=filepath,
            markers=["unit", "error_handling"],
        )

    def _gerar_testes_classe(
        self,
        filepath: str,
        content: str,
        target: Dict,
        framework: str,
        test_types: List[str],
    ) -> List[TestCase]:
        """Gera testes para uma classe."""
        tests = []
        class_name = target["nome"]
        methods = target["metodos"]
        
        # Teste de instânciação
        if "__init__" in methods:
            if framework == "pytest":
                codigo = f'''def test_{class_name}_init():
    """Testa instânciação de {class_name}."""
    # TODO: Fornecer argumentos necessários
    instance = {class_name}()  # ou com args
    assert instance is not None
    assert isinstance(instance, {class_name})
'''
            else:
                codigo = f'''    def test_{class_name}_init(self):
        """Testa instânciação de {class_name}."""
        instance = {class_name}()
        self.assertIsNotNone(instance)
        self.assertIsInstance(instance, {class_name})
'''
            
            tests.append(TestCase(
                nome=f"test_{class_name}_init",
                codigo=codigo,
                tipo="unit",
                funcao_alvo="__init__",
                arquivo_alvo=filepath,
                markers=["unit", "init"],
            ))

        # Testes para métodos públicos
        for method in methods:
            if method != "__init__":
                method_tests = self._gerar_testes_funcao(
                    filepath, content, {
                        "nome": method,
                        "args": ["self"],  # Simplificado
                        "docstring": f"Test {class_name}.{method}",
                    }, framework, test_types)
                tests.extend(method_tests)

        return tests

    def _calcular_complexidade(self, node: ast.AST) -> int:
        """Calcula complexidade ciclomática."""
        complexity = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.While, ast.For, ast.ExceptHandler,
                                  ast.With, ast.Assert, ast.BoolOp, ast.Try)):
                complexity += 1
        return complexity

    def _salvar_testes(self, tests: List[TestCase], output_dir: str, framework: str) -> List[str]:
        """Salva testes em arquivos."""
        saved = []
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Agrupa por arquivo alvo
        by_file = defaultdict(list)
        for t in tests:
            by_file[t.arquivo_alvo].append(t)

        for arquivo_alvo, file_tests in by_file.items():
            # Nome do arquivo de teste
            rel_path = Path(arquivo_alvo)
            test_filename = f"test_{rel_path.stem}.py"
            test_filepath = output_path / test_filename
            if test_filepath.exists():
                raise FileExistsError(f"O teste já existe e não será substituído: {test_filepath}")

            # Header
            if framework == "pytest":
                header = "import pytest\nfrom unittest.mock import Mock, patch\n\n"
                imports = set()
                for t in file_tests:
                    imports.add(f"from {rel_path.with_suffix('').as_posix().replace('/', '.')} import {t.funcao_alvo}")
                header += "\n".join(sorted(imports)) + "\n\n"
            else:
                header = "import unittest\n\n"
                imports = set()
                for t in file_tests:
                    imports.add(f"from {rel_path.with_suffix('').as_posix().replace('/', '.')} import {t.funcao_alvo}")
                header += "\n".join(sorted(imports)) + "\n\n"

            content = header + "\n\n".join(t.codigo for t in file_tests)
            test_filepath.write_text(content, encoding="utf-8")
            saved.append(str(test_filepath))

        return saved

    def _gerar_resumo_testes(self, tests: List[TestCase]) -> str:
        """Gera resumo dos testes gerados."""
        by_type = defaultdict(int)
        by_file = defaultdict(int)
        for t in tests:
            by_type[t.tipo] += 1
            by_file[t.arquivo_alvo] += 1

        lines = [
            f"# Resumo de Testes Gerados",
            f"**Total:** {len(tests)} testes",
            f"**Arquivos cobertos:** {len(by_file)}",
            "",
            "## Por Tipo",
        ]
        for tipo, count in by_type.items():
            lines.append(f"- {tipo}: {count}")

        lines.append("\n## Por Arquivo")
        for arquivo, count in sorted(by_file.items()):
            lines.append(f"- {arquivo}: {count}")

        return "\n".join(lines)

    async def _analyze_coverage(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Analisa gaps de cobertura com cwd validado e perfil registado."""
        from mnemo.agentes.test_profiles import (
            executar_perfil,
            raiz_agentes,
            resolver_na_raiz,
        )

        coverage_file = input_data.get("coverage_file", "coverage.xml")
        codebase_path = input_data.get("codebase_path", ".")

        gaps = []
        erro: Optional[str] = None
        metricas = {"gaps_encontrados": 0, "arquivos_sem_cobertura": 0}

        # A raiz permitida é fixa (configuração do servidor), nunca o caminho do
        # pedido: caso contrário qualquer diretório seria "permitido".
        try:
            raiz = raiz_agentes()
            destino = resolver_na_raiz(codebase_path, raiz)
            resultado = executar_perfil(
                "pytest_cov",
                cwd=destino,
                timeout=120,
                raiz_permitida=raiz,
                seco=seco,
            )
            if resultado["returncode"] == 0 and not resultado.get("seco"):
                # O relatório é lido do diretório de trabalho, dentro da raiz.
                gaps = self._parse_coverage_xml(
                    str(resolver_na_raiz(destino / coverage_file, raiz))
                )
        except ValueError as exc:
            erro = str(exc)
        except subprocess.TimeoutExpired:
            erro = "Timeout na análise de cobertura"

        metricas["gaps_encontrados"] = len(gaps)

        return {
            "output": {
                "gaps": [g.__dict__ for g in gaps],
                "sugestoes": self._sugerir_testes_para_gaps(gaps),
                **({"erro": erro} if erro else {}),
            },
            "metricas": metricas,
        }

    def _parse_coverage_xml(self, coverage_file: str) -> List[CoverageGap]:
        """Parseia coverage.xml para encontrar gaps."""
        gaps = []
        try:
            import xml.etree.ElementTree as ET
            tree = ET.parse(coverage_file)
            root = tree.getroot()

            for package in root.findall(".//package"):
                for cls in package.findall(".//class"):
                    filename = cls.get("filename", "")
                    for method in cls.findall(".//method"):
                        name = method.get("name", "")
                        for line in method.findall(".//line"):
                            hits = int(line.get("hits", "0"))
                            number = int(line.get("number", "0"))
                            if hits == 0:
                                gaps.append(CoverageGap(
                                    arquivo=filename,
                                    funcao=name,
                                    linha_inicio=number,
                                    linha_fim=number,
                                    tipo_gap="line",
                                    descricao=f"Linha {number} não coberta em {name}",
                                ))
        except Exception:
            pass
        return gaps

    def _sugerir_testes_para_gaps(self, gaps: List[CoverageGap]) -> List[Dict]:
        """Sugere testes para gaps."""
        sugestoes = []
        for gap in gaps[:20]:
            sugestoes.append({
                "arquivo": gap.arquivo,
                "funcao": gap.funcao,
                "linha": gap.linha_inicio,
                "sugestao": f"Adicionar teste para cobrir linha {gap.linha_inicio} em {gap.funcao}",
            })
        return sugestoes

    async def _generate_property_tests(self, input_data: Dict) -> Dict[str, Any]:
        """Gera testes property-based (Hypothesis)."""
        codebase_path = input_data.get("codebase_path", ".")
        target_files = input_data.get("files", [])

        tests = []
        metricas = {"property_tests_gerados": 0}

        files_to_process = target_files if target_files else \
            [str(f) for f in Path(codebase_path).rglob("*.py") if "__pycache__" not in str(f)]

        for filepath in files_to_process:
            try:
                content = Path(filepath).read_text(encoding="utf-8")
                file_tests = self._gerar_property_tests_arquivo(filepath, content)
                tests.extend(file_tests)
            except Exception:
                pass

        metricas["property_tests_gerados"] = len(tests)

        return {
            "output": {
                "tests": [t.__dict__ for t in tests],
            },
            "metricas": metricas,
        }

    def _gerar_property_tests_arquivo(self, filepath: str, content: str) -> List[TestCase]:
        """Gera testes property-based para arquivo."""
        tests = []
        
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return tests

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    # Verifica se função é pura (sem side effects óbvios)
                    if self._eh_funcao_pura(node):
                        prop_test = self._criar_property_test(filepath, node)
                        if prop_test:
                            tests.append(prop_test)

        return tests

    def _eh_funcao_pura(self, node: ast.FunctionDef) -> bool:
        """Heurística para detectar função pura."""
        # Verifica se não modifica estado global, não faz I/O
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                if isinstance(child.func, ast.Attribute):
                    attr = child.func.attr
                    if attr in ["write", "print", "send", "execute", "commit", "save", "delete", "update"]:
                        return False
                elif isinstance(child.func, ast.Name):
                    if child.func.id in ["print", "open", "input", "exit"]:
                        return False
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                return False
        return True

    def _criar_property_test(self, filepath: str, node: ast.FunctionDef) -> Optional[TestCase]:
        """Cria teste property-based para função pura."""
        func_name = node.name
        args = [a.arg for a in node.args.args if a.arg not in ("self", "cls")]
        
        if not args:
            return None

        # Infere estratégias baseadas em nomes/tipos
        strategies = []
        for arg in args:
            if "id" in arg.lower() or "index" in arg.lower():
                strategies.append(f"{arg}=st.integers(min_value=0, max_value=1000)")
            elif "name" in arg.lower() or "text" in arg.lower() or "str" in arg.lower():
                strategies.append(f"{arg}=st.text(min_size=1, max_size=100)")
            elif "email" in arg.lower():
                strategies.append(f"{arg}=st.emails()")
            elif "url" in arg.lower():
                strategies.append(f"{arg}=st.urls()")
            elif "date" in arg.lower() or "time" in arg.lower():
                strategies.append(f"{arg}=st.dates()")
            elif "list" in arg.lower() or "items" in arg.lower() or "seq" in arg.lower():
                strategies.append(f"{arg}=st.lists(st.integers(), min_size=0, max_size=10)")
            else:
                strategies.append(f"{arg}=st.integers()")

        strategies_str = ", ".join(strategies)
        params = ", ".join(args)
        
        # Propriedade genérica: idempotência para funções determinísticas
        codigo = f'''from hypothesis import given, settings, strategies as st

@given({strategies_str})
@settings(max_examples=100)
def test_{func_name}_idempotente({params}):
    """Property test: {func_name} é idempotente para entradas válidas."""
    # Act
    resultado1 = {func_name}({params})
    resultado2 = {func_name}({params})
    
    # Assert - idempotência
    assert resultado1 == resultado2

@given({strategies_str})
@settings(max_examples=100)
def test_{func_name}_deterministico({params}):
    """Property test: {func_name} é determinístico."""
    resultado1 = {func_name}({params})
    resultado2 = {func_name}({params})
    assert resultado1 == resultado2
'''

        return TestCase(
            nome=f"test_{func_name}_property",
            codigo=codigo,
            tipo="property",
            funcao_alvo=func_name,
            arquivo_alvo=filepath,
            markers=["property", "hypothesis"],
        )

    async def _mutation_testing(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Executa mutation testing com alvo validado (nunca paths livres do pedido)."""
        alvo = str(input_data.get("codebase_path", "."))
        if seco or ".." in alvo or Path(alvo).is_absolute() or any(c in alvo for c in "\x00\n\r"):
            return {
                "output": {"mutmut_output": "", "mutmut_errors": "Alvo inválido ou seco", "seco": seco},
                "metricas": {"mutation_testing_executado": False},
            }

        try:
            result = subprocess.run(
                ["mutmut", "run", "--paths-to-mutate", alvo],
                cwd=alvo,
                capture_output=True, text=True, timeout=300
            )
            return {
                "output": {"mutmut_output": result.stdout, "mutmut_errors": result.stderr, "seco": False},
                "metricas": {"mutation_testing_executado": result.returncode == 0},
            }
        except Exception as exc:
            return {
                "output": {"mutmut_output": "", "mutmut_errors": str(exc), "seco": False},
                "metricas": {"mutation_testing_executado": False},
            }

    async def _generate_integration_tests(self, input_data: Dict) -> Dict[str, Any]:
        """Gera testes de integração."""
        api_spec = input_data.get("api_spec", {})
        base_url = input_data.get("base_url", "http://localhost:8000")

        tests = []
        metricas = {"integration_tests_gerados": 0}

        # Gera a partir de especificação OpenAPI
        if api_spec:
            for path, methods in api_spec.get("paths", {}).items():
                for method, details in methods.items():
                    test = self._criar_teste_integracao(path, method, details, base_url)
                    tests.append(test)

        metricas["integration_tests_gerados"] = len(tests)

        return {
            "output": {"tests": [t.__dict__ for t in tests]},
            "metricas": metricas,
        }

    def _criar_teste_integracao(self, path: str, method: str, details: Dict, base_url: str) -> TestCase:
        """Cria teste de integração para endpoint."""
        summary = details.get("summary", f"{method.upper()} {path}")
        
        # Constrói URL com parâmetros
        url = path
        params = []
        for param in details.get("parameters", []):
            if param.get("in") == "path":
                url = url.replace(f"{{{param['name']}}}", f"{{{param['name']}}}")
                params.append(param['name'])
        
        codigo = f'''@pytest.mark.integration
def test_{method}_{path.replace("/", "_").replace("{", "").replace("}", "")}_integration(client):
    """Integration test: {summary}."""
    # Setup
    {', '.join(params)} = create_test_data()  # TODO: implementar fixtures
    
    # Execute
    response = client.{method.lower()}("{url}", {"params": ", ".join(params) if params else ""})
    
    # Verify
    assert response.status_code in [200, 201, 204]
    # TODO: Validar schema de resposta
    
    # Cleanup
    # cleanup_test_data()
'''

        return TestCase(
            nome=f"test_{method}_{path.replace('/', '_').replace('{', '').replace('}', '')}_integration",
            codigo=codigo,
            tipo="integration",
            funcao_alvo=f"{method.upper()} {path}",
            arquivo_alvo="api",
            markers=["integration"],
        )
