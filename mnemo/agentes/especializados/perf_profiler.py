"""PerfProfilerAgent - Análise de performance."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime
from collections import defaultdict

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class PerformanceBottleneck:
    """Gargalo de performance identificado."""
    arquivo: str
    funcao: str
    linha_inicio: int
    linha_fim: int
    tipo: str  # cpu, memory, io, lock, algorithm
    severidade: str  # critical, high, medium, low
    descricao: str
    sugestao: str
    metrica_valor: float
    metrica_unidade: str
    confianca: float


@dataclass
class BenchmarkComparison:
    """Comparação de benchmarks."""
    nome: str
    antes: Dict[str, float]
    depois: Dict[str, float]
    melhoria_percentual: Dict[str, float]
    regressoes: List[str]


class PerfProfilerAgent(SpecializedAgent):
    """Agente especializado em análise de performance."""

    @property
    def agent_id(self) -> str:
        return "perf_profiler"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "analyze_profile",
            "find_bottlenecks",
            "suggest_optimizations",
            "benchmark_comparison",
            "memory_analysis",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._anti_patterns = self._init_anti_patterns()

    def _init_anti_patterns(self) -> List[Dict[str, Any]]:
        """Padrões anti-performance em Python."""
        return [
            {
                "id": "string_concat_loop",
                "name": "String concatenation in loop",
                "pattern": r"for\s+\w+\s+in.*:\s*\n\s*.*\+=\s*[\"']",
                "tipo": "cpu",
                "severidade": "medium",
                "descricao": "Concatenação de strings em loop cria objetos intermediários",
                "sugestao": "Use list.append() + ''.join() ou io.StringIO",
                "metrica": "O(n²) -> O(n)",
            },
            {
                "id": "list_comprehension_vs_loop",
                "name": "Loop where list comprehension would be faster",
                "pattern": r"^\s*result\s*=\s*\[\]\s*\n\s*for\s+\w+\s+in.*:\s*\n\s*result\.append\(",
                "tipo": "cpu",
                "severidade": "low",
                "descricao": "Loop com append pode ser list comprehension",
                "sugestao": "Use list comprehension: [f(x) for x in items]",
                "metrica": "~20-30% faster",
            },
            {
                "id": "global_variable_access",
                "name": "Global variable access in hot path",
                "pattern": r"def\s+\w+\([^)]*\):\s*\n\s*(?:global\s+\w+\s*\n\s*)?\w+\s*[+\-*/]=",
                "tipo": "cpu",
                "severidade": "low",
                "descricao": "Acesso a variáveis globais é mais lento que locais",
                "sugestao": "Copie para variável local no início da função",
                "metrica": "~10-20% faster",
            },
            {
                "id": "repeated_attribute_access",
                "name": "Repeated attribute access in loop",
                "pattern": r"for\s+\w+\s+in.*:\s*\n\s*.*\.\w+\.\w+",
                "tipo": "cpu",
                "severidade": "medium",
                "descricao": "Acesso repetido a atributo aninhado",
                "sugestao": "Cache em variável local: attr = obj.attr; use attr no loop",
                "metrica": "O(n) attribute lookups -> O(1)",
            },
            {
                "id": "inefficient_dict_lookup",
                "name": "Inefficient dict key check",
                "pattern": r"if\s+\w+\s+in\s+\w+\.keys\(\)",
                "tipo": "cpu",
                "severidade": "low",
                "descricao": "dict.keys() cria view desnecessária",
                "sugestao": "Use 'if key in dict:' diretamente",
                "metrica": "O(1) sem overhead",
            },
            {
                "id": "repeated_regex_compile",
                "name": "Repeated regex compilation",
                "pattern": r"re\.(match|search|findall|sub)\s*\(\s*[\"'][^\"']+[\"']",
                "tipo": "cpu",
                "severidade": "medium",
                "descricao": "Regex compilado repetidamente em loop",
                "sugestao": "Compile uma vez: pattern = re.compile(...); use pattern.match()",
                "metrica": "Evita recompilação O(n)",
            },
            {
                "id": "sync_io_in_async",
                "name": "Blocking I/O in async function",
                "pattern": r"async def\s+\w+.*:\s*\n(?:\s*.*\n)*?\s*(?:open|requests\.|urllib\.|time\.sleep)\s*\(",
                "tipo": "io",
                "severidade": "high",
                "descricao": "I/O síncrono bloqueia event loop",
                "sugestao": "Use aiofiles, aiohttp, asyncio.sleep",
                "metrica": "Evita bloqueio de threads",
            },
            {
                "id": "n_plus_one_query",
                "name": "N+1 Query Pattern",
                "pattern": r"for\s+\w+\s+in\s+\w+:\s*\n\s*.*\.(filter|get|query)\s*\(",
                "tipo": "io",
                "severidade": "high",
                "descricao": "Query executada dentro de loop",
                "sugestao": "Use select_related/prefetch_related ou batch loading",
                "metrica": "N queries -> 1-2 queries",
            },
            {
                "id": "large_object_in_loop",
                "name": "Large object creation in loop",
                "pattern": r"for\s+\w+\s+in.*:\s*\n\s*\w+\s*=\s*\[\s*\]\s*\n\s*for",
                "tipo": "memory",
                "severidade": "medium",
                "descricao": "Criação de listas grandes em loop aninhado",
                "sugestao": "Use generator ou pré-aloque",
                "metrica": "Reduz pressão no GC",
            },
        ]

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa análise de performance."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "analyze")  # analyze, profile, compare, memory
        
        metricas = {"action": action}

        try:
            if action == "analyze":
                result = await self._analyze_code_performance(input_data)
            elif action == "profile":
                result = await self._run_profiler(input_data, seco=task.dry_run)
            elif action == "compare":
                result = await self._compare_benchmarks(input_data)
            elif action == "memory":
                result = await self._analyze_memory(input_data, seco=task.dry_run)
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

    async def _analyze_code_performance(self, input_data: Dict) -> Dict[str, Any]:
        """Analisa código para problemas de performance estáticos."""
        codebase_path = input_data.get("codebase_path", ".")
        include_patterns = input_data.get("include", ["*.py"])

        bottlenecks = []
        metricas = {
            "arquivos_analisados": 0,
            "linhas_analisadas": 0,
            "bottlenecks_encontrados": 0,
            "por_tipo": defaultdict(int),
            "por_severidade": defaultdict(int),
        }

        for pattern in include_patterns:
            for filepath in Path(codebase_path).rglob(pattern):
                if "__pycache__" in str(filepath) or ".git" in str(filepath):
                    continue
                try:
                    content = filepath.read_text(encoding="utf-8")
                    metricas["arquivos_analisados"] += 1
                    metricas["linhas_analisadas"] += len(content.splitlines())
                    
                    file_bottlenecks = self._analisar_arquivo_performance(filepath, content)
                    bottlenecks.extend(file_bottlenecks)
                except Exception:
                    pass

        metricas["bottlenecks_encontrados"] = len(bottlenecks)
        for b in bottlenecks:
            metricas["por_tipo"][b.tipo] += 1
            metricas["por_severidade"][b.severidade] += 1

        # Gera sugestões de otimização
        otimizacoes = self._gerar_sugestoes_otimizacao(bottlenecks)

        return {
            "output": {
                "bottlenecks": [b.__dict__ for b in bottlenecks],
                "otimizacoes": otimizacoes,
                "relatorio": self._gerar_relatorio_performance(bottlenecks, metricas),
            },
            "metricas": dict(metricas),
        }

    def _analisar_arquivo_performance(self, filepath: Path, content: str) -> List[PerformanceBottleneck]:
        """Analisa arquivo para gargalos de performance."""
        bottlenecks = []
        linhas = content.splitlines()

        # 1. Padrões anti-performance
        for pattern_info in self._anti_patterns:
            for match in re.finditer(pattern_info["pattern"], content, re.MULTILINE):
                line_no = content[:match.start()].count("\n") + 1
                
                # Tenta extrair nome da função
                func_name = self._encontrar_funcao(content, match.start())
                
                bottlenecks.append(PerformanceBottleneck(
                    arquivo=str(filepath),
                    funcao=func_name or "<module>",
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    tipo=pattern_info["tipo"],
                    severidade=pattern_info["severidade"],
                    descricao=pattern_info["descricao"],
                    sugestao=pattern_info["sugestao"],
                    metrica_valor=0,
                    metrica_unidade=pattern_info.get("metrica", ""),
                    confianca=0.7,
                ))

        # 2. Análise AST para complexidade
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return bottlenecks
            
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Complexidade ciclomática
                complexity = self._calcular_complexidade(node)
                if complexity > 15:
                    bottlenecks.append(PerformanceBottleneck(
                        arquivo=str(filepath),
                        funcao=node.name,
                        linha_inicio=node.lineno,
                        linha_fim=node.end_lineno or node.lineno,
                        tipo="cpu",
                        severidade="medium" if complexity < 30 else "high",
                        descricao=f"Alta complexidade ciclomática ({complexity})",
                        sugestao="Refatore em funções menores, simplifique lógica",
                        metrica_valor=complexity,
                        metrica_unidade="complexidade ciclomática",
                        confianca=0.8,
                    ))

                # Muitos parâmetros
                if len(node.args.args) > 7:
                    bottlenecks.append(PerformanceBottleneck(
                        arquivo=str(filepath),
                        funcao=node.name,
                        linha_inicio=node.lineno,
                        linha_fim=node.lineno,
                        tipo="cpu",
                        severidade="low",
                        descricao=f"Muitos parâmetros ({len(node.args.args)})",
                        sugestao="Considere dataclass ou objeto de configuração",
                        metrica_valor=len(node.args.args),
                        metrica_unidade="parâmetros",
                        confianca=0.6,
                    ))

        # 3. Detecção de loops aninhados profundos
        bottlenecks.extend(self._detectar_loops_aninhados(filepath, content, linhas))

        return bottlenecks

    def _encontrar_funcao(self, content: str, pos: int) -> Optional[str]:
        """Encontra nome da função que contém posição."""
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    start = node.lineno
                    end = node.end_lineno or node.lineno
                    # Converte posição para linha
                    line_no = content[:pos].count("\n") + 1
                    if start <= line_no <= end:
                        return node.name
        except SyntaxError:
            pass
        return None

    def _calcular_complexidade(self, node: ast.AST) -> int:
        """Calcula complexidade ciclomática."""
        complexity = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.While, ast.For, ast.ExceptHandler,
                                  ast.With, ast.Assert, ast.BoolOp, ast.Try)):
                complexity += 1
        return complexity

    def _detectar_loops_aninhados(self, filepath: Path, content: str, linhas: List[str]) -> List[PerformanceBottleneck]:
        """Detecta loops aninhados (O(n²), O(n³), etc.)."""
        bottlenecks = []
        
        # Análise simples baseada em indentação
        loop_stack = []
        for i, linha in enumerate(linhas):
            stripped = linha.lstrip()
            indent = len(linha) - len(stripped)
            
            # Detecta loop
            if re.match(r"(for|while)\s+\w+\s+in", stripped):
                # Pop loops com indent menor ou igual
                while loop_stack and loop_stack[-1][1] >= indent:
                    loop_stack.pop()
                
                loop_stack.append((i + 1, indent))
                
                # Verifica profundidade
                if len(loop_stack) >= 3:
                    bottlenecks.append(PerformanceBottleneck(
                        arquivo=str(filepath),
                        funcao=self._encontrar_funcao(content, sum(len(l) + 1 for l in linhas[:i])) or "<module>",
                        linha_inicio=loop_stack[-3][0],
                        linha_fim=i + 1,
                        tipo="cpu",
                        severidade="high" if len(loop_stack) > 3 else "medium",
                        descricao=f"Loops aninhados profundos (nível {len(loop_stack)}) - possível O(n^{len(loop_stack)})",
                        sugestao="Considere algoritmos mais eficientes, indexação, ou numpy/pandas",
                        metrica_valor=len(loop_stack),
                        metrica_unidade="níveis de nesting",
                        confianca=0.6,
                    ))

        return bottlenecks

    def _gerar_sugestoes_otimizacao(self, bottlenecks: List[PerformanceBottleneck]) -> List[Dict]:
        """Gera sugestões de otimização priorizadas."""
        # Agrupa por tipo
        by_tipo = defaultdict(list)
        for b in bottlenecks:
            by_tipo[b.tipo].append(b)

        sugestoes = []
        prioridade_tipos = ["cpu", "io", "memory", "lock", "algorithm"]
        
        for tipo in prioridade_tipos:
            if tipo in by_tipo:
                items = by_tipo[tipo]
                high = [b for b in items if b.severidade in ["critical", "high"]]
                if high:
                    sugestoes.append({
                        "tipo": tipo,
                        "prioridade": "alta",
                        "count": len(high),
                        "acao": self._get_acao_otimizacao(tipo),
                        "exemplos": [f"{b.arquivo}:{b.linha_inicio} ({b.funcao})" for b in high[:3]],
                    })

        return sugestoes

    def _get_acao_otimizacao(self, tipo: str) -> str:
        """Retorna ação recomendada por tipo."""
        acoes = {
            "cpu": "Otimizar algoritmos, usar built-ins, evitar loops desnecessários, cache computação",
            "io": "Batch queries, connection pooling, async I/O, caching, CDN",
            "memory": "Generators, streaming, weak references, object pooling, __slots__",
            "lock": "Lock-free structures, finer-grained locks, thread-local storage",
            "algorithm": "Estruturas de dados apropriadas (set/dict), índices, algoritmos O(n log n)",
        }
        return acoes.get(tipo, "Analisar e otimizar")

    async def _run_profiler(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Executa profiler (py-spy) com ferramenta e alvo validados.

        Segurança: nenhum campo livre do pedido é usado como programa. O alvo
        é apenas um número de PID ou um caminho .py dentro do vault.
        """
        from mnemo.agentes.test_profiles import PROFILERS

        alvo = input_data.get("target")
        duration = input_data.get("duration", 30)
        profiler = input_data.get("profiler", "py-spy")

        if not alvo:
            return {"output": {"erro": "Target não especificado"}, "metricas": {}}
        try:
            duration = int(duration)
        except (TypeError, ValueError):
            return {"output": {"erro": "Duration deve ser um inteiro entre 1 e 300"}, "metricas": {}}
        if not 1 <= duration <= 300:
            return {"output": {"erro": "Duration deve ser um inteiro entre 1 e 300"}, "metricas": {}}
        if profiler not in PROFILERS or seco:
            return {
                "output": {
                    "erro": f"Perfil de profiling inválido ou seco: '{profiler}'",
                    "seco": seco,
                },
                "metricas": {},
            }
        target = str(alvo)
        if not (target.isdigit() or (target.endswith(".py") and not Path(target).is_absolute())):
            return {"output": {"erro": "Alvo de profiling inválido"}, "metricas": {}}

        if profiler != "py-spy":
            return {"output": {"erro": f"Profiler não suportado nesta ação: {profiler}"}, "metricas": {}}

        from mnemo.agentes.test_profiles import resolver_na_raiz

        try:
            # O codebase_path do pedido tem de ficar dentro da raiz fixa dos agentes.
            raiz = resolver_na_raiz(input_data.get("codebase_path", "."))
        except ValueError as exc:
            return {"output": {"erro": str(exc)}, "metricas": {}}
        if not target.isdigit():
            alvo_path = (raiz / target).resolve()
            try:
                alvo_path.relative_to(raiz)
            except ValueError:
                return {"output": {"erro": "Alvo fora do codebase permitido"}, "metricas": {}}
            if not alvo_path.is_file():
                return {"output": {"erro": "Ficheiro alvo não existe"}, "metricas": {}}
            target = str(alvo_path)

        try:
            if profiler == "py-spy":
                output_path = Path(tempfile.mkdtemp(prefix="mnemo-profile-")) / "profile.svg"
                cmd = [PROFILERS[profiler], "record", "-o", str(output_path), "--duration", str(duration)]
                if target.isdigit():
                    cmd.extend(["--pid", target])
                else:
                    cmd.extend(["--", "python", target])

                result = subprocess.run(cmd, capture_output=True, text=True, timeout=duration + 10)
                
                if result.returncode == 0:
                    return {
                        "output": {
                            "profile_svg": str(output_path),
                            "message": "Profile gerado com sucesso",
                        },
                        "metricas": {"duration": duration},
                    }
                else:
                    return {"output": {"erro": result.stderr}, "metricas": {}}

        except subprocess.TimeoutExpired:
            return {"output": {"erro": "Timeout no profiler"}, "metricas": {}}
        except FileNotFoundError:
            return {"output": {"erro": f"Profiler {profiler} não instalado"}, "metricas": {}}
        except Exception as e:
            return {"output": {"erro": str(e)}, "metricas": {}}

    async def _compare_benchmarks(self, input_data: Dict) -> Dict[str, Any]:
        """Compara benchmarks antes/depois."""
        before = input_data.get("before", {})
        after = input_data.get("after", {})

        if not before or not after:
            return {"output": {"erro": "Dados before/after necessários"}, "metricas": {}}

        comparison = BenchmarkComparison(
            nome=input_data.get("nome", "Benchmark Comparison"),
            antes=before,
            depois=after,
            melhoria_percentual={},
            regressoes=[],
        )

        all_keys = set(before.keys()) | set(after.keys())
        for key in all_keys:
            b = before.get(key)
            a = after.get(key)
            if b is not None and a is not None and b != 0:
                pct = ((a - b) / abs(b)) * 100
                comparison.melhoria_percentual[key] = round(pct, 2)
                if pct > 5:  # Regressão > 5%
                    comparison.regressoes.append(f"{key}: {pct:+.1f}%")

        return {
            "output": comparison.__dict__,
            "metricas": {
                "metricas_comparadas": len(all_keys),
                "regressoes": len(comparison.regressoes),
            },
        }

    async def _analyze_memory(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Analisa perfil de memória com ferramenta e alvo validados."""
        from mnemo.agentes.test_profiles import PROFILERS

        alvo = input_data.get("target")
        herramienta = input_data.get("tool", "memray")

        if not alvo:
            return {"output": {"erro": "Target não especificado"}, "metricas": {}}
        if herramienta not in PROFILERS or seco:
            return {
                "output": {
                    "erro": f"Ferramenta inválida ou seco: '{herramienta}'",
                    "seco": seco,
                },
                "metricas": {},
            }
        target = str(alvo)
        if not (target.isdigit() or (target.endswith(".py") and not Path(target).is_absolute())):
            return {"output": {"erro": "Alvo de profiling inválido"}, "metricas": {}}

        from mnemo.agentes.test_profiles import resolver_na_raiz

        try:
            # O codebase_path do pedido tem de ficar dentro da raiz fixa dos agentes.
            raiz = resolver_na_raiz(input_data.get("codebase_path", "."))
        except ValueError as exc:
            return {"output": {"erro": str(exc)}, "metricas": {}}
        if not target.isdigit():
            alvo_path = (raiz / target).resolve()
            try:
                alvo_path.relative_to(raiz)
            except ValueError:
                return {"output": {"erro": "Alvo fora do codebase permitido"}, "metricas": {}}
            if not alvo_path.is_file():
                return {"output": {"erro": "Ficheiro alvo não existe"}, "metricas": {}}
            target = str(alvo_path)

        try:
            if herramienta == "memray":
                output_path = Path(tempfile.mkdtemp(prefix="mnemo-memray-")) / "profile.bin"
                if target.isdigit():
                    cmd = [PROFILERS[herramienta], "attach", "-o", str(output_path), "--duration", "60", target]
                else:
                    cmd = [PROFILERS[herramienta], "run", "-o", str(output_path), target]

                result = subprocess.run(cmd, capture_output=True, text=True, timeout=70)
                
                if result.returncode == 0:
                    # memray tree /tmp/memray.bin
                    tree_result = subprocess.run(
                        ["memray", "tree", str(output_path)],
                        capture_output=True, text=True
                    )
                    return {
                        "output": {
                            "memory_profile": str(output_path),
                            "tree_output": tree_result.stdout,
                        },
                        "metricas": {"tool": "memray"},
                    }
        except FileNotFoundError:
            pass
        except Exception as e:
            return {"output": {"erro": str(e)}, "metricas": {}}

        # Análise estática de memória
        return await self._analise_memoria_estatica(input_data)

    async def _analise_memoria_estatica(self, input_data: Dict) -> Dict[str, Any]:
        """Análise estática de problemas de memória."""
        codebase_path = input_data.get("codebase_path", ".")

        issues = []
        metricas = {"arquivos_analisados": 0, "issues_memoria": 0}

        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                metricas["arquivos_analisados"] += 1
                file_issues = self._detectar_issues_memoria(py_file, content)
                issues.extend(file_issues)
            except Exception:
                pass

        metricas["issues_memoria"] = len(issues)

        return {
            "output": {
                "issues": issues,
                "relatorio": self._gerar_relatorio_memoria(issues),
            },
            "metricas": metricas,
        }

    def _detectar_issues_memoria(self, filepath: Path, content: str) -> List[Dict]:
        """Detecta problemas de memória no código."""
        issues = []
        linhas = content.splitlines()

        # 1. Listas grandes criadas desnecessariamente
        for i, linha in enumerate(linhas):
            if re.search(r"\[\s*[^]]*\s*for\s+\w+\s+in\s+range\s*\(\s*\d{5,}\s*\)", linha):
                issues.append({
                    "tipo": "large_list_creation",
                    "arquivo": str(filepath),
                    "linha": i + 1,
                    "severidade": "medium",
                    "mensagem": "Criação de lista muito grande em memória",
                    "sugestao": "Use generator ou processe em chunks",
                })

        # 2. Caches sem limite (memory leak potencial)
        if re.search(r"@lru_cache\s*\(\s*\)|@lru_cache\s*\(\s*maxsize\s*=\s*None", content):
            issues.append({
                "tipo": "unbounded_cache",
                "arquivo": str(filepath),
                "linha": 1,
                "severidade": "medium",
                "mensagem": "Cache LRU sem limite máximo (maxsize=None)",
                "sugestao": "Defina maxsize apropriado",
            })

        # 3. Referências circulares potenciais
        if "weakref" not in content and ("__del__" in content or "cycle" in content.lower()):
            issues.append({
                "tipo": "circular_reference_risk",
                "arquivo": str(filepath),
                "linha": 1,
                "severidade": "low",
                "mensagem": "Possível referência circular sem weakref",
                "sugestao": "Use weakref para caches/observers",
            })

        # 4. Objetos grandes em loop
        for match in re.finditer(r"for\s+\w+\s+in.*:\s*\n\s*.*=\s*\[.*\d{4,}.*\]", content):
            line_no = content[:match.start()].count("\n") + 1
            issues.append({
                "tipo": "large_object_in_loop",
                "arquivo": str(filepath),
                "linha": line_no,
                "severidade": "medium",
                "mensagem": "Criação de objeto grande dentro de loop",
                "sugestao": "Reutilize objeto ou use generator",
            })

        return issues

    def _gerar_relatorio_performance(self, bottlenecks: List[PerformanceBottleneck], metricas: Dict) -> str:
        """Gera relatório de performance."""
        lines = [
            "# Relatório de Análise de Performance",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Arquivos analisados:** {metricas['arquivos_analisados']}",
            f"**Linhas analisadas:** {metricas['linhas_analisadas']:,}",
            f"**Bottlenecks encontrados:** {metricas['bottlenecks_encontrados']}",
            "",
            "## Por Tipo",
        ]
        
        for tipo, count in sorted(metricas.get("por_tipo", {}).items()):
            lines.append(f"- **{tipo.upper()}**: {count}")

        lines.append("\n## Por Severidade")
        for sev in ["critical", "high", "medium", "low"]:
            count = metricas.get("por_severidade", {}).get(sev, 0)
            if count > 0:
                lines.append(f"- **{sev.upper()}**: {count}")

        if bottlenecks:
            lines.append("\n## Top Bottlenecks")
            for b in sorted(bottlenecks, key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3}[x.severidade])[:15]:
                lines.append(f"\n### {b.severidade.upper()}: {b.tipo} - {b.arquivo}:{b.linha_inicio} ({b.funcao})")
                lines.append(f"**Descrição:** {b.descricao}")
                lines.append(f"**Sugestão:** {b.sugestao}")
                if b.metrica_valor:
                    lines.append(f"**Métrica:** {b.metrica_valor} {b.metrica_unidade}")

        return "\n".join(lines)

    def _gerar_relatorio_memoria(self, issues: List[Dict]) -> str:
        """Gera relatório de memória."""
        lines = [
            "# Relatório de Análise de Memória",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Issues encontrados:** {len(issues)}",
            "",
        ]

        by_tipo = defaultdict(list)
        for issue in issues:
            by_tipo[issue["tipo"]].append(issue)

        for tipo, items in by_tipo.items():
            lines.append(f"\n## {tipo.replace('_', ' ').title()} ({len(items)})")
            for item in items[:10]:
                lines.append(f"- **{item['arquivo']}:{item['linha']}** [{item['severidade']}]")
                lines.append(f"  {item['mensagem']}")
                lines.append(f"  Sugestão: {item['sugestao']}")

        return "\n".join(lines)
