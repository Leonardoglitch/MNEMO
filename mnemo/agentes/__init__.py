"""Agentes Autônomos de Memória - Auto-curadoria, Sumarização, Consistência, Insights, Manutenção + Especializados (F15)."""

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult
from mnemo.agentes.curador import CuratorAgent
from mnemo.agentes.summarizador import SummarizerAgent
from mnemo.agentes.consistencia import ConsistencyAgent
from mnemo.agentes.insight import InsightAgent
from mnemo.agentes.manutencao import MaintenanceAgent
from mnemo.agentes.orchestrator import AgentOrchestrator

# Agentes Especializados (F15)
from mnemo.agentes.especializados import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
    create_specialized_agent,
    CodeReviewerAgent,
    ResearchAssistantAgent,
    ArchitectAgent,
    DocWriterAgent,
    SecurityAnalystAgent,
    PerfProfilerAgent,
    TestGeneratorAgent,
    RefactorAgent,
    AGENTES_ESPECIALIZADOS,
    listar_agentes_especializados,
    get_agente_info,
)

__all__ = [
    # Base (F12)
    "BaseAgent",
    "AgentConfig",
    "AgentResult",
    "CuratorAgent",
    "SummarizerAgent",
    "ConsistencyAgent",
    "InsightAgent",
    "MaintenanceAgent",
    "AgentOrchestrator",
    # Especializados (F15)
    "SpecializedAgent",
    "SpecializedAgentConfig",
    "AgentTask",
    "AgentTaskResult",
    "create_specialized_agent",
    "CodeReviewerAgent",
    "ResearchAssistantAgent",
    "ArchitectAgent",
    "DocWriterAgent",
    "SecurityAnalystAgent",
    "PerfProfilerAgent",
    "TestGeneratorAgent",
    "RefactorAgent",
    "AGENTES_ESPECIALIZADOS",
    "listar_agentes_especializados",
    "get_agente_info",
]