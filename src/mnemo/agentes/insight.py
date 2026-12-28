"""Agente de Insights - Tendências, correlações, anomalias, padrões."""

from __future__ import annotations

from typing import List, Dict, Any, Optional, Tuple
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import re

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult


class InsightAgent(BaseAgent):
    """Agente de Insights: Tendências, correlações, anomalias, padrões."""

    @property
    def nome(self) -> str:
        return "insight"

    def __init__(
        self,
        memoria: Any,
        config: Optional[AgentConfig] = None,
        janela_dias: int = 30,
        min_coocorrencia: int = 3,
    ):
        config = config or AgentConfig(
            nome="insight",
            intervalo_horas=720,  # Mensal
            parametros={
                "janela_dias": janela_dias,
                "min_coocorrencia": min_coocorrencia,
                "top_k_tendencias": 10,
                "top_k_correlacoes": 10,
            },
        )
        super().__init__(None, config)
        self.janela_dias = janela_dias
        self.min_coocorrencia = min_coocorrencia

    async def executar(self) -> AgentResult:
        """Executa análise de insights."""
        acoes = 0
        erros = 0
        detalhes = {
            "tendencias_detectadas": 0,
            "correlacoes_encontradas": 0,
            "anomalias_detectadas": 0,
            "relatorio_gerado": False,
        }

        try:
            # 1. Análise temporal: tópicos em alta/queda
            tendencias = await self._analisar_tendencias_temporais()
            detalhes["tendencias_detectadas"] = len(tendencias)

            # 2. Correlações entre entidades/tópicos
            correlacoes = await self._encontrar_correlacoes()
            detalhes["correlacoes_encontradas"] = len(correlacoes)

            # 3. Detecção de anomalias
            anomalias = await self._detectar_anomalias()
            detalhes["anomalias_detectadas"] = len(anomalias)

            # 4. Gera relatório de insights
            if tendencias or correlacoes or anomalias:
                relatorio = await self._gerar_relatorio_insights()
                detalhes["relatorio_gerado"] = True

            acoes = len(tendencias) + len(correlacoes) + len(anomalias)

        except Exception as e:
            self.logger.exception(f"Erro na geração de insights: {e}")
            return AgentResult(sucesso=False, erro=str(e), erros=1)

        return AgentResult(
            sucesso=True,
            acoes=sum(v for k, v in {
                "tendencias_detectadas": detalhes["tendencias_detectadas"],
                "correlacoes_encontradas": detalhes["correlacoes_encontradas"],
                "anomalias_detectadas": detalhes["anomalias_detectadas"],
            }.items()),
            erros=0,
            detalhes=detalhes,
        )

    async def _analisar_tendencias_temporais(self) -> List[Dict[str, Any]]:
        """Analisa tendências temporais de tópicos/entidades."""
        if not self.memoria or not self.memoria.recall:
            return []

        from datetime import datetime, timedelta
        cutoff = datetime.now() - timedelta(days=self.janela_dias)
        
        # Busca notas recentes
        resultados = self.memoria.recall.recall("", k=1000)
        
        # Agrupa menções por entidade/tópico por período (semana)
        mencoes_por_periodo: Dict[str, Counter] = defaultdict(Counter)
        
        for r in resultados:
            # Extrai entidades do texto
            entidades = self._extrair_entidades(r.texto)
            # Usa data da nota (precisaria acessar modificado_ns)
            periodo = self._periodo_da_nota(r)  # "2026-W01", "2026-01", etc.
            
            for entidade in entidades:
                mencoes_por_periodo[periodo][entidade] += 1
        
        # Calcula tendências (crescimento/queda entre períodos)
        periodos_ordenados = sorted(mencoes_por_periodo.keys())
        tendencias = []
        
        if len(periodos_ordenados) >= 2:
            periodo_atual = periodos_ordenados[-1]
            periodo_anterior = periodos_ordenados[-2]
            
            atuais = mencoes_por_periodo[periodo_atual]
            anteriores = mencoes_por_periodo.get(periodo_anterior, Counter())
            
            for entidade, count_atual in atuais.most_common(self.config.parametros.get("top_k_tendencias", 10)):
                count_anterior = anteriores.get(entidade, 0)
                if count_anterior > 0:
                    crescimento = (count_atual - count_anterior) / count_anterior
                else:
                    crescimento = 1.0 if count_atual > 0 else 0
                
                if abs(crescimento) > 0.5:  # Mudança significativa (>50%)
                    tendencias.append({
                        "entidade": entidade,
                        "periodo": periodo_atual,
                        "mencoes_atual": count_atual,
                        "mencoes_anterior": count_anterior,
                        "crescimento": round(crescimento, 2),
                        "tipo": "crescimento" if crescimento > 0 else "queda",
                    })
        
        return sorted(tendencias, key=lambda x: abs(x["crescimento"]), reverse=True)

    async def _encontrar_correlacoes(self) -> List[Dict[str, Any]]:
        """Encontra correlações entre entidades/tópicos."""
        if not self.memoria or not self.memoria.recall:
            return []
        
        resultados = self.memoria.recall.recall("", k=1000)
        
        # Co-ocorrência de entidades nas mesmas notas
        coocorrencias: Dict[Tuple[str, str], int] = defaultdict(int)
        entidades_por_nota: Dict[int, List[str]] = {}
        
        for r in resultados:
            entidades = self._extrair_entidades(r.texto)
            if len(entidades) >= 2:
                entidades_por_nota[r.nota_id] = entidades
                for i, e1 in enumerate(entidades):
                    for e2 in entidades[i+1:]:
                        par = tuple(sorted([e1, e2]))
                        coocorrencias[par] += 1
        
        # Filtra por co-ocorrência mínima
        correlacoes = []
        for (e1, e2), count in coocorrencias.items():
            if count >= self.min_coocorrencia:
                correlacoes.append({
                    "entidade1": e1,
                    "entidade2": e2,
                    "coocorrencias": count,
                    "forca": count / max(1, len([n for n in range(len(resultados)) if e1 in self._extrair_entidades(resultados[n].texto) or e2 in self._extrair_entidades(resultados[n].texto)])),
                })
        
        correlacoes.sort(key=lambda x: x["coocorrencias"], reverse=True)
        return correlacoes[:self.config.parametros.get("top_k_correlacoes", 10)]

    async def _detectar_anomalias(self) -> List[Dict[str, Any]]:
        """Detecta anomalias: picos súbitos, silêncios, outliers."""
        anomalias = []
        
        # 1. Picos súbitos de atividade
        picos = await self._detectar_picos_atividade()
        anomalias.extend(picos)
        
        # 2. Silêncios incomuns (entidades que pararam de ser mencionadas)
        silencios = await self._detectar_silencios()
        anomalias.extend(silencios)
        
        # 3. Outliers estatísticos
        outliers = await self._detectar_outliers_estatisticos()
        anomalias.extend(outliers)
        
        return anomalias

    async def _detectar_picos_atividade(self) -> List[Dict[str, Any]]:
        """Detecta picos súbitos de menções."""
        # Simplificado
        return []

    async def _detectar_silencios(self) -> List[Dict[str, Any]]:
        """Detecta entidades que pararam de ser mencionadas."""
        return []

    async def _detectar_outliers_estatisticos(self) -> List[Dict[str, Any]]:
        """Detecta outliers estatísticos."""
        return []

    def _extrair_entidades(self, texto: str) -> List[str]:
        """Extrai entidades do texto (heurística)."""
        # Procura por nomes próprios, nomes de projetos, siglas
        padroes = [
            r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b',  # Nomes próprios
            r'\bProjeto\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b',  # Projeto X
            r'\b[A-Z]{2,}\b',  # Siglas
        ]
        
        entidades = []
        for padrao in padroes:
            matches = re.findall(padrao, texto)
            for m in matches:
                m = m.strip()
                if len(m) > 2 and m.lower() not in {'para', 'sobre', 'entre', 'sobre', 'onde', 'quando', 'como', 'porque'}:
                    entidades.append(m)
        
        # Remove duplicatas preservando ordem
        vistas = set()
        unicas = []
        for e in entidades:
            if e not in vistas:
                vistas.add(e)
                unicas.append(e)
        return unicas[:20]  # Limita

    def _periodo_da_nota(self, resultado) -> str:
        """Retorna período da nota (semana/mês)."""
        # Simplificado - usaria modificado_ns da nota
        from datetime import datetime
        return datetime.now().strftime("%G-W%V")  # Semana ISO

    async def _gerar_relatorio_insights(self) -> Dict[str, Any]:
        """Gera relatório consolidado de insights."""
        # Salva como nota especial
        return {"status": "gerado"}