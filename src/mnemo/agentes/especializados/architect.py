"""ArchitectAgent - Arquiteto de software."""

from __future__ import annotations

import ast
import json
import re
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
class ArchitectureComponent:
    """Componente arquitetural."""
    nome: str
    tipo: str  # module, class, service, database, external
    arquivo: str
    dependencias: List[str] = field(default_factory=list)
    metricas: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ADR:
    """Architecture Decision Record."""
    id: str
    titulo: str
    status: str  # proposed, accepted, deprecated, superseded
    contexto: str
    decisao: str
    consequencias: List[str]
    alternativas: List[Dict[str, str]]
    tags: List[str] = field(default_factory=list)
    data: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d"))


@dataclass
class TradeoffAnalysis:
    """Análise de trade-offs."""
    decisao: str
    opcoes: List[Dict[str, Any]]
    criterios: List[str]
    matriz: List[List[float]]  # opcao x criterio
    recomendacao: str
    justificativa: str


class ArchitectAgent(SpecializedAgent):
    """Agente especializado em arquitetura de software."""

    @property
    def agent_id(self) -> str:
        return "architect"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_code",
            "recall_temporal",
            "analyze_architecture",
            "generate_adr",
            "analyze_tradeoffs",
            "suggest_patterns",
            "diagram_architecture",
            "review_design",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._patterns_catalog = self._init_patterns_catalog()

    def _init_patterns_catalog(self) -> Dict[str, Dict]:
        """Catálogo de padrões arquiteturais."""
        return {
            "layered": {
                "nome": "Arquitetura em Camadas",
                "descricao": "Separação em camadas (apresentação, negócio, dados)",
                "quando_usar": "Apps tradicionais, separação clara de responsabilidades",
                "tradeoffs": ["+ Simples", "+ Testável", "- Pode criar dependências circulares"],
            },
            "hexagonal": {
                "nome": "Arquitetura Hexagonal (Ports & Adapters)",
                "descricao": "Core isolado, adapters para infraestrutura",
                "quando_usar": "Domínio complexo, múltiplas interfaces, testabilidade",
                "tradeoffs": ["+ Desacoplado", "+ Testável", "+ Flexível", "- Mais complexo"],
            },
            "cqrs": {
                "nome": "CQRS (Command Query Responsibility Segregation)",
                "descricao": "Separação de leitura e escrita",
                "quando_usar": "Escalabilidade de leitura, modelos complexos, event sourcing",
                "tradeoffs": ["+ Escalável", "+ Otimizado", "- Complexidade", "- Consistência eventual"],
            },
            "event_sourcing": {
                "nome": "Event Sourcing",
                "descricao": "Estado como sequência de eventos",
                "quando_usar": "Auditoria completa, temporal queries, rebuild state",
                "tradeoffs": ["+ Auditoria", "+ Time-travel", "- Complexidade", "- Storage"],
            },
            "microservices": {
                "nome": "Microserviços",
                "descricao": "Serviços pequenos, independentes, deployável",
                "quando_usar": "Times grandes, deploy independente, escalabilidade seletiva",
                "tradeoffs": ["+ Autonomia", "+ Escalabilidade", "- Operacional", "- Latência"],
            },
            "modular_monolith": {
                "nome": "Modular Monolith",
                "descricao": "Monolito com módulos bem definidos",
                "quando_usar": "Times pequenos/médios, simplicidade operacional, domínio coeso",
                "tradeoffs": ["+ Simples", "+ Deploy", "+ Performance", "- Acoplamento risco"],
            },
        }

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa análise arquitetural."""
        inicio = datetime.now()
        
        input_data = task.input
        action = input_data.get("action", "analyze")  # analyze, adr, tradeoff, pattern, diagram, review
        
        metricas = {"action": action}

        try:
            if action == "analyze":
                result = await self._analyze_architecture(input_data)
            elif action == "adr":
                result = await self._generate_adr(input_data)
            elif action == "tradeoff":
                result = await self._analyze_tradeoffs(input_data)
            elif action == "pattern":
                result = await self._suggest_patterns(input_data)
            elif action == "diagram":
                result = await self._diagram_architecture(input_data)
            elif action == "review":
                result = await self._review_design(input_data)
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

    async def _analyze_architecture(self, input_data: Dict) -> Dict[str, Any]:
        """Analisa arquitetura de um codebase."""
        codebase_path = input_data.get("codebase_path", ".")
        output_format = input_data.get("output", "markdown")

        components = []
        metricas = {
            "total_arquivos": 0,
            "total_linhas": 0,
            "modulos": 0,
            "classes": 0,
            "funcoes": 0,
            "acoplamento_medio": 0.0,
            "coesao_media": 0.0,
        }

        # Varre codebase
        for py_file in Path(codebase_path).rglob("*.py"):
            if "__pycache__" in str(py_file) or ".git" in str(py_file):
                continue
            try:
                content = py_file.read_text(encoding="utf-8")
                metricas["total_arquivos"] += 1
                metricas["total_linhas"] += len(content.splitlines())
                
                comp = self._analisar_arquivo(py_file, content)
                if comp:
                    components.append(comp)
                    metricas["classes"] += len([c for c in comp.metricas.get("classes", [])])
                    metricas["funcoes"] += comp.metricas.get("funcoes", 0)
            except Exception:
                pass

        # Calcula acoplamento
        if components:
            metricas["acoplamento_medio"] = self._calcular_acoplamento(components)
            metricas["modulos"] = len(set(c.arquivo for c in components))

        # Identifica padrões
        padroes_detectados = self._detectar_padroes(components)

        # Gera saída
        if output_format == "json":
            output = {
                "components": [c.__dict__ for c in components],
                "metricas": metricas,
                "padroes": padroes_detectados,
            }
        else:
            output = self._gerar_relatorio_arquitetura(components, metricas, padroes_detectados)

        return {"output": output, "metricas": metricas}

    def _analisar_arquivo(self, filepath: Path, content: str) -> Optional[ArchitectureComponent]:
        """Analisa um arquivo Python."""
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return None

        classes = []
        funcoes = []
        imports = []
        dependencies = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                methods = [n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                classes.append({
                    "nome": node.name,
                    "linha": node.lineno,
                    "metodos": len(methods),
                    "bases": [b.id if isinstance(b, ast.Name) else str(b) for b in node.bases],
                })
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not any(isinstance(p, ast.ClassDef) for p in ast.walk(node) if p != node):
                    funcoes.append({"nome": node.name, "linha": node.lineno})
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    imports.append(alias.name)
                    dependencies.add(alias.name.split(".")[0])

        return ArchitectureComponent(
            nome=filepath.stem,
            tipo="module",
            arquivo=str(filepath),
            dependencias=list(dependencies),
            metricas={
                "classes": classes,
                "funcoes": len(funcoes),
                "imports": imports,
                "linhas": len(content.splitlines()),
            }
        )

    def _calcular_acoplamento(self, components: List[ArchitectureComponent]) -> float:
        """Calcula acoplamento médio (afferent + efferent)."""
        if not components:
            return 0.0
        
        total_coupling = 0
        for c in components:
            # Efferent: quantos outros módulos este depende
            efferent = len(c.dependencias)
            # Afferent: quantos dependem deste (simplificado)
            afferent = sum(1 for other in components if c.nome in other.dependencias)
            total_coupling += efferent + afferent
        
        return total_coupling / len(components)

    def _detectar_padroes(self, components: List[ArchitectureComponent]) -> List[Dict]:
        """Detecta padrões arquiteturais no código."""
        padroes = []
        
        # Verifica se tem estrutura em camadas
        layers = {"presentation": 0, "business": 0, "data": 0}
        for c in components:
            path = c.arquivo.lower()
            if any(x in path for x in ["view", "controller", "api", "handler", "ui"]):
                layers["presentation"] += 1
            elif any(x in path for x in ["service", "use_case", "domain", "business"]):
                layers["business"] += 1
            elif any(x in path for x in ["repository", "dao", "model", "entity", "orm", "db"]):
                layers["data"] += 1
        
        if all(v > 0 for v in layers.values()):
            padroes.append({
                "padrao": "layered",
                "confianca": 0.8,
                "evidencia": layers,
            })

        # Verifica hexagonal (ports/adapters)
        has_ports = any("port" in c.arquivo.lower() for c in components)
        has_adapters = any("adapter" in c.arquivo.lower() for c in components)
        if has_ports and has_adapters:
            padroes.append({
                "padrao": "hexagonal",
                "confianca": 0.9,
                "evidencia": {"ports": has_ports, "adapters": has_adapters},
            })

        return padroes

    async def _generate_adr(self, input_data: Dict) -> Dict[str, Any]:
        """Gera Architecture Decision Record."""
        context = input_data.get("context", "")
        decision = input_data.get("decision", "")
        alternatives = input_data.get("alternatives", [])
        consequences = input_data.get("consequences", [])
        tags = input_data.get("tags", [])

        # Usa LLM para enriquecer se disponível
        if self.cliente_llm and (not decision or not consequences):
            enriched = await self._enriquecer_adr_com_llm(context, decision, alternatives)
            decision = enriched.get("decision", decision)
            consequences = enriched.get("consequences", consequences)
            alternatives = enriched.get("alternatives", alternatives)

        adr = ADR(
            id=f"ADR-{datetime.now().strftime('%Y%m%d')}-{hash(context) % 10000:04d}",
            titulo=input_data.get("title", "Decisão Arquitetural"),
            status="proposed",
            contexto=context,
            decisao=decision,
            consequencias=consequences,
            alternativas=alternatives,
            tags=tags,
        )

        return {
            "output": adr.__dict__,
            "metricas": {"adr_gerado": True},
        }

    async def _enriquecer_adr_com_llm(self, context: str, decision: str, alternatives: List) -> Dict:
        """Usa LLM para enriquecer ADR."""
        # Simplificado - em produção usaria o cliente_llm
        return {
            "decision": decision or "Decisão baseada no contexto fornecido",
            "consequences": ["Consequência 1", "Consequência 2"],
            "alternatives": alternatives or [{"opcao": "Alternativa 1", "pros": [], "contras": []}],
        }

    async def _analyze_tradeoffs(self, input_data: Dict) -> Dict[str, Any]:
        """Analisa trade-offs entre opções."""
        options = input_data.get("options", [])
        criteria = input_data.get("criteria", ["performance", "complexidade", "manutenibilidade", "custo"])
        weights = input_data.get("weights", {c: 1.0 for c in criteria})

        if not options:
            return {"output": {"erro": "Nenhuma opção fornecida"}, "metricas": {}}

        # Matriz de scores (0-10) - em produção viria de análise/LLM
        matriz = []
        for opt in options:
            scores = []
            for crit in criteria:
                # Score heurístico baseado no nome da opção
                score = self._estimar_score(opt, crit)
                scores.append(score * weights.get(crit, 1.0))
            matriz.append(scores)

        # Calcula weighted scores
        weighted_totals = [sum(row) for row in matriz]
        best_idx = weighted_totals.index(max(weighted_totals))
        recomendacao = options[best_idx]

        analysis = TradeoffAnalysis(
            decisao=input_data.get("decision_context", "Escolha arquitetural"),
            opcoes=[{"nome": o, "scores": dict(zip(criteria, matriz[i]))} for i, o in enumerate(options)],
            criterios=criteria,
            matriz=matriz,
            recomendacao=recomendacao,
            justificativa=f"Maior score ponderado: {weighted_totals[best_idx]:.1f}",
        )

        return {
            "output": analysis.__dict__,
            "metricas": {"opcoes_analisadas": len(options)},
        }

    def _estimar_score(self, option: str, criterion: str) -> float:
        """Estima score heurístico."""
        option_lower = option.lower()
        heuristics = {
            "performance": {"microserviços": 8, "cqrs": 7, "event_sourcing": 6, "modular_monolith": 7, "monolito": 9},
            "complexidade": {"microserviços": 3, "cqrs": 4, "event_sourcing": 3, "modular_monolith": 7, "monolito": 8},
            "manutenibilidade": {"microserviços": 6, "cqrs": 6, "event_sourcing": 5, "modular_monolith": 8, "monolito": 7},
            "custo": {"microserviços": 4, "cqrs": 6, "event_sourcing": 5, "modular_monolith": 8, "monolito": 9},
        }
        return heuristics.get(criterion, {}).get(option_lower, 5.0)

    async def _suggest_patterns(self, input_data: Dict) -> Dict[str, Any]:
        """Sugere padrões arquiteturais."""
        problem = input_data.get("problem", "")
        context = input_data.get("context", "")

        suggestions = []
        for pid, pinfo in self._patterns_catalog.items():
            # Match simples baseado em palavras-chave
            score = 0
            keywords = {
                "layered": ["camada", "separação", "tradicional", "simples"],
                "hexagonal": ["testável", "desacoplado", "múltiplas interfaces", "domínio complexo"],
                "cqrs": ["leitura", "escrita", "escalabilidade", "performance"],
                "event_sourcing": ["auditoria", "histórico", "temporal", "rebuild"],
                "microservices": ["times grandes", "deploy independente", "escalabilidade"],
                "modular_monolith": ["times pequenos", "simplicidade", "monolito"],
            }
            for kw in keywords.get(pid, []):
                if kw in problem.lower() or kw in context.lower():
                    score += 1
            
            if score > 0:
                suggestions.append({
                    "padrao": pid,
                    "nome": pinfo["nome"],
                    "descricao": pinfo["descricao"],
                    "score": score,
                    "tradeoffs": pinfo["tradeoffs"],
                })

        suggestions.sort(key=lambda x: x["score"], reverse=True)

        return {
            "output": {"sugestoes": suggestions[:3]},
            "metricas": {"padroes_sugeridos": len(suggestions)},
        }

    async def _diagram_architecture(self, input_data: Dict) -> Dict[str, Any]:
        """Gera diagrama de arquitetura (Mermaid)."""
        codebase_path = input_data.get("codebase_path", ".")
        diagram_type = input_data.get("type", "mermaid")  # mermaid, plantuml
        
        # Analisa codebase
        arch_result = await self._analyze_architecture({"codebase_path": codebase_path})
        components = arch_result.get("output", {}).get("components", [])

        if diagram_type == "mermaid":
            diagram = self._gerar_mermaid(components)
        else:
            diagram = self._gerar_plantuml(components)

        return {
            "output": {"diagram": diagram, "type": diagram_type},
            "metricas": {"componentes_diagramados": len(components)},
        }

    def _gerar_mermaid(self, components: List[Dict]) -> str:
        """Gera diagrama Mermaid."""
        lines = ["graph TD"]
        
        # Agrupa por tipo
        modules = [c for c in components if c.get("tipo") == "module"]
        
        for m in modules[:20]:  # Limita
            node_id = m["nome"].replace("-", "_").replace(".", "_")
            lines.append(f"    {node_id}[{m['nome']}]")
            for dep in m.get("dependencias", [])[:5]:
                dep_id = dep.replace("-", "_").replace(".", "_")
                lines.append(f"    {node_id} --> {dep_id}")

        return "\n".join(lines)

    def _gerar_plantuml(self, components: List[Dict]) -> str:
        """Gera diagrama PlantUML."""
        lines = ["@startuml", "package \"Architecture\" {"]
        
        for m in components[:20]:
            lines.append(f"  component {m['nome']}")
            for dep in m.get("dependencias", [])[:5]:
                lines.append(f"  {m['nome']} --> {dep}")

        lines.extend(["}", "@enduml"])
        return "\n".join(lines)

    async def _review_design(self, input_data: Dict) -> Dict[str, Any]:
        """Revisa proposta de design."""
        proposal = input_data.get("proposal", "")
        criteria = input_data.get("criteria", ["clareness", "completeness", "feasibility", "risks"])

        review = {
            "score_global": 0,
            "criterios": {},
            "pontos_fortes": [],
            "pontos_fracos": [],
            "riscos": [],
            "recomendacoes": [],
        }

        # Análise heurística
        if len(proposal) < 100:
            review["pontos_fracos"].append("Proposta muito curta - falta detalhes")
            review["criterios"]["completeness"] = 3
        else:
            review["criterios"]["completeness"] = 7

        if any(kw in proposal.lower() for kw in ["tradeoff", "alternativa", "prós", "contras"]):
            review["pontos_fortes"].append("Considera trade-offs e alternativas")
            review["criterios"]["feasibility"] = 8
        else:
            review["criterios"]["feasibility"] = 5

        if any(kw in proposal.lower() for kw in ["risco", "mitigação", "fallback", "rollback"]):
            review["pontos_fortes"].append("Aborda riscos e mitigações")
            review["criterios"]["risks"] = 7
        else:
            review["riscos"].append("Não menciona riscos ou plano de rollback")
            review["criterios"]["risks"] = 4

        review["criterios"]["clareness"] = 7 if "\n" in proposal else 5
        review["score_global"] = sum(review["criterios"].values()) / len(review["criterios"])

        return {
            "output": review,
            "metricas": {"score_global": review["score_global"]},
        }

    def _gerar_relatorio_arquitetura(
        self, 
        components: List[ArchitectureComponent], 
        metricas: Dict, 
        padroes: List[Dict]
    ) -> str:
        """Gera relatório de arquitetura em markdown."""
        lines = [
            "# Relatório de Análise Arquitetural",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            "",
            "## Métricas Gerais",
            f"- **Arquivos analisados:** {metricas['total_arquivos']}",
            f"- **Linhas de código:** {metricas['total_linhas']:,}",
            f"- **Módulos:** {metricas['modulos']}",
            f"- **Classes:** {metricas['classes']}",
            f"- **Funções:** {metricas['funcoes']}",
            f"- **Acoplamento médio:** {metricas['acoplamento_medio']:.2f}",
            "",
            "## Padrões Detectados",
        ]
        
        for p in padroes:
            lines.append(f"- **{p['padrao']}** (confiança: {p['confianca']:.0%})")
            for k, v in p.get("evidencia", {}).items():
                lines.append(f"  - {k}: {v}")

        lines.append("\n## Componentes Principais")
        for c in components[:15]:
            lines.append(f"\n### {c.nome} ({c.tipo})")
            lines.append(f"- Arquivo: {c.arquivo}")
            lines.append(f"- Dependências: {len(c.dependencias)}")
            if c.metricas.get("classes"):
                lines.append(f"- Classes: {len(c.metricas['classes'])}")
            if c.metricas.get("funcoes"):
                lines.append(f"- Funções: {c.metricas['funcoes']}")

        return "\n".join(lines)