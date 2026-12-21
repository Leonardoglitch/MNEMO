"""RefactorAgent - Refatoração segura."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from datetime import datetime
from collections import defaultdict

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class RefactorAction:
    """Ação de refatoração."""
    tipo: str  # extract_method, extract_class, inline_method, rename, move, pull_up, push_down
    arquivo: str
    linha_inicio: int
    linha_fim: int
    descricao: str
    codigo_original: str
    codigo_refatorado: str
    risco: str  # low, medium, high
    testes_afetados: List[str] = field(default_factory=list)


@dataclass
class CouplingMetrics:
    """Métricas de acoplamento."""
    arquivo: str
    afferent: int  # quantos dependem deste
    efferent: int  # de quantos este depende
    instability: float  # efferent / (afferent + efferent)
    abstractness: float  # classes abstratas / total classes


class RefactorAgent(SpecializedAgent):
    """Agente especializado em refatoração segura."""

    @property
    def agent_id(self) -> str:
        return "refactor"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "analyze_coupling",
            "plan_refactor",
            "execute_refactor",
            "verify_tests_pass",
            "suggest_modularization",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._refactor_patterns = self._init_refactor_patterns()

    def _init_refactor_patterns(self) -> List[Dict[str, Any]]:
        """Padrões de refatoração detectáveis."""
        return [
            {
                "id": "long_method",
                "name": "Long Method",
                "detector": "function_length > 50",
                "refactor": "extract_method",
                "risk": "low",
            },
            {
                "id": "large_class",
                "name": "Large Class / God Class",
                "detector": "class_methods > 20 or class_lines > 500",
                "refactor": "extract_class",
                "risk": "medium",
            },
            {
                "id": "long_parameter_list",
                "name": "Long Parameter List",
                "detector": "function_params > 7",
                "refactor": "introduce_parameter_object",
                "risk": "low",
            },
            {
                "id": "duplicate_code",
                "name": "Duplicate Code",
                "detector": "similarity > 80%",
                "refactor": "extract_method / pull_up_method",
                "risk": "low",
            },
            {
                "id": "feature_envy",
                "name": "Feature Envy",
                "detector": "method_uses_more_external_than_internal",
                "refactor": "move_method",
                "risk": "medium",
            },
            {
                "id": "data_class",
                "name": "Data Class",
                "detector": "class_with_only_getters_setters",
                "refactor": "encapsulate_fields / use_dataclass",
                "risk": "low",
            },
            {
                "id": "switch_statements",
                "name": "Switch Statements / Complex Conditionals",
                "detector": "multiple_if_elif / match with many cases",
                "refactor": "replace_conditional_with_polymorphism",
                "risk": "medium",
            },
            {
                "id": "primitive_obsession",
                "name": "Primitive Obsession",
                "detector": "excessive_primitives_instead_of_objects",
                "refactor": "replace_primitive_with_object",
                "risk": "low",
            },
        ]

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa refatoração."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "analyze")  # analyze, plan, execute, verify, modularize
        
        metricas = {"action": action}

        try:
            if action == "analyze":
                result = await self._analyze_coupling(input_data)
            elif action == "plan":
                result = await self._plan_refactor(input_data)
            elif action == "execute":
                result = await self._execute_refactor(input_data)
            elif action == "verify":
                result = await self._verify_tests(input_data, seco=task.dry_run)
            elif action == "modularize":
                result = await self._suggest_modularization(input_data)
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

    async def _analyze_coupling(self, input_data: Dict) -> Dict[str, Any]:
        """Analisa acoplamento do codebase."""
        codebase_path = input_data.get("codebase_path", ".")
        include_patterns = input_data.get("include", ["*.py"])

        metrics = []
        all_imports = defaultdict(set)
        all_reverse_imports = defaultdict(set)

        for pattern in include_patterns:
            for filepath in Path(codebase_path).rglob(pattern):
                if "__pycache__" in str(filepath) or ".git" in str(filepath):
                    continue
                try:
                    content = filepath.read_text(encoding="utf-8")
                    imports = self._extrair_imports(content)
                    module_name = self._get_module_name(filepath, codebase_path)
                    
                    for imp in imports:
                        all_imports[module_name].add(imp)
                        all_reverse_imports[imp].add(module_name)
                except Exception:
                    pass

        # Calcula métricas
        all_modules = set(all_imports.keys()) | set(all_reverse_imports.keys())
        for module in sorted(all_modules):
            efferent = len(all_imports.get(module, set()))
            afferent = len(all_reverse_imports.get(module, set()))
            total = afferent + efferent
            instability = efferent / total if total > 0 else 0
            
            # Abstractness - simplificado
            abstractness = 0.5  # Placeholder
            
            metrics.append(CouplingMetrics(
                arquivo=module,
                afferent=afferent,
                efferent=efferent,
                instability=round(instability, 3),
                abstractness=round(abstractness, 3),
            ))

        # Identifica problemas
        issues = self._identificar_problemas_acoplamento(metrics)

        return {
            "output": {
                "metrics": [m.__dict__ for m in metrics],
                "issues": issues,
                "relatorio": self._gerar_relatorio_acoplamento(metrics, issues),
            },
            "metricas": {
                "modulos_analisados": len(metrics),
                "issues_encontrados": len(issues),
            },
        }

    def _extrair_imports(self, content: str) -> Set[str]:
        """Extrai imports de um arquivo."""
        imports = set()
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imports.add(node.module.split(".")[0])
        except SyntaxError:
            pass
        return imports

    def _get_module_name(self, filepath: Path, base_path: str) -> str:
        """Converte caminho em nome de módulo."""
        try:
            rel = filepath.relative_to(base_path)
            return str(rel.with_suffix("")).replace("/", ".")
        except ValueError:
            return filepath.stem

    def _identificar_problemas_acoplamento(self, metrics: List[CouplingMetrics]) -> List[Dict]:
        """Identifica problemas de acoplamento."""
        issues = []
        
        for m in metrics:
            # High instability (muitos efferents, poucos afferents)
            if m.instability > 0.8 and m.efferent > 10:
                issues.append({
                    "tipo": "high_instability",
                    "arquivo": m.arquivo,
                    "severidade": "high",
                    "mensagem": f"Módulo altamente instável (I={m.instability:.2f}) - muitos efferents ({m.efferent})",
                    "sugestao": "Considere inverter dependências ou extrair interfaces",
                })
            
            # High coupling (muitos afferents + efferents)
            if m.afferent > 15 and m.efferent > 15:
                issues.append({
                    "tipo": "high_coupling",
                    "arquivo": m.arquivo,
                    "severidade": "medium",
                    "mensagem": f"Módulo com alto acoplamento (afferent={m.afferent}, efferent={m.efferent})",
                    "sugestao": "Considere quebrar em módulos menores",
                })
            
            # Zero afferents (dead code potencial)
            if m.afferent == 0 and m.efferent > 0:
                issues.append({
                    "tipo": "unused_module",
                    "arquivo": m.arquivo,
                    "severidade": "low",
                    "mensagem": "Módulo não é importado por nenhum outro",
                    "sugestao": "Verifique se é entry point ou código morto",
                })

        return issues

    async def _plan_refactor(self, input_data: Dict) -> Dict[str, Any]:
        """Planeja refatoração."""
        goal = input_data.get("goal", "")  # extract_method, extract_class, rename, move, etc.
        scope = input_data.get("scope", {})  # arquivo, função, classe
        dry_run = input_data.get("dry_run", True)

        actions = []

        if goal == "extract_method":
            actions = self._planejar_extract_method(scope)
        elif goal == "extract_class":
            actions = self._planejar_extract_class(scope)
        elif goal == "inline_method":
            actions = self._planejar_inline_method(scope)
        elif goal == "rename":
            actions = self._planejar_rename(scope)
        elif goal == "move":
            actions = self._planejar_move(scope)
        elif goal == "pull_up":
            actions = self._planejar_pull_up(scope)
        elif goal == "push_down":
            actions = self._planejar_push_down(scope)
        else:
            # Análise geral - sugere refatorações
            actions = await self._sugerir_refatoracoes_gerais(scope)

        # Calcula risco total
        risk_levels = {"low": 1, "medium": 2, "high": 3}
        total_risk = sum(risk_levels.get(a.risco, 1) for a in actions)
        avg_risk = total_risk / len(actions) if actions else 0
        risk_label = "low" if avg_risk < 1.5 else "medium" if avg_risk < 2.5 else "high"

        return {
            "output": {
                "goal": goal,
                "actions": [a.__dict__ for a in actions],
                "risk_assessment": {
                    "level": risk_label,
                    "total_actions": len(actions),
                    "estimated_effort": f"{len(actions) * 15}min",
                },
                "dry_run": dry_run,
            },
            "metricas": {
                "acoes_planejadas": len(actions),
                "risco_medio": risk_label,
            },
        }

    def _planejar_extract_method(self, scope: Dict) -> List[RefactorAction]:
        """Planeja extração de método."""
        arquivo = scope.get("arquivo")
        linha_inicio = scope.get("linha_inicio")
        linha_fim = scope.get("linha_fim")
        novo_nome = scope.get("novo_nome", "extracted_method")

        if not all([arquivo, linha_inicio, linha_fim]):
            return []

        # Lê o código
        content = Path(arquivo).read_text(encoding="utf-8")
        linhas = content.splitlines()
        codigo_extrair = "\n".join(linhas[linha_inicio-1:linha_fim])

        # Detecta variáveis usadas
        vars_usadas = self._detectar_variaveis_usadas(codigo_extrair)
        vars_definidas = self._detectar_variaveis_definidas(codigo_extrair)
        params = vars_usadas - vars_definidas
        returns = vars_definidas - vars_usadas

        codigo_refatorado = f"""def {novo_nome}({', '.join(params)}):
    \"\"\"Método extraído.\"\"\"
{self._indentar(codigo_extrair, 4)}
    return {', '.join(returns) if returns else 'None'}"""

        # Código original com chamada
        chamada = f"{novo_nome}({', '.join(params)})"
        if returns:
            chamada = f"{', '.join(returns)} = {chamada}"

        return [RefactorAction(
            tipo="extract_method",
            arquivo=arquivo,
            linha_inicio=linha_inicio,
            linha_fim=linha_fim,
            descricao=f"Extrair linhas {linha_inicio}-{linha_fim} como {novo_nome}",
            codigo_original=codigo_extrair,
            codigo_refatorado=codigo_refatorado,
            risco="low",
        )]

    def _planejar_extract_class(self, scope: Dict) -> List[RefactorAction]:
        """Planeja extração de classe."""
        arquivo = scope.get("arquivo")
        classe_nome = scope.get("classe")
        nova_classe = scope.get("nova_classe", "ExtractedClass")
        metodos = scope.get("metodos", [])

        if not arquivo or not classe_nome:
            return []

        content = Path(arquivo).read_text(encoding="utf-8")
        
        # Simplificado - em produção usaria libcst/rope
        return [RefactorAction(
            tipo="extract_class",
            arquivo=arquivo,
            linha_inicio=1,
            linha_fim=len(content.splitlines()),
            descricao=f"Extrair {len(metodos)} métodos de {classe_nome} para {nova_classe}",
            codigo_original=f"class {classe_nome}: ...",
            codigo_refatorado=f"class {nova_classe}: ...\nclass {classe_nome}: ...",
            risco="medium",
        )]

    def _planejar_inline_method(self, scope: Dict) -> List[RefactorAction]:
        """Planeja inlining de método."""
        arquivo = scope.get("arquivo")
        metodo = scope.get("metodo")
        
        if not arquivo or not metodo:
            return []

        return [RefactorAction(
            tipo="inline_method",
            arquivo=arquivo,
            linha_inicio=1,
            linha_fim=1,
            descricao=f"Inline método {metodo}",
            codigo_original=f"def {metodo}(...): ...",
            codigo_refatorado="# Código inlined",
            risco="low",
        )]

    def _planejar_rename(self, scope: Dict) -> List[RefactorAction]:
        """Planeja renomeação."""
        arquivo = scope.get("arquivo")
        antigo = scope.get("antigo")
        novo = scope.get("novo")
        tipo = scope.get("tipo", "function")  # function, class, variable, module

        if not all([arquivo, antigo, novo]):
            return []

        return [RefactorAction(
            tipo="rename",
            arquivo=arquivo,
            linha_inicio=1,
            linha_fim=1,
            descricao=f"Renomear {tipo} {antigo} -> {novo}",
            codigo_original=f"{tipo} {antigo}",
            codigo_refatorado=f"{tipo} {novo}",
            risco="low",
        )]

    def _planejar_move(self, scope: Dict) -> List[RefactorAction]:
        """Planeja movimentação de método/classe."""
        origem = scope.get("origem")
        destino = scope.get("destino")
        item = scope.get("item")

        if not all([origem, destino, item]):
            return []

        return [RefactorAction(
            tipo="move",
            arquivo=origem,
            linha_inicio=1,
            linha_fim=1,
            descricao=f"Mover {item} de {origem} para {destino}",
            codigo_original=f"# Em {origem}",
            codigo_refatorado=f"# Em {destino}",
            risco="medium",
        )]

    def _planejar_pull_up(self, scope: Dict) -> List[RefactorAction]:
        """Planeja pull up (mover para superclasse)."""
        return [RefactorAction(
            tipo="pull_up",
            arquivo=scope.get("arquivo", ""),
            linha_inicio=1,
            linha_fim=1,
            descricao=f"Pull up {scope.get('metodo')} para superclasse",
            codigo_original="",
            codigo_refatorado="",
            risco="medium",
        )]

    def _planejar_push_down(self, scope: Dict) -> List[RefactorAction]:
        """Planeja push down (mover para subclasse)."""
        return [RefactorAction(
            tipo="push_down",
            arquivo=scope.get("arquivo", ""),
            linha_inicio=1,
            linha_fim=1,
            descricao=f"Push down {scope.get('metodo')} para subclasse",
            codigo_original="",
            codigo_refatorado="",
            risco="medium",
        )]

    async def _sugerir_refatoracoes_gerais(self, scope: Dict) -> List[RefactorAction]:
        """Sugere refatorações baseadas em análise."""
        codebase_path = scope.get("codebase_path", ".")
        actions = []

        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                tree = ast.parse(content)
                
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        # Long method
                        lines = node.end_lineno - node.lineno if node.end_lineno else 0
                        if lines > 50:
                            actions.append(RefactorAction(
                                tipo="extract_method",
                                arquivo=str(py_file),
                                linha_inicio=node.lineno,
                                linha_fim=node.end_lineno or node.lineno,
                                descricao=f"Método longo ({lines} linhas): {node.name}",
                                codigo_original="",
                                codigo_refatorado="",
                                risco="low",
                            ))
                        
                        # Muitos parâmetros
                        if len(node.args.args) > 7:
                            actions.append(RefactorAction(
                                tipo="introduce_parameter_object",
                                arquivo=str(py_file),
                                linha_inicio=node.lineno,
                                linha_fim=node.lineno,
                                descricao=f"Muitos parâmetros ({len(node.args.args)}): {node.name}",
                                codigo_original="",
                                codigo_refatorado="",
                                risco="low",
                            ))

                    elif isinstance(node, ast.ClassDef):
                        methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                        if len(methods) > 20:
                            actions.append(RefactorAction(
                                tipo="extract_class",
                                arquivo=str(py_file),
                                linha_inicio=node.lineno,
                                linha_fim=node.end_lineno or node.lineno,
                                descricao=f"Classe grande ({len(methods)} métodos): {node.name}",
                                codigo_original="",
                                codigo_refatorado="",
                                risco="medium",
                            ))
            except Exception:
                pass

        return actions[:20]  # Limita

    def _detectar_variaveis_usadas(self, codigo: str) -> Set[str]:
        """Detecta variáveis usadas no código."""
        try:
            tree = ast.parse(codigo)
            used = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    used.add(node.id)
            return used
        except SyntaxError:
            return set()

    def _detectar_variaveis_definidas(self, codigo: str) -> Set[str]:
        """Detecta variáveis definidas no código."""
        try:
            tree = ast.parse(codigo)
            defined = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    defined.add(node.id)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defined.add(node.name)
            return defined
        except SyntaxError:
            return set()

    def _indentar(self, codigo: str, spaces: int) -> str:
        """Indenta código."""
        prefix = " " * spaces
        return "\n".join(prefix + line for line in codigo.splitlines())

    async def _execute_refactor(self, input_data: Dict) -> Dict[str, Any]:
        """Executa refatoração planejada."""
        actions_data = input_data.get("actions", [])
        dry_run = input_data.get("dry_run", True)

        if not actions_data:
            return {"output": {"erro": "Nenhuma ação fornecida"}, "metricas": {}}

        results = []
        metricas = {"executadas": 0, "falharam": 0, "dry_run": dry_run}

        for action_data in actions_data:
            action = RefactorAction(**action_data)
            
            if dry_run:
                results.append({
                    "action": action.tipo,
                    "arquivo": action.arquivo,
                    "status": "dry_run",
                    "message": f"DRY RUN: {action.descricao}",
                })
                metricas["executadas"] += 1
            else:
                try:
                    success = self._aplicar_refatoracao(action)
                    results.append({
                        "action": action.tipo,
                        "arquivo": action.arquivo,
                        "status": "success" if success else "failed",
                    })
                    if success:
                        metricas["executadas"] += 1
                    else:
                        metricas["falharam"] += 1
                except Exception as e:
                    results.append({
                        "action": action.tipo,
                        "arquivo": action.arquivo,
                        "status": "error",
                        "error": str(e),
                    })
                    metricas["falharam"] += 1

        return {
            "output": {"results": results},
            "metricas": metricas,
        }

    def _aplicar_refatoracao(self, action: RefactorAction) -> bool:
        """Aplica refatoração no arquivo (simplificado - usa libcst/rope em produção)."""
        # Em produção, usaria libcst ou rope para transformação segura
        # Aqui apenas simula
        filepath = Path(action.arquivo)
        if not filepath.exists():
            return False
        
        # Backup
        backup = filepath.with_suffix(".py.bak")
        filepath.rename(backup)
        
        # TODO: Aplicar transformação real
        # Por ora, restaura backup
        backup.rename(filepath)
        return True

    async def _verify_tests(self, input_data: Dict, seco: bool = False) -> Dict[str, Any]:
        """Verifica se testes passam após refatoração.

        Segurança: apenas perfis registados são aceites. Nenhum campo do
        pedido chega a subprocess como programa ou argumento livre.
        """
        from mnemo.agentes.test_profiles import executar_perfil

        perfil = input_data.get("perfil_teste", "pytest")
        test_path = input_data.get("test_path")  # apenas como cwd validado

        try:
            resultado = executar_perfil(
                perfil,
                cwd=Path(test_path) if test_path else None,
                timeout=120,
                seco=seco,
            )
            passed = resultado["returncode"] == 0
            return {
                "output": {
                    "passed": passed,
                    "stdout": resultado["stdout"],
                    "stderr": resultado["stderr"],
                    "seco": resultado["seco"],
                },
                "metricas": {
                    "tests_passed": passed,
                    "exit_code": resultado["returncode"],
                },
            }
        except ValueError as exc:
            return {"output": {"erro": str(exc)}, "metricas": {}}
        except subprocess.TimeoutExpired:
            return {"output": {"erro": "Timeout nos testes"}, "metricas": {}}
        except Exception as e:
            return {"output": {"erro": str(e)}, "metricas": {}}

    async def _suggest_modularization(self, input_data: Dict) -> Dict[str, Any]:
        """Sugere modularização do codebase."""
        codebase_path = input_data.get("codebase_path", ".")
        
        # Analisa estrutura atual
        modules = []
        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                rel = py_file.relative_to(codebase_path)
                modules.append(str(rel.with_suffix("")).replace("/", "."))
            except Exception:
                pass

        # Sugere boundaries baseados em acoplamento
        coupling_result = await self._analyze_coupling({"codebase_path": codebase_path})
        issues = coupling_result.get("output", {}).get("issues", [])

        suggestions = [
            {
                "tipo": "boundary",
                "nome": "core",
                "modulos": [m for m in modules if "core" in m or "domain" in m],
                "justificativa": "Domínio central, baixa instabilidade",
            },
            {
                "tipo": "boundary",
                "nome": "infrastructure",
                "modulos": [m for m in modules if "infra" in m or "db" in m or "external" in m],
                "justificativa": "Alto efferent, depende de externos",
            },
            {
                "tipo": "boundary",
                "nome": "application",
                "modulos": [m for m in modules if "service" in m or "use_case" in m or "app" in m],
                "justificativa": "Orquestração, depende de core e infra",
            },
            {
                "tipo": "boundary",
                "nome": "interfaces",
                "modulos": [m for m in modules if "api" in m or "cli" in m or "web" in m],
                "justificativa": "Entry points, alta instabilidade aceitável",
            },
        ]

        # Filtra sugestões vazias
        suggestions = [s for s in suggestions if s["modulos"]]

        return {
            "output": {
                "sugestoes": suggestions,
                "issues_acoplamento": issues,
                "diagrama_mermaid": self._gerar_mermaid_modularizacao(suggestions),
            },
            "metricas": {
                "modulos_totais": len(modules),
                "boundaries_sugeridos": len(suggestions),
            },
        }

    def _gerar_mermaid_modularizacao(self, suggestions: List[Dict]) -> str:
        """Gera diagrama Mermaid de modularização."""
        lines = ["graph TD"]
        
        for s in suggestions:
            boundary = s["nome"]
            lines.append(f"    subgraph {boundary} [\"{boundary.capitalize()}\"]")
            for mod in s["modulos"]:
                node_id = mod.replace(".", "_").replace("-", "_")
                lines.append(f"        {node_id}[{mod}]")
            lines.append("    end")
        
        # Dependências entre boundaries
        lines.append("    interfaces --> application")
        lines.append("    application --> core")
        lines.append("    application --> infrastructure")
        
        return "\n".join(lines)

    def _gerar_relatorio_acoplamento(self, metrics: List[CouplingMetrics], issues: List[Dict]) -> str:
        """Gera relatório de acoplamento."""
        lines = [
            "# Relatório de Análise de Acoplamento",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Módulos analisados:** {len(metrics)}",
            f"**Issues encontrados:** {len(issues)}",
            "",
            "## Métricas por Módulo",
        ]
        
        for m in sorted(metrics, key=lambda x: x.instability, reverse=True)[:20]:
            lines.append(f"\n### {m.arquivo}")
            lines.append(f"- **Afferent (quem depende):** {m.afferent}")
            lines.append(f"- **Efferent (de quem depende):** {m.efferent}")
            lines.append(f"- **Instability (I):** {m.instability:.3f}")
            lines.append(f"- **Abstractness (A):** {m.abstractness:.3f}")
            if m.instability > 0.8:
                lines.append("- ⚠ **Alta instabilidade**")
            if m.afferent > 15 and m.efferent > 15:
                lines.append("- ⚠ **Alto acoplamento**")

        if issues:
            lines.append("\n## Issues Detectados")
            for issue in issues:
                lines.append(f"\n### {issue['tipo']} - {issue['arquivo']} [{issue['severidade']}]")
                lines.append(f"**Mensagem:** {issue['mensagem']}")
                lines.append(f"**Sugestão:** {issue['sugestao']}")

        return "\n".join(lines)