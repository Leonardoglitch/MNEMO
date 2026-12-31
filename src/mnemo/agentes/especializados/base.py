"""Base para agentes especializados do MNEMO (F15)."""

from __future__ import annotations

from pathlib import Path

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult

if TYPE_CHECKING:
    from mnemo.indexador import Indexador
    from mnemo.memoria import Recall, Reflect, Retain
    from mnemo.temporal import GitLikeStore
    from mnemo.colaborativo.workspace import WorkspaceManager


@dataclass
class SpecializedAgentConfig(AgentConfig):
    """Configuração estendida para agentes especializados."""
    capabilities: List[str] = field(default_factory=list)
    model_id: Optional[str] = None  # Modelo LLM específico
    confianca_minima: float = 0.7
    dry_run: bool = True  # Segurança: dry-run por padrão


class SpecializedAgent(BaseAgent):
    """Base para agentes especializados on-demand."""

    def __init__(
        self,
        memoria: Any,  # Memoria principal
        config: SpecializedAgentConfig,
        *,
        recall: Optional["Recall"] = None,
        reflect: Optional["Reflect"] = None,
        git_store: Optional["GitLikeStore"] = None,
        workspace: Optional["WorkspaceManager"] = None,
        indexador: Optional["Indexador"] = None,
        cliente_llm: Optional[Any] = None,
    ) -> None:
        super().__init__(memoria, config)
        self.config: SpecializedAgentConfig = config
        
        # Dependências MNEMO injetadas
        self.recall = recall
        self.reflect = reflect
        self.git_store = git_store
        self.workspace = workspace
        self.indexador = indexador
        self.cliente_llm = cliente_llm

    @property
    @abstractmethod
    def agent_id(self) -> str:
        """ID único do agente (ex: 'code_reviewer')."""
        pass

    @property
    @abstractmethod
    def capabilities(self) -> List[str]:
        """Lista de capabilities declaradas."""
        pass

    @abstractmethod
    async def execute_specialized(self, task: "AgentTask") -> "AgentTaskResult":
        """Execução específica do domínio."""
        pass

    @property
    def nome(self) -> str:
        """Nome do agente - usa agent_id por padrão."""
        return self.agent_id

    async def executar(self) -> AgentResult:
        """Execução padrão - delega para execute_specialized se task fornecida."""
        # Agentes especializados são on-demand, não agendados
        return AgentResult(
            sucesso=False,
            erro="Use execute_specialized(task) diretamente",
        )

    def _validar_confianca(self, confianca: float) -> bool:
        """Valida se a confiança atende ao threshold."""
        return confianca >= self.config.confianca_minima


@dataclass
class AgentTask:
    """Task para agente especializado."""
    id: str
    agent_id: str
    input: Dict[str, Any]
    contexto: Dict[str, Any] = field(default_factory=dict)
    dry_run: bool = True
    timeout_seg: int = 300


@dataclass
class AgentTaskResult:
    """Resultado de task especializada."""
    task_id: str
    agent_id: str
    status: str  # 'completed', 'failed', 'partial'
    output: Dict[str, Any]
    findings: List[Dict[str, Any]] = field(default_factory=list)
    metricas: Dict[str, Any] = field(default_factory=dict)
    erro: Optional[str] = None
    tempo_ms: int = 0


def create_specialized_agent(
    agent_id: str,
    memoria: Any,
    *,
    recall: Optional["Recall"] = None,
    reflect: Optional["Reflect"] = None,
    git_store: Optional["GitLikeStore"] = None,
    workspace: Optional["WorkspaceManager"] = None,
    indexador: Optional["Indexador"] = None,
    cliente_llm: Optional[Any] = None,
    config_overrides: Optional[Dict[str, Any]] = None,
) -> "SpecializedAgent":
    """Factory para criar agentes especializados."""
    
    from mnemo.agentes.especializados.code_reviewer import CodeReviewerAgent
    from mnemo.agentes.especializados.research_assistant import ResearchAssistantAgent
    from mnemo.agentes.especializados.architect import ArchitectAgent
    from mnemo.agentes.especializados.doc_writer import DocWriterAgent
    from mnemo.agentes.especializados.security_analyst import SecurityAnalystAgent
    from mnemo.agentes.especializados.perf_profiler import PerfProfilerAgent
    from mnemo.agentes.especializados.test_generator import TestGeneratorAgent
    from mnemo.agentes.especializados.refactor import RefactorAgent

    agents_map = {
        "code_reviewer": CodeReviewerAgent,
        "research_assistant": ResearchAssistantAgent,
        "architect": ArchitectAgent,
        "doc_writer": DocWriterAgent,
        "security_analyst": SecurityAnalystAgent,
        "perf_profiler": PerfProfilerAgent,
        "test_generator": TestGeneratorAgent,
        "refactor": RefactorAgent,
    }

    if agent_id not in agents_map:
        raise ValueError(f"Agente desconhecido: {agent_id}. Disponíveis: {list(agents_map.keys())}")

    agent_class = agents_map[agent_id]
    config = SpecializedAgentConfig(
        nome=agent_id,
        ativo=True,
        intervalo_horas=None,  # on-demand
        parametros=config_overrides or {},
    )
    
    agente: SpecializedAgent = agent_class(
        memoria=memoria,
        config=config,
        recall=recall,
        reflect=reflect,
        git_store=git_store,
        workspace=workspace,
        indexador=indexador,
        cliente_llm=cliente_llm,
    )
    return _limitar_a_raiz(agente, agent_id)


def _limitar_a_raiz(agente: SpecializedAgent, agent_id: str) -> SpecializedAgent:
    """Valida os caminhos do pedido contra MNEMO_AGENT_ROOT antes de executar."""
    original = agente.execute_specialized

    async def executar(task: AgentTask) -> AgentTaskResult:
        from mnemo.agentes.test_profiles import resolver_na_raiz

        try:
            entrada = dict(task.input)
            ambito = dict(entrada.get("scope") or {})
            pediu = [d for d in (entrada, ambito) if "codebase_path" in d]
            for dados in pediu:
                dados["codebase_path"] = str(resolver_na_raiz(dados["codebase_path"]))
            if not pediu:
                entrada["codebase_path"] = str(resolver_na_raiz("."))
            if ambito:
                entrada["scope"] = ambito
            base = Path(entrada.get("codebase_path") or ambito["codebase_path"])
            for ficheiro in entrada.get("files") or []:
                resolver_na_raiz(base / ficheiro)
        except ValueError as e:
            return AgentTaskResult(task_id=task.id, agent_id=agent_id, status="failed", output={}, erro=str(e))
        task.input = entrada
        resultado: AgentTaskResult = await original(task)
        return resultado

    setattr(agente, "execute_specialized", executar)
    return agente
