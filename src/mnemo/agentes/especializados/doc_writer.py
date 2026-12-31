"""DocWriterAgent - Documentação técnica automatizada."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class DocSection:
    """Seção de documentação."""
    titulo: str
    conteudo: str
    nivel: int = 1
    exemplos: List[str] = field(default_factory=list)


@dataclass
class APIDoc:
    """Documentação de API."""
    endpoint: str
    metodo: str
    descricao: str
    parametros: List[Dict[str, Any]] = field(default_factory=list)
    resposta: Dict[str, Any] = field(default_factory=dict)
    exemplos: List[Dict[str, str]] = field(default_factory=list)


class DocWriterAgent(SpecializedAgent):
    """Agente especializado em documentação técnica."""

    @property
    def agent_id(self) -> str:
        return "doc_writer"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "generate_embeddings",
            "generate_api_docs",
            "write_guide",
            "update_changelog",
            "lint_documentation",
            "translate_docs",
            "extract_examples",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._templates = self._init_templates()

    def _init_templates(self) -> Dict[str, str]:
        """Templates de documentação."""
        return {
            "api_endpoint": """## {metodo} {endpoint}

{descricao}

### Parâmetros
| Nome | Tipo | Obrigatório | Descrição |
|------|------|-------------|-----------|
{parametros}

### Resposta
```json
{resposta}
```

### Exemplo
```bash
{exemplo}
```""",
            "guide": """# {titulo}

## Visão Geral
{visao_geral}

## Pré-requisitos
{pre_requisitos}

## Passos
{passos}

## Exemplos
{exemplos}

## Troubleshooting
{troubleshooting}

## Referências
{referencias}
""",
            "changelog": """# Changelog

## [{versao}] - {data}
{entradas}
""",
        }

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa geração de documentação."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "generate")  # generate, guide, changelog, lint, translate, examples
        
        metricas = {"action": action}

        try:
            if action == "generate":
                result = await self._generate_api_docs(input_data)
            elif action == "guide":
                result = await self._write_guide(input_data)
            elif action == "changelog":
                result = await self._update_changelog(input_data)
            elif action == "lint":
                result = await self._lint_documentation(input_data)
            elif action == "translate":
                raise NotImplementedError("Ação \'translate\' ainda não implementada")
            elif action == "examples":
                result = await self._extract_examples(input_data)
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

    async def _generate_api_docs(self, input_data: Dict) -> Dict[str, Any]:
        """Gera documentação de API (OpenAPI/Swagger)."""
        codebase_path = input_data.get("codebase_path", ".")
        format_output = input_data.get("format", "markdown")  # markdown, openapi
        include_private = input_data.get("include_private", False)

        endpoints = []
        metricas = {"endpoints_encontrados": 0, "arquivos_analisados": 0}

        # Busca endpoints FastAPI/Flask
        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file) or ".git" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                metricas["arquivos_analisados"] += 1
                file_endpoints = self._extrair_endpoints(py_file, content)
                endpoints.extend(file_endpoints)
            except Exception:
                pass

        metricas["endpoints_encontrados"] = len(endpoints)

        if format_output == "openapi":
            output = self._gerar_openapi_spec(endpoints)
        else:
            output = self._gerar_markdown_api(endpoints)

        return {
            "output": output,
            "metricas": metricas,
        }

    def _extrair_endpoints(self, filepath: Path, content: str) -> List[APIDoc]:
        """Extrai endpoints de arquivos Python (FastAPI/Flask)."""
        endpoints = []
        
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return endpoints

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                # Procura decorators de rota
                for decorator in node.decorator_list:
                    route_info = self._parse_route_decorator(decorator)
                    if route_info:
                        endpoint = APIDoc(
                            endpoint=route_info["path"],
                            metodo=route_info["method"],
                            descricao=ast.get_docstring(node) or f"Endpoint {route_info['method']} {route_info['path']}",
                            parametros=self._extrair_parametros(node),
                            resposta=self._extrair_resposta(node),
                        )
                        endpoints.append(endpoint)

        return endpoints

    def _parse_route_decorator(self, decorator: ast.AST) -> Optional[Dict]:
        """Parseia decorator de rota (@app.get, @router.post, etc.)."""
        if isinstance(decorator, ast.Call):
            # @app.get("/path")
            if isinstance(decorator.func, ast.Attribute):
                method = decorator.func.attr.upper()
                if method in ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]:
                    if decorator.args and isinstance(decorator.args[0], ast.Constant):
                        return {"method": method, "path": decorator.args[0].value}
            elif isinstance(decorator.func, ast.Name):
                # @get("/path") - menos comum
                pass
        elif isinstance(decorator, ast.Attribute):
            # @app.get - sem parâmetros (raro)
            pass
        return None

    def _extrair_parametros(self, node: ast.FunctionDef) -> List[Dict[str, Any]]:
        """Extrai parâmetros da função."""
        params = []
        for arg in node.args.args:
            if arg.arg in ["self", "cls", "request", "response"]:
                continue
            
            param_type = "string"
            if arg.annotation:
                if isinstance(arg.annotation, ast.Name):
                    param_type = arg.annotation.id.lower()
                elif isinstance(arg.annotation, ast.Subscript):
                    param_type = "array" if arg.annotation.value.id == "List" else "object"

            params.append({
                "nome": arg.arg,
                "tipo": param_type,
                "obrigatorio": arg.arg not in [a.arg for a in node.args.defaults],
                "descricao": f"Parâmetro {arg.arg}",
            })
        return params

    def _extrair_resposta(self, node: ast.FunctionDef) -> Dict[str, Any]:
        """Extrai tipo de resposta da anotação de retorno."""
        if node.returns:
            if isinstance(node.returns, ast.Name):
                return {"tipo": node.returns.id}
            elif isinstance(node.returns, ast.Subscript):
                return {"tipo": f"{node.returns.value.id}[...]"}
        return {"tipo": "Any"}

    def _gerar_markdown_api(self, endpoints: List[APIDoc]) -> str:
        """Gera documentação em Markdown."""
        lines = [
            "# Documentação da API",
            f"**Gerado em:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Total de endpoints:** {len(endpoints)}",
            "",
        ]

        # Agrupa por path
        by_path = {}
        for ep in endpoints:
            if ep.endpoint not in by_path:
                by_path[ep.endpoint] = []
            by_path[ep.endpoint].append(ep)

        for path, methods in sorted(by_path.items()):
            lines.append(f"\n# {path}")
            for ep in methods:
                lines.append(f"\n## {ep.metodo} {path}")
                lines.append(f"\n{ep.descricao}")
                
                if ep.parametros:
                    lines.append("\n### Parâmetros")
                    lines.append("| Nome | Tipo | Obrigatório | Descrição |")
                    lines.append("|------|------|-------------|-----------|")
                    for p in ep.parametros:
                        lines.append(f"| {p['nome']} | {p['tipo']} | {'Sim' if p['obrigatorio'] else 'Não'} | {p['descricao']} |")
                
                if ep.resposta:
                    lines.append(f"\n### Resposta")
                    lines.append(f"```json\n{json.dumps(ep.resposta, indent=2, ensure_ascii=False)}\n```")

        return "\n".join(lines)

    def _gerar_openapi_spec(self, endpoints: List[APIDoc]) -> Dict[str, Any]:
        """Gera especificação OpenAPI 3.0."""
        paths = {}
        for ep in endpoints:
            if ep.endpoint not in paths:
                paths[ep.endpoint] = {}
            
            params = []
            for p in ep.parametros:
                params.append({
                    "name": p["nome"],
                    "in": "query",  # Simplificado
                    "required": p["obrigatorio"],
                    "schema": {"type": p["tipo"]},
                    "description": p["descricao"],
                })

            paths[ep.endpoint][ep.metodo.lower()] = {
                "summary": ep.descricao.split(".")[0],
                "description": ep.descricao,
                "parameters": params,
                "responses": {
                    "200": {
                        "description": "Sucesso",
                        "content": {
                            "application/json": {
                                "schema": ep.resposta
                            }
                        }
                    }
                }
            }

        return {
            "openapi": "3.0.0",
            "info": {
                "title": "MNEMO API",
                "version": "1.0.0",
                "description": "API gerada automaticamente pelo DocWriterAgent",
            },
            "paths": paths,
        }

    async def _write_guide(self, input_data: Dict) -> Dict[str, Any]:
        """Escreve guia técnico."""
        topic = input_data.get("topic", "")
        audience = input_data.get("audience", "developers")  # developers, architects, beginners
        format_output = input_data.get("format", "markdown")

        # Usa recall para buscar contexto
        context = ""
        if self.recall and topic:
            results = self.recall.recall(consulta=topic, k=5, budget_tokens=1500)
            context = "\n".join([r.texto for r in results])

        # Usa LLM para gerar guia se disponível
        if self.cliente_llm:
            guide = await self._gerar_guia_com_llm(topic, audience, context)
        else:
            guide = self._gerar_guia_template(topic, audience, context)

        metricas = {
            "topico": topic,
            "audiencia": audience,
            "tamanho_chars": len(guide),
            "secoes": guide.count("##"),
        }

        return {
            "output": guide,
            "metricas": metricas,
        }

    async def _gerar_guia_com_llm(self, topic: str, audience: str, context: str) -> str:
        """Gera guia usando LLM."""
        # Simplificado - em produção usaria cliente_llm
        return self._gerar_guia_template(topic, audience, context)

    def _gerar_guia_template(self, topic: str, audience: str, context: str) -> str:
        """Gera guia usando template."""
        return f"""# Guia: {topic}

## Audiência
{audience.capitalize()}

## Visão Geral
Este guia cobre {topic} para {audience}.

## Contexto da Memória
{context[:1000] if context else "Nenhum contexto adicional disponível."}

## Introdução
{topic} é uma funcionalidade importante que...

## Pré-requisitos
- Python 3.10+
- MNEMO instalado

## Passos
1. Configure o ambiente
2. Execute o comando
3. Verifique os resultados

## Exemplos
```bash
# Exemplo básico
python -m mnemo {topic.lower().replace(' ', '_')}
```

## Troubleshooting
| Problema | Solução |
|----------|---------|
| Erro X | Verifique Y |

## Referências
- Documentação oficial
- Código fonte
"""

    async def _update_changelog(self, input_data: Dict) -> Dict[str, Any]:
        """Atualiza/gere changelog seguindo Conventional Commits."""
        commits = input_data.get("commits", [])
        version = input_data.get("version", "unreleased")
        format_output = input_data.get("format", "markdown")

        # Se não tem commits, busca via git temporal (F14)
        if not commits and self.git_store:
            commits = self._buscar_commits_recentes()

        # Categoriza commits
        categories = {
            "feat": "✨ Novas Funcionalidades",
            "fix": "🐛 Correções de Bugs",
            "docs": "📚 Documentação",
            "style": "💄 Estilo",
            "refactor": "♻️ Refatoração",
            "perf": "⚡ Performance",
            "test": "✅ Testes",
            "chore": "🔧 Manutenção",
            "security": "🔒 Segurança",
        }

        categorized = {cat: [] for cat in categories}
        for commit in commits:
            msg = commit.get("message", "")
            for prefix, cat_name in categories.items():
                if msg.startswith(f"{prefix}(") or msg.startswith(f"{prefix}:"):
                    categorized[cat_name].append(msg)
                    break
            else:
                categorized["🔧 Manutenção"].append(msg)

        if format_output == "markdown":
            lines = [
                f"# Changelog",
                f"## [{version}] - {datetime.now().strftime('%Y-%m-%d')}",
                "",
            ]
            for cat_name, msgs in categorized.items():
                if msgs:
                    lines.append(f"### {cat_name}")
                    for msg in msgs:
                        lines.append(f"- {msg}")
                    lines.append("")
            output = "\n".join(lines)
        else:
            output = json.dumps(categorized, indent=2, ensure_ascii=False)

        metricas = {
            "total_commits": len(commits),
            "versao": version,
            "categorias_com_mudancas": sum(1 for v in categorized.values() if v),
        }

        return {
            "output": output,
            "metricas": metricas,
        }

    def _buscar_commits_recentes(self, limit: int = 50) -> List[Dict]:
        """Busca commits recentes via GitLikeStore."""
        if not self.git_store:
            return []
        
        log = self.git_store.log(limite=limit)
        return [{"message": c.get("message", ""), "id": c.get("id", "")} for c in log]

    async def _lint_documentation(self, input_data: Dict) -> Dict[str, Any]:
        """Verifica qualidade da documentação."""
        docs_path = input_data.get("docs_path", ".")
        checks = input_data.get("checks", ["links", "examples", "completeness", "style"])

        issues = []
        metricas = {"arquivos_verificados": 0, "issues_encontrados": 0}

        for md_file in Path(docs_path).rglob("*.md"):
            if "__pycache__" in str(md_file) or ".git" in str(md_file):
                continue
            try:
                content = md_file.read_text(encoding="utf-8")
                metricas["arquivos_verificados"] += 1
                file_issues = self._verificar_documento(md_file, content, checks)
                issues.extend(file_issues)
            except Exception:
                pass

        metricas["issues_encontrados"] = len(issues)

        # Agrupa por severidade
        by_severity = {"error": [], "warning": [], "info": []}
        for issue in issues:
            by_severity[issue["severidade"]].append(issue)

        return {
            "output": {
                "issues": issues,
                "resumo": {k: len(v) for k, v in by_severity.items()},
            },
            "metricas": metricas,
        }

    def _verificar_documento(self, filepath: Path, content: str, checks: List[str]) -> List[Dict]:
        """Verifica um documento markdown."""
        issues = []
        lines = content.splitlines()

        for i, line in enumerate(lines, 1):
            # Links quebrados (básico)
            if "links" in checks:
                # Procura links markdown [text](url)
                for match in re.finditer(r'\[([^\]]+)\]\(([^)]+)\)', line):
                    url = match.group(2)
                    if url.startswith("http") and " " in url:
                        issues.append({
                            "arquivo": str(filepath),
                            "linha": i,
                            "severidade": "warning",
                            "tipo": "broken_link",
                            "mensagem": f"Link com espaço: {url}",
                        })

            # Exemplos de código sem linguagem
            if "examples" in checks:
                if line.strip() == "```" and i < len(lines):
                    # Verifica se próximo bloco tem linguagem
                    pass

            # TODO/FIXME
            if "completeness" in checks:
                if "TODO" in line or "FIXME" in line or "XXX" in line:
                    issues.append({
                        "arquivo": str(filepath),
                        "linha": i,
                        "severidade": "info",
                        "tipo": "todo",
                        "mensagem": f"Marcador encontrado: {line.strip()[:80]}",
                    })

        return issues

    async def _translate_docs(self, input_data: Dict) -> Dict[str, Any]:
        """Traduz documentação."""
        source_text = input_data.get("text", "")
        target_lang = input_data.get("target_lang", "en")
        source_lang = input_data.get("source_lang", "pt")

        if not source_text:
            return {"output": {"erro": "Texto não fornecido"}, "metricas": {}}

        # Em produção usaria LLM ou API de tradução
        translated = f"[TRADUZIDO para {target_lang}] {source_text}"

        return {
            "output": {"translated_text": translated},
            "metricas": {
                "source_lang": source_lang,
                "target_lang": target_lang,
                "chars": len(source_text),
            },
        }

    async def _extract_examples(self, input_data: Dict) -> Dict[str, Any]:
        """Extrai exemplos executáveis do código."""
        codebase_path = input_data.get("codebase_path", ".")
        min_lines = input_data.get("min_lines", 3)
        max_examples = input_data.get("max_examples", 20)

        examples = []
        metricas = {"exemplos_extraidos": 0, "arquivos_analisados": 0}

        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file) or ".git" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                metricas["arquivos_analisados"] += 1
                file_examples = self._extrair_exemplos_arquivo(py_file, content, min_lines)
                examples.extend(file_examples)
            except Exception:
                pass

        examples = examples[:max_examples]
        metricas["exemplos_extraidos"] = len(examples)

        return {
            "output": {"examples": examples},
            "metricas": metricas,
        }

    def _extrair_exemplos_arquivo(self, filepath: Path, content: str, min_lines: int) -> List[Dict]:
        """Extrai exemplos de um arquivo."""
        examples = []
        
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return examples

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Pega função + docstring + body
                func_lines = content.splitlines()[node.lineno - 1:node.end_lineno]
                if len(func_lines) >= min_lines:
                    # Verifica se tem docstring com exemplo
                    docstring = ast.get_docstring(node) or ""
                    if ">>>" in docstring or "example" in docstring.lower() or "exemplo" in docstring.lower():
                        examples.append({
                            "arquivo": str(filepath),
                            "funcao": node.name,
                            "linha_inicio": node.lineno,
                            "linha_fim": node.end_lineno,
                            "codigo": "\n".join(func_lines),
                            "docstring": docstring[:500],
                        })

        return examples