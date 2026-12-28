"""CodeReviewerAgent - Revisão automática de código."""

from __future__ import annotations

import ast
import json
import re
import subprocess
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
    create_specialized_agent,
)


@dataclass
class CodeFinding:
    """Achado de code review."""
    arquivo: str
    linha_inicio: int
    linha_fim: int
    severidade: str  # critical, high, medium, low, info
    categoria: str  # security, performance, style, bug, architecture, maintenance
    mensagem: str
    sugestao: str
    confianca: float
    regra_id: str
    codigo_trecho: str = ""


class CodeReviewerAgent(SpecializedAgent):
    """Agente especializado em revisão de código."""

    @property
    def agent_id(self) -> str:
        return "code_reviewer"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "analyze_diff_semantic",
            "check_style",
            "find_bugs",
            "check_security",
            "suggest_improvements",
            "generate_review_report",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style_checkers = self._init_style_checkers()
        self._security_patterns = self._init_security_patterns()
        self._bug_patterns = self._init_bug_patterns()

    def _init_style_checkers(self) -> Dict[str, Any]:
        """Inicializa checkers de estilo."""
        return {
            "python": {
                "max_line_length": 100,
                "max_function_length": 50,
                "max_class_length": 200,
                "max_complexity": 10,
                "naming_conventions": {
                    "function": r"^[a-z_][a-z0-9_]*$",
                    "class": r"^[A-Z][a-zA-Z0-9]*$",
                    "constant": r"^[A-Z][A-Z0-9_]*$",
                }
            }
        }

    def _init_security_patterns(self) -> List[Dict[str, Any]]:
        """Padrões de segurança (SAST básico)."""
        return [
            {
                "id": "sql_injection",
                "pattern": r"(execute|executemany|query)\s*\(\s*[\"'].*%.*[\"']",
                "severity": "high",
                "category": "security",
                "message": "Potential SQL injection: use parameterized queries",
                "suggestion": "Use placeholders: cursor.execute('SELECT * FROM t WHERE id = ?', (id,))",
            },
            {
                "id": "shell_injection",
                "pattern": r"(subprocess\.(run|Popen|call)|os\.system)\s*\(\s*[\"'].*\+",
                "severity": "high",
                "category": "security",
                "message": "Potential shell injection",
                "suggestion": "Use shell=False and pass args as list",
            },
            {
                "id": "path_traversal",
                "pattern": r"(open|read|write)\s*\(\s*.*\.\./",
                "severity": "high",
                "category": "security",
                "message": "Potential path traversal",
                "suggestion": "Validate and sanitize file paths",
            },
            {
                "id": "hardcoded_secret",
                "pattern": r"(api_key|password|secret|token)\s*=\s*[\"'][a-zA-Z0-9_\-]{20,}[\"']",
                "severity": "critical",
                "category": "security",
                "message": "Hardcoded secret detected",
                "suggestion": "Use environment variables or secret manager",
            },
            {
                "id": "eval_exec",
                "pattern": r"\b(eval|exec)\s*\(",
                "severity": "high",
                "category": "security",
                "message": "Use of eval/exec is dangerous",
                "suggestion": "Use ast.literal_eval or safe alternatives",
            },
            {
                "id": "pickle_load",
                "pattern": r"pickle\.loads?\s*\(",
                "severity": "medium",
                "category": "security",
                "message": "Unsafe deserialization with pickle",
                "suggestion": "Use JSON or safe serialization formats",
            },
            {
                "id": "weak_crypto",
                "pattern": r"(md5|sha1)\s*\(",
                "severity": "medium",
                "category": "security",
                "message": "Weak cryptographic hash",
                "suggestion": "Use SHA-256 or stronger",
            },
        ]

    def _init_bug_patterns(self) -> List[Dict[str, Any]]:
        """Padrões de bugs comuns."""
        return [
            {
                "id": "null_dereference",
                "pattern": r"\.\w+\s*\)\s*\.(\w+|\w+\s*\()",
                "severity": "high",
                "category": "bug",
                "message": "Potential null dereference",
                "suggestion": "Add null check before accessing",
            },
            {
                "id": "off_by_one",
                "pattern": r"for\s+\w+\s+in\s+range\s*\(\s*len\s*\(",
                "severity": "medium",
                "category": "bug",
                "message": "Potential off-by-one in range(len())",
                "suggestion": "Use enumerate() or iterate directly",
            },
            {
                "id": "mutable_default_arg",
                "pattern": r"def\s+\w+\s*\([^)]*=\s*(\[\]|\{\})",
                "severity": "medium",
                "category": "bug",
                "message": "Mutable default argument",
                "suggestion": "Use None as default and create inside function",
            },
            {
                "id": "broad_except",
                "pattern": r"except\s*:",
                "severity": "low",
                "category": "style",
                "message": "Bare except clause",
                "suggestion": "Catch specific exceptions",
            },
        ]

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa revisão de código."""
        inicio = datetime.now()
        
        input_data = task.input
        pr_id = input_data.get("pr_id")
        base_ref = input_data.get("base_ref", "main")
        head_ref = input_data.get("head_ref")
        arquivos = input_data.get("arquivos", [])
        focus = input_data.get("focus", ["security", "performance", "style", "bug", "architecture"])

        all_findings = []
        metricas = {
            "arquivos_revisados": 0,
            "linhas_analisadas": 0,
            "findings_por_severidade": {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0},
            "findings_por_categoria": {},
        }

        try:
            # Se tem PR, obtém diff real via git_store e analisa o conteúdo novo.
            if pr_id and self.git_store:
                alteracoes = self.git_store.diff(base_ref, head_ref)
                for alt in alteracoes:
                    arquivo_diff = alt.get("path", "")
                    conteudo_novo = alt.get("conteudo_novo") or ""
                    if not arquivo_diff or not conteudo_novo:
                        continue
                    if arquivo_diff.endswith((".py", ".js", ".ts", ".jsx", ".tsx")):
                        findings = await self._revisar_arquivo(
                            arquivo_diff, focus,
                            conteudo_antigo=alt.get("conteudo_antigo") or "",
                            conteudo_novo=alt.get("conteudo_novo") or ""
                        )
                        all_findings.extend(findings)
                    else:
                        all_findings.extend(
                            self._analisar_codigo(arquivo_diff, conteudo_novo, focus)
                        )
                    metricas["arquivos_revisados"] += 1
                    metricas["linhas_analisadas"] += len(conteudo_novo.splitlines())

            # Se tem lista de arquivos explícita
            for arquivo_path in arquivos:
                if self.memoria and hasattr(self.memoria, 'armazenamento'):
                    conteudo = self.memoria.armazenamento.ler(arquivo_path)
                    if conteudo:
                        findings = self._analisar_codigo(arquivo_path, conteudo, focus)
                        all_findings.extend(findings)
                        metricas["arquivos_revisados"] += 1
                        metricas["linhas_analisadas"] += len(conteudo.splitlines())

            # Recall semântico para contexto adicional
            if self.recall and all_findings:
                for finding in all_findings[:10]:  # Top 10
                    contexto = self.recall.recall(
                        consulta=f"{finding.categoria} {finding.mensagem}",
                        k=3,
                        budget_tokens=500,
                    )
                    if contexto:
                        finding.contexto_memoria = [c.texto for c in contexto[:2]]

            # Filtra por confiança mínima
            all_findings = [f for f in all_findings if self._validar_confianca(f.confianca)]

            # Atualiza métricas
            for f in all_findings:
                metricas["findings_por_severidade"][f.severidade] += 1
                metricas["findings_por_categoria"][f.categoria] = \
                    metricas["findings_por_categoria"].get(f.categoria, 0) + 1

            # Gera relatório
            report = self._gerar_relatorio(all_findings, metricas)

            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)

            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="completed",
                output={
                    "report": report,
                    "findings": [f.__dict__ for f in all_findings],
                    "metricas": metricas,
                },
                findings=[f.__dict__ for f in all_findings],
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

    def _parse_diff_files(self, diff: Any) -> List[str]:
        """Extrai caminhos de uma lista de alterações (contrato GitLikeStore.diff)."""
        if isinstance(diff, list):
            return [alt["path"] for alt in diff if isinstance(alt, dict) and alt.get("path")]
        if isinstance(diff, str):
            # Compatibilidade com diffs unificados em texto.
            return [
                line[4:].strip() for line in diff.splitlines()
                if line.startswith(("+++ ", "--- "))
                and line[4:].strip() not in ("/dev/null", "")
                and not line[4:].strip().startswith(("a/", "b/"))
            ]
        return []

    async def _revisar_arquivo(
        self,
        arquivo: str,
        focus: List[str],
        conteudo_antigo: str = "",
        conteudo_novo: str = "",
    ) -> List[CodeFinding]:
        """Revisa um arquivo usando diff semântico com conteúdos reais."""
        findings: List[CodeFinding] = []
        if not conteudo_antigo and not conteudo_novo:
            return findings

        from mnemo.temporal import SemanticDiff
        from mnemo.temporal.diff_service import linguagem_por_extensao
        try:
            linguagem = linguagem_por_extensao(arquivo)
            diff = SemanticDiff().diff(conteudo_antigo, conteudo_novo, linguagem, arquivo)
            for mudanca in diff.mudancas:
                finding = CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=mudanca.linha_inicio,
                    linha_fim=mudanca.linha_fim,
                    severidade="info",
                    categoria="architecture",
                    mensagem=f"Mudança semântica: {mudanca.descricao}",
                    sugestao="Revise a mudança",
                    confianca=0.8,
                    regra_id="semantic_diff",
                    codigo_trecho=mudanca.codigo_novo or "",
                )
                findings.append(finding)
        except Exception as exc:
            finding = CodeFinding(
                arquivo=arquivo,
                linha_inicio=1,
                linha_fim=1,
                severidade="info",
                categoria="architecture",
                mensagem=f"Não foi possível analisar semanticamente: {exc}",
                sugestao="Revise manualmente",
                confianca=0.5,
                regra_id="semantic_diff_erro",
            )
            findings.append(finding)

        return findings

    def _analisar_codigo(self, arquivo: str, codigo: str, focus: List[str]) -> List[CodeFinding]:
        """Analisa código fonte diretamente."""
        findings = []
        linhas = codigo.splitlines()

        # 1. Verificação de estilo
        if "style" in focus:
            findings.extend(self._check_style(arquivo, codigo, linhas))

        # 2. Detecção de bugs
        if "bug" in focus:
            findings.extend(self._find_bugs(arquivo, codigo, linhas))

        # 3. Segurança (SAST)
        if "security" in focus:
            findings.extend(self._check_security(arquivo, codigo, linhas))

        # 4. Performance
        if "performance" in focus:
            findings.extend(self._check_performance(arquivo, codigo, linhas))

        # 5. Arquitetura
        if "architecture" in focus:
            findings.extend(self._check_architecture(arquivo, codigo, linhas))

        return findings

    def _check_style(self, arquivo: str, codigo: str, linhas: List[str]) -> List[CodeFinding]:
        """Verifica estilo de código."""
        findings = []
        config = self._style_checkers.get("python", {})

        for i, linha in enumerate(linhas, 1):
            # Linha muito longa
            if len(linha) > config.get("max_line_length", 100):
                findings.append(CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=i,
                    linha_fim=i,
                    severidade="low",
                    categoria="style",
                    mensagem=f"Linha muito longa ({len(linha)} > {config['max_line_length']} chars)",
                    sugestao="Quebre a linha em múltiplas linhas",
                    confianca=0.9,
                    regra_id="line_length",
                    codigo_trecho=linha[:100],
                ))

            # Trailing whitespace
            if linha.rstrip() != linha:
                findings.append(CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=i,
                    linha_fim=i,
                    severidade="info",
                    categoria="style",
                    mensagem="Trailing whitespace",
                    sugestao="Remova espaços em branco no final da linha",
                    confianca=1.0,
                    regra_id="trailing_whitespace",
                    codigo_trecho=repr(linha[-20:]),
                ))

        # Análise AST para complexidade
        try:
            tree = ast.parse(codigo)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    # Função muito longa
                    func_lines = node.end_lineno - node.lineno if node.end_lineno else 0
                    if func_lines > config.get("max_function_length", 50):
                        findings.append(CodeFinding(
                            arquivo=arquivo,
                            linha_inicio=node.lineno,
                            linha_fim=node.end_lineno or node.lineno,
                            severidade="medium",
                            categoria="style",
                            mensagem=f"Função muito longa ({func_lines} linhas)",
                            sugestao="Considere extrair em funções menores",
                            confianca=0.8,
                            regra_id="function_length",
                        ))

                    # Complexidade ciclomática
                    complexity = self._calcular_complexidade(node)
                    if complexity > config.get("max_complexity", 10):
                        findings.append(CodeFinding(
                            arquivo=arquivo,
                            linha_inicio=node.lineno,
                            linha_fim=node.end_lineno or node.lineno,
                            severidade="medium",
                            categoria="style",
                            mensagem=f"Alta complexidade ciclomática ({complexity})",
                            sugestao="Simplifique a lógica ou extraia métodos",
                            confianca=0.7,
                            regra_id="cyclomatic_complexity",
                        ))

                    # Naming convention
                    if not re.match(config["naming_conventions"]["function"], node.name):
                        findings.append(CodeFinding(
                            arquivo=arquivo,
                            linha_inicio=node.lineno,
                            linha_fim=node.lineno,
                            severidade="low",
                            categoria="style",
                            mensagem=f"Nome de função não segue snake_case: {node.name}",
                            sugestao="Use snake_case para funções",
                            confianca=0.9,
                            regra_id="naming_convention",
                        ))

                elif isinstance(node, ast.ClassDef):
                    if not re.match(config["naming_conventions"]["class"], node.name):
                        findings.append(CodeFinding(
                            arquivo=arquivo,
                            linha_inicio=node.lineno,
                            linha_fim=node.lineno,
                            severidade="low",
                            categoria="style",
                            mensagem=f"Nome de classe não segue PascalCase: {node.name}",
                            sugestao="Use PascalCase para classes",
                            confianca=0.9,
                            regra_id="naming_convention",
                        ))

        except SyntaxError:
            pass

        return findings

    def _calcular_complexidade(self, node: ast.AST) -> int:
        """Calcula complexidade ciclomática simplificada."""
        complexity = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.While, ast.For, ast.ExceptHandler,
                                  ast.With, ast.Assert, ast.BoolOp)):
                complexity += 1
        return complexity

    def _find_bugs(self, arquivo: str, codigo: str, linhas: List[str]) -> List[CodeFinding]:
        """Detecta padrões de bugs."""
        findings = []

        for pattern_info in self._bug_patterns:
            for match in re.finditer(pattern_info["pattern"], codigo):
                line_no = codigo[:match.start()].count("\n") + 1
                findings.append(CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    mensagem=pattern_info["message"],
                    sugestao=pattern_info["suggestion"],
                    confianca=0.6,
                    regra_id=pattern_info["id"],
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        # AST-based: mutable default args
        try:
            tree = ast.parse(codigo)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for default in node.args.defaults:
                        if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                            findings.append(CodeFinding(
                                arquivo=arquivo,
                                linha_inicio=node.lineno,
                                linha_fim=node.lineno,
                                severidade="medium",
                                categoria="bug",
                                mensagem="Mutable default argument",
                                sugestao="Use None como default e crie dentro da função",
                                confianca=0.95,
                                regra_id="mutable_default_arg",
                            ))
        except SyntaxError:
            pass

        return findings

    def _check_security(self, arquivo: str, codigo: str, linhas: List[str]) -> List[CodeFinding]:
        """SAST básico - verifica padrões de segurança."""
        findings = []

        for pattern_info in self._security_patterns:
            for match in re.finditer(pattern_info["pattern"], codigo, re.IGNORECASE):
                line_no = codigo[:match.start()].count("\n") + 1
                findings.append(CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade=pattern_info["severity"],
                    categoria=pattern_info["category"],
                    mensagem=pattern_info["message"],
                    sugestao=pattern_info["suggestion"],
                    confianca=0.7,
                    regra_id=pattern_info["id"],
                    codigo_trecho=linhas[line_no - 1].strip() if line_no <= len(linhas) else "",
                ))

        return findings

    def _check_performance(self, arquivo: str, codigo: str, linhas: List[str]) -> List[CodeFinding]:
        """Verifica padrões de performance."""
        findings = []

        # Loop em loop (O(n²))
        if re.search(r"for\s+\w+\s+in.*:\s*\n\s*for\s+\w+\s+in", codigo):
            for match in re.finditer(r"for\s+\w+\s+in.*:\s*\n\s*for\s+\w+\s+in", codigo):
                line_no = codigo[:match.start()].count("\n") + 1
                findings.append(CodeFinding(
                    arquivo=arquivo,
                    linha_inicio=line_no,
                    linha_fim=line_no,
                    severidade="medium",
                    categoria="performance",
                    mensagem="Possível loop aninhado O(n²)",
                    sugestao="Considere usar set/dict para lookup O(1) ou itertools",
                    confianca=0.5,
                    regra_id="nested_loop",
                ))

        # String concatenation em loop
        if re.search(r"\+=.*str|join.*for", codigo):
            findings.append(CodeFinding(
                arquivo=arquivo,
                linha_inicio=1,
                linha_fim=len(linhas),
                severidade="low",
                categoria="performance",
                mensagem="Concatenação de strings em loop",
                sugestao="Use list.append() + ''.join() ou io.StringIO",
                confianca=0.4,
                regra_id="string_concat_loop",
            ))

        return findings

    def _check_architecture(self, arquivo: str, codigo: str, linhas: List[str]) -> List[CodeFinding]:
        """Verifica questões arquiteturais."""
        findings = []

        # God class (muitos métodos)
        try:
            tree = ast.parse(codigo)
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                    if len(methods) > 20:
                        findings.append(CodeFinding(
                            arquivo=arquivo,
                            linha_inicio=node.lineno,
                            linha_fim=node.end_lineno or node.lineno,
                            severidade="medium",
                            categoria="architecture",
                            mensagem=f"Classe com muitos métodos ({len(methods)}) - possível God Class",
                            sugestao="Considere separar responsabilidades (SRP)",
                            confianca=0.7,
                            regra_id="god_class",
                        ))
        except SyntaxError:
            pass

        return findings

    def _gerar_relatorio(self, findings: List[CodeFinding], metricas: Dict) -> str:
        """Gera relatório em markdown."""
        lines = [
            "# Code Review Report",
            f"**Agente:** {self.agent_id}",
            f"**Timestamp:** {datetime.now().isoformat()}",
            f"**Total findings:** {len(findings)}",
            "",
            "## Resumo por Severidade",
        ]
        for sev, count in metricas["findings_por_severidade"].items():
            if count > 0:
                lines.append(f"- **{sev.upper()}**: {count}")

        lines.append("\n## Resumo por Categoria")
        for cat, count in metricas["findings_por_categoria"].items():
            lines.append(f"- **{cat}**: {count}")

        if findings:
            lines.append("\n## Findings Detalhados")
            for f in sorted(findings, key=lambda x: {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}[x.severidade]):
                lines.append(f"\n### {f.severidade.upper()}: {f.categoria} - {f.arquivo}:{f.linha_inicio}")
                lines.append(f"**Regra:** {f.regra_id} | **Confiança:** {f.confianca:.0%}")
                lines.append(f"**Mensagem:** {f.mensagem}")
                lines.append(f"**Sugestão:** {f.sugestao}")
                if f.codigo_trecho:
                    lines.append(f"\n```python\n{f.codigo_trecho[:200]}\n```")

        return "\n".join(lines)