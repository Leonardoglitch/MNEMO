"""ResearchAssistantAgent - Assistente de pesquisa profunda."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from datetime import datetime
from urllib.parse import quote_plus

from mnemo.agentes.especializados.base import (
    SpecializedAgent,
    SpecializedAgentConfig,
    AgentTask,
    AgentTaskResult,
)


@dataclass
class ResearchSource:
    """Fonte de pesquisa."""
    titulo: str
    url: str
    tipo: str  # web, memoria, paper, doc
    conteudo: str
    relevancia: float
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ResearchFinding:
    """Achado de pesquisa."""
    claim: str
    evidence: List[str]
    sources: List[ResearchSource]
    confidence: float
    contradições: List[str] = field(default_factory=list)


class ResearchAssistantAgent(SpecializedAgent):
    """Agente especializado em pesquisa profunda."""

    @property
    def agent_id(self) -> str:
        return "research_assistant"

    @property
    def capabilities(self) -> List[str]:
        return [
            "recall_entities",
            "recall_code",
            "web_search",
            "synthesize_findings",
            "fact_check",
            "generate_report",
            "track_sources",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._search_cache: Dict[str, List[ResearchSource]] = {}

    async def execute_specialized(self, task: AgentTask) -> AgentTaskResult:
        """Executa pesquisa profunda."""
        inicio = datetime.now()
        
        input_data = task.input
        query = input_data.get("query", "")
        depth = input_data.get("depth", "medium")  # shallow, medium, deep
        max_sources = input_data.get("max_sources", 10)
        include_web = input_data.get("include_web", True)
        include_memoria = input_data.get("include_memoria", True)
        format_output = input_data.get("format", "markdown")

        all_sources: List[ResearchSource] = []
        metricas = {
            "query": query,
            "depth": depth,
            "fontes_coletadas": 0,
            "fontes_memoria": 0,
            "fontes_web": 0,
            "findings_gerados": 0,
        }

        try:
            # 1. Coleta de fontes da memória (F5-F14)
            if include_memoria and self.recall:
                memoria_sources = await self._coletar_da_memoria(query, max_sources // 2)
                all_sources.extend(memoria_sources)
                metricas["fontes_memoria"] = len(memoria_sources)

            # 2. Busca web (se habilitado e cliente disponível)
            if include_web and self.cliente_llm:
                web_sources = await self._buscar_web(query, max_sources - len(all_sources))
                all_sources.extend(web_sources)
                metricas["fontes_web"] = len(web_sources)

            # 3. Consolidação via Reflect (F6)
            if self.reflect and all_sources:
                consolidated = self._consolidar_fontes(all_sources)
                metricas["entidades_consolidadas"] = len(consolidated)

            # 4. Síntese e fact-check
            findings = self._sintetizar_findings(query, all_sources)
            metricas["findings_gerados"] = len(findings)

            # 5. Gera relatório
            report = self._gerar_relatorio(query, findings, all_sources, format_output)

            tempo_ms = int((datetime.now() - inicio).total_seconds() * 1000)
            metricas["fontes_coletadas"] = len(all_sources)

            return AgentTaskResult(
                task_id=task.id,
                agent_id=self.agent_id,
                status="completed",
                output={
                    "report": report,
                    "findings": [f.__dict__ for f in findings],
                    "sources": [s.__dict__ for s in all_sources],
                    "metricas": metricas,
                },
                findings=[f.__dict__ for f in findings],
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

    async def _coletar_da_memoria(self, query: str, max_results: int) -> List[ResearchSource]:
        """Coleta fontes da memória MNEMO (Recall híbrido + vetorial)."""
        sources = []
        
        if not self.recall:
            return sources

        # Recall híbrido (BM25 + embeddings)
        resultados = self.recall.recall(
            consulta=query,
            k=max_results,
            budget_tokens=2000,
            explicar=True,
        )

        for r in resultados:
            source = ResearchSource(
                titulo=r.nota_titulo or f"Nota {r.nota_id[:8]}",
                url=f"memoria://{r.nota_caminho}",
                tipo="memoria",
                conteudo=r.texto[:2000],
                relevancia=r.score,
                metadata={
                    "nota_id": r.nota_id,
                    "trecho_id": r.trecho_id,
                    "origem": r.origem,
                    "modo": r.modo,
                    "citacao": r.citacao,
                }
            )
            sources.append(source)

        # Recall vetorial puro para busca semântica
        if hasattr(self.recall, 'recall_vetorial'):
            vetorial = self.recall.recall_vetorial(
                consulta=query,
                k=max_results // 2,
                budget_tokens=1000,
            )
            for r in vetorial:
                source = ResearchSource(
                    titulo=r.nota_titulo or f"Nota {r.nota_id[:8]}",
                    url=f"memoria://{r.nota_caminho}",
                    tipo="memoria_vetorial",
                    conteudo=r.texto[:2000],
                    relevancia=r.score * 0.9,  # Ligeira penalização
                    metadata={
                        "nota_id": r.nota_id,
                        "origem": "vetorial",
                    }
                )
                sources.append(source)

        # Timeline para contexto temporal (F9)
        if hasattr(self.recall, 'timeline'):
            timeline = self.recall.timeline(
                granularidade="month",
                top_k_topicos=3,
            )
            for bucket in timeline.get("buckets", [])[:2]:
                source = ResearchSource(
                    titulo=f"Timeline: {bucket['periodo']}",
                    url="memoria://timeline",
                    tipo="timeline",
                    conteudo=f"Período: {bucket['periodo']}, Notas: {bucket['total_notas']}, Tópicos: {', '.join([t['termo'] for t in bucket.get('topicos', [])[:5]])}",
                    relevancia=0.5,
                    metadata=bucket,
                )
                sources.append(source)

        return sources

    async def _buscar_web(self, query: str, max_results: int) -> List[ResearchSource]:
        """Busca na web via LLM (simulado - integração real precisaria de API)."""
        sources = []
        
        # Simula busca via LLM com ferramentas
        if not self.cliente_llm:
            return sources

        try:
            # Prompt para o LLM buscar informações
            search_prompt = f"""
            Pesquise sobre: "{query}"
            Retorne até {max_results} fontes relevantes com:
            - Título
            - URL (se conhecida)
            - Resumo do conteúdo relevante
            - Tipo: documentação, artigo, tutorial, especificação, etc.
            Foque em fontes técnicas confiáveis.
            """
            
            # Em produção, usaria ferramentas de busca web
            # Por agora, retorna vazio - integração real precisa de API de busca
            pass
            
        except Exception:
            pass

        return sources

    def _consolidar_fontes(self, sources: List[ResearchSource]) -> List[Dict]:
        """Usa Reflect para consolidar entidades entre fontes."""
        if not self.reflect or not sources:
            return []

        # Prepara mensagens para consolidação
        mensagens = []
        for s in sources[:20]:  # Limita para não estourar tokens
            mensagens.append({
                "role": "user",
                "content": f"Fonte: {s.titulo}\nConteúdo: {s.conteudo[:500]}"
            })

        try:
            propostas = self.reflect.consolidar_entidades(mensagens)
            return [{"entidade": p.entidade, "confianca": p.confianca} for p in propostas]
        except Exception:
            return []

    def _sintetizar_findings(self, query: str, sources: List[ResearchSource]) -> List[ResearchFinding]:
        """Sintetiza achados das fontes."""
        findings = []
        
        if not sources:
            return findings

        # Agrupa por temas usando palavras-chave
        temas = self._extrair_temas(sources)
        
        for tema, tema_sources in temas.items():
            if len(tema_sources) < 2:
                continue
                
            # Extrai claims principais
            claims = self._extrair_claims(tema_sources)
            
            for claim in claims:
                evidence = []
                for s in tema_sources:
                    # Busca trechos relevantes
                    trechos = self._buscar_trechos_relevantes(s.conteudo, claim)
                    evidence.extend(trechos[:3])
                
                # Calcula confiança baseada em concordância entre fontes
                confidence = min(0.9, 0.5 + len(set(s.tipo for s in tema_sources)) * 0.1)
                
                finding = ResearchFinding(
                    claim=claim,
                    evidence=evidence,
                    sources=tema_sources[:5],
                    confidence=confidence,
                )
                findings.append(finding)

        # Fact-check contra memória
        if self.recall:
            for finding in findings:
                finding.contradições = self._fact_check(finding.claim)

        return findings[:10]  # Top 10

    def _extrair_temas(self, sources: List[ResearchSource]) -> Dict[str, List[ResearchSource]]:
        """Extrai temas das fontes (simplificado)."""
        temas = {}
        for s in sources:
            # Extrai palavras-chave do título/conteúdo
            palavras = re.findall(r'\b[a-zA-Z]{4,}\b', s.titulo.lower())
            for p in palavras[:3]:
                if p not in temas:
                    temas[p] = []
                temas[p].append(s)
        return {k: v for k, v in temas.items() if len(v) >= 2}

    def _extrair_claims(self, sources: List[ResearchSource]) -> List[str]:
        """Extrai claims/afirmações das fontes."""
        claims = []
        for s in sources:
            # Frases que parecem afirmações técnicas
            sentences = re.split(r'[.!?]', s.conteudo)
            for sent in sentences:
                sent = sent.strip()
                if len(sent) > 30 and any(kw in sent.lower() for kw in 
                    ['é', 'são', 'permite', 'suporta', 'implementa', 'usa', 'utiliza', 'baseado em']):
                    claims.append(sent)
        return list(set(claims))[:5]

    def _buscar_trechos_relevantes(self, conteudo: str, claim: str) -> List[str]:
        """Busca trechos do conteúdo relevantes ao claim."""
        # Simplificado: retorna frases que compartilham palavras-chave
        claim_words = set(re.findall(r'\b\w{4,}\b', claim.lower()))
        sentences = re.split(r'[.!?]', conteudo)
        relevant = []
        for sent in sentences:
            sent_words = set(re.findall(r'\b\w{4,}\b', sent.lower()))
            if len(claim_words & sent_words) >= 2:
                relevant.append(sent.strip())
        return relevant[:3]

    def _fact_check(self, claim: str) -> List[str]:
        """Verifica claim contra memória existente."""
        contradicoes = []
        if not self.recall:
            return contradicoes

        # Busca por negação ou contradição
        negacao_query = f"não {claim}" if not claim.startswith("não ") else claim[4:]
        resultados = self.recall.recall(
            consulta=negacao_query,
            k=3,
            budget_tokens=500,
        )
        
        for r in resultados:
            if r.score > 0.7:
                contradicoes.append(f"Possível contradição: {r.texto[:200]}")
        
        return contradicoes

    def _gerar_relatorio(
        self, 
        query: str, 
        findings: List[ResearchFinding], 
        sources: List[ResearchSource],
        format_output: str
    ) -> str:
        """Gera relatório de pesquisa."""
        if format_output == "json":
            return json.dumps({
                "query": query,
                "findings": [f.__dict__ for f in findings],
                "sources_count": len(sources),
                "timestamp": datetime.now().isoformat(),
            }, indent=2, ensure_ascii=False)

        # Markdown
        lines = [
            f"# Relatório de Pesquisa: {query}",
            f"**Agente:** {self.agent_id}",
            f"**Data:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            f"**Fontes analisadas:** {len(sources)}",
            f"**Findings gerados:** {len(findings)}",
            "",
            "## Fontes",
        ]
        
        for i, s in enumerate(sources[:15], 1):
            lines.append(f"{i}. **{s.titulo}** ({s.tipo}) - Relevância: {s.relevancia:.2f}")
            lines.append(f"   {s.url}")
            lines.append("")

        if findings:
            lines.append("## Findings Principais")
            for i, f in enumerate(findings, 1):
                lines.append(f"\n### {i}. {f.claim}")
                lines.append(f"**Confiança:** {f.confidence:.0%}")
                if f.evidence:
                    lines.append("**Evidências:**")
                    for ev in f.evidence[:3]:
                        lines.append(f"- {ev[:200]}")
                if f.contradições:
                    lines.append("**⚠ Contradições encontradas:**")
                    for c in f.contradições:
                        lines.append(f"- {c}")
                lines.append(f"**Fontes:** {len(f.sources)}")

        return "\n".join(lines)