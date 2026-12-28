"""Agentes Especializados - F15: Code Reviewer, Research Assistant, Architect, Doc Writer, Security Analyst, Perf Profiler, Test Generator, Refactor."""

from typing import Dict, List, Optional

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
    create_specialized_agent,
)

from mnemo.agentes.especializados.code_reviewer import CodeReviewerAgent
from mnemo.agentes.especializados.research_assistant import ResearchAssistantAgent
from mnemo.agentes.especializados.architect import ArchitectAgent
from mnemo.agentes.especializados.doc_writer import DocWriterAgent
from mnemo.agentes.especializados.security_analyst import SecurityAnalystAgent
from mnemo.agentes.especializados.perf_profiler import PerfProfilerAgent
from mnemo.agentes.especializados.test_generator import TestGeneratorAgent
from mnemo.agentes.especializados.refactor import RefactorAgent

__all__ = [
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
]

# Catálogo de agentes disponíveis
AGENTES_ESPECIALIZADOS = {
    "code_reviewer": {
        "class": CodeReviewerAgent,
        "nome": "Code Reviewer",
        "descricao": "Revisão automática de código: estilo, bugs, segurança, performance",
        "capabilities": [
            "recall_code", "analyze_diff_semantic", "check_style",
            "find_bugs", "check_security", "suggest_improvements",
            "generate_review_report"
        ],
    },
    "research_assistant": {
        "class": ResearchAssistantAgent,
        "nome": "Research Assistant",
        "descricao": "Pesquisa profunda: coleta, sintetiza, cita fontes",
        "capabilities": [
            "recall_entities", "recall_code", "web_search",
            "synthesize_findings", "fact_check", "generate_report",
            "track_sources"
        ],
    },
    "architect": {
        "class": ArchitectAgent,
        "nome": "Architect",
        "descricao": "Design de sistemas: ADRs, diagramas, trade-offs",
        "capabilities": [
            "recall_code", "recall_temporal", "analyze_architecture",
            "generate_adr", "analyze_tradeoffs", "suggest_patterns",
            "diagram_architecture", "review_design"
        ],
    },
    "doc_writer": {
        "class": DocWriterAgent,
        "nome": "Doc Writer",
        "descricao": "Documentação técnica: API docs, guias, changelogs",
        "capabilities": [
            "recall_code", "generate_embeddings", "generate_api_docs",
            "write_guide", "update_changelog", "lint_documentation",
            "translate_docs", "extract_examples"
        ],
    },
    "security_analyst": {
        "class": SecurityAnalystAgent,
        "nome": "Security Analyst",
        "descricao": "Análise de segurança: vulns, secrets, compliance",
        "capabilities": [
            "recall_code", "scan_secrets", "check_dependencies",
            "analyze_auth", "check_compliance", "generate_threat_model",
            "penetration_test_hints"
        ],
    },
    "perf_profiler": {
        "class": PerfProfilerAgent,
        "nome": "Perf Profiler",
        "descricao": "Análise de performance: bottlenecks, otimizações",
        "capabilities": [
            "recall_code", "analyze_profile", "find_bottlenecks",
            "suggest_optimizations", "benchmark_comparison",
            "memory_analysis"
        ],
    },
    "test_generator": {
        "class": TestGeneratorAgent,
        "nome": "Test Generator",
        "descricao": "Gera testes: unit, integration, property-based, mutation",
        "capabilities": [
            "recall_code", "analyze_code_for_tests", "generate_unit_tests",
            "generate_integration_tests", "generate_property_tests",
            "find_coverage_gaps", "mutate_tests"
        ],
    },
    "refactor": {
        "class": RefactorAgent,
        "nome": "Refactor",
        "descricao": "Refatoração segura: extract, inline, move, rename",
        "capabilities": [
            "recall_code", "analyze_coupling", "plan_refactor",
            "execute_refactor", "verify_tests_pass", "suggest_modularization"
        ],
    },
}


def listar_agentes_especializados() -> List[Dict]:
    """Retorna lista de agentes especializados disponíveis."""
    return [
        {
            "id": agent_id,
            "nome": info["nome"],
            "descricao": info["descricao"],
            "capabilities": info["capabilities"],
        }
        for agent_id, info in AGENTES_ESPECIALIZADOS.items()
    ]


def get_agente_info(agent_id: str) -> Optional[Dict]:
    """Retorna info de um agente específico (sem a classe para serialização)."""
    info = AGENTES_ESPECIALIZADOS.get(agent_id)
    if info is None:
        return None
    # Retorna cópia sem a classe para permitir serialização
    return {
        "id": agent_id,
        "nome": info["nome"],
        "descricao": info["descricao"],
        "capabilities": info["capabilities"],
    }