"""Busca Híbrida Adaptativa - pesos RRF que se ajustam baseado em feedback.

Componentes:
- QueryClassifier: Classifica tipo de consulta (factual, conceitual, navegação, comparação)
- AdaptiveWeights: Gerencia pesos RRF por contexto com aprendizado
- FeedbackCollector: Coleta feedback implícito/explícito do usuário
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any
from collections import defaultdict
import re
import time
import random
import math


class QueryType(Enum):
    """Tipos de consulta detectados."""
    FACTUAL = "factual"          # "qual a capital do Brasil?"
    CONCEITUAL = "conceitual"    # "o que é machine learning?"
    NAVEGACAO = "navegacao"      # "notas sobre projeto alpha"
    COMPARACAO = "comparacao"    # "python vs rust"
    DESCONHECIDO = "desconhecido"


@dataclass
class WeightRecord:
    """Registro histórico de pesos usados e resultado."""
    query: str
    query_type: QueryType
    peso_lex: float
    peso_sem: float
    timestamp: float
    feedback_score: Optional[float] = None  # 1-5 ou None
    clicks: int = 0
    tempo_leitura: float = 0.0  # segundos


@dataclass
class FeedbackRequest:
    """Feedback do usuário sobre resultados."""
    query: str
    resultado_idx: int  # índice do resultado clicado/visualizado
    acao: str  # "click", "read", "cite", "skip"
    util: Optional[int] = None  # 1-5
    tempo_leitura: float = 0.0


class QueryClassifier:
    """Classifica tipo de consulta baseado em heurísticas leves."""
    
    # Palavras-chave por tipo
    PALAVRAS_FACTUAL = {
        'qual', 'quais', 'quem', 'onde', 'quando', 'quanto', 'quantos',
        'capital', 'populacao', 'area', 'definicao', 'significado',
        'data', 'ano', 'numero', 'valor', 'preco'
    }
    
    PALAVRAS_CONCEITUAL = {
        'o que', 'o que e', 'o que eh', 'como funciona', 'por que',
        'explicar', 'entender', 'conceito', 'definicao', 'significa',
        'diferenca', 'comparar', 'vantagens', 'desvantagens'
    }
    
    PALAVRAS_NAVEGACAO = {
        'notas', 'sobre', 'projeto', 'reuniao', 'conversa', 'memoria',
        'lembrar', 'encontrar', 'buscar', 'procurar', 'arquivo'
    }
    
    PALAVRAS_COMPARACAO = {
        'vs', 'versus', 'diferenca', 'melhor', 'pior', 'vantagem',
        'desvantagem', 'pros', 'contras', 'x', 'ou', 'alternativa'
    }
    
    @classmethod
    def classify(cls, query: str) -> QueryType:
        """Classifica consulta em tipo."""
        query_lower = query.lower()
        palavras = set(re.findall(r'\b\w+\b', query_lower))
        
        # Conta matches por tipo
        scores = {
            QueryType.FACTUAL: len(palavras & cls.PALAVRAS_FACTUAL),
            QueryType.CONCEITUAL: len(palavras & cls.PALAVRAS_CONCEITUAL),
            QueryType.NAVEGACAO: len(palavras & cls.PALAVRAS_NAVEGACAO),
            QueryType.COMPARACAO: len(palavras & cls.PALAVRAS_COMPARACAO),
        }
        
        # Heurísticas adicionais
        if any(p in query_lower for p in ['?', 'qual', 'quem', 'onde', 'quando']):
            scores[QueryType.FACTUAL] += 2
        if ' vs ' in query_lower or ' versus ' in query_lower:
            scores[QueryType.COMPARACAO] += 3
        if any(p in query_lower for p in ['notas', 'memoria', 'projeto', 'reuniao']):
            scores[QueryType.NAVEGACAO] += 2
        
        # Retorna tipo com maior score
        max_type = max(scores.keys(), key=lambda k: scores[k])
        if scores[max_type] == 0:
            return QueryType.DESCONHECIDO
        return max_type


class AdaptiveWeights:
    """Gerencia pesos RRF adaptativos com aprendizado por feedback."""
    
    # Pesos base por tipo de consulta
    BASE_WEIGHTS = {
        QueryType.FACTUAL: (1.2, 0.8),      # BM25 mais importante para fatos
        QueryType.CONCEITUAL: (0.8, 1.2),   # Embeddings mais importante para conceitos
        QueryType.NAVEGACAO: (1.0, 1.0),    # Balanceado para busca navegação
        QueryType.COMPARACAO: (0.9, 1.1),   # Ligeiramente semântico
        QueryType.DESCONHECIDO: (1.0, 1.0), # Padrão balanceado
    }
    
    def __init__(
        self,
        learning_rate: float = 0.1,
        exploration_epsilon: float = 0.1,
        history_window: int = 100,
        min_weight: float = 0.1,
        max_weight: float = 2.0,
    ):
        self.learning_rate = learning_rate
        self.exploration_epsilon = exploration_epsilon
        self.history_window = history_window
        self.min_weight = min_weight
        self.max_weight = max_weight
        
        self.history: List[WeightRecord] = []
        self.type_performance: Dict[QueryType, List[float]] = defaultdict(list)
        
    def get_weights(
        self, 
        query: str, 
        context: Optional[Dict[str, Any]] = None
    ) -> Tuple[float, float]:
        """Obtém pesos adaptativos para uma consulta."""
        query_type = QueryClassifier.classify(query)
        base_lex, base_sem = self.BASE_WEIGHTS[query_type]
        
        # Aplica ajuste baseado no histórico desse tipo
        adj_lex, adj_sem = self._get_type_adjustment(query_type)
        
        # Exploração (epsilon-greedy)
        if random.random() < self.exploration_epsilon:
            # Pequena perturbação aleatória
            adj_lex += random.uniform(-0.1, 0.1)
            adj_sem += random.uniform(-0.1, 0.1)
        
        # Aplica limites
        peso_lex = max(0.1, min(2.0, base_lex + adj_lex))
        peso_sem = max(0.1, min(2.0, base_sem + adj_sem))
        
        return peso_lex, peso_sem
    
    def _get_type_adjustment(self, query_type: QueryType) -> Tuple[float, float]:
        """Calcula ajuste baseado no histórico de performance do tipo."""
        performances = self.type_performance.get(query_type, [])
        if len(performances) < 3:
            return 0.0, 0.0  # Poucos dados, sem ajuste
        
        # Média dos scores recentes
        recent = performances[-10:]  # últimos 10
        avg_score = sum(recent) / len(recent)
        
        # Se performance > 0.7, mantém pesos; se < 0.5, ajusta
        if avg_score > 0.7:
            return 0.0, 0.0
        elif avg_score < 0.5:
            # Tenta inverter levemente os pesos
            return 0.1, -0.1
        return 0.0, 0.0
    
    def record_result(
        self,
        query: str,
        peso_lex: float,
        peso_sem: float,
        results_count: int,
    ) -> WeightRecord:
        """Registra uma busca realizada (sem feedback ainda)."""
        query_type = QueryClassifier.classify(query)
        record = WeightRecord(
            query=query,
            query_type=query_type,
            peso_lex=peso_lex,
            peso_sem=peso_sem,
            timestamp=time.time(),
        )
        self.history.append(record)
        self._trim_history()
        return record
    
    def record_feedback(self, feedback: FeedbackRequest) -> None:
        """Processa feedback do usuário e atualiza pesos."""
        # Encontra o registro mais recente para esta query
        record = None
        for r in reversed(self.history):
            if r.query == feedback.query:
                record = r
                break
        
        if not record:
            return
        
        # Converte feedback em score 0-1
        score = self._feedback_to_score(feedback)
        record.feedback_score = score
        
        if feedback.acao == "click":
            record.clicks += 1
        record.tempo_leitura += feedback.tempo_leitura
        
        # Atualiza performance do tipo
        self.type_performance[record.query_type].append(feedback.util or 3.0)
        self._trim_type_performance(record.query_type)
        
        # Ajusta pesos base se feedback consistentemente bom/ruim
        self._adapt_base_weights(record.query_type)
    
    def _feedback_to_score(self, feedback: FeedbackRequest) -> float:
        """Converte feedback em score 0-1."""
        score = 0.5  # base
        
        if feedback.util is not None:
            score = (feedback.util - 1) / 4.0  # 1-5 -> 0-1
        
        if feedback.acao == "click":
            score += 0.1
        if feedback.acao == "cite":
            score += 0.2
        if feedback.acao == "read":
            score += 0.15
        if feedback.acao == "skip":
            score -= 0.1
        
        # Bônus por tempo de leitura (normalizado)
        if feedback.tempo_leitura > 5:
            score += min(0.1, feedback.tempo_leitura / 100.0)
        
        return max(0.0, min(1.0, score))
    
    def _adapt_base_weights(self, query_type: QueryType) -> None:
        """Ajusta pesos base do tipo baseado na performance histórica."""
        performances = self.type_performance.get(query_type, [])
        if len(performances) < 5:
            return
        
        recent = performances[-20:]
        avg = sum(recent) / len(recent)
        
        if avg < 2.5:  # Performance ruim consistentemente
            # Tenta ajustar pesos base
            lex, sem = self.BASE_WEIGHTS[query_type]
            if lex > sem:
                self.BASE_WEIGHTS[query_type] = (lex - 0.05, sem + 0.05)
            else:
                self.BASE_WEIGHTS[query_type] = (lex + 0.05, sem - 0.05)
            
            # Clamp
            lex, sem = self.BASE_WEIGHTS[query_type]
            self.BASE_WEIGHTS[query_type] = (
                max(0.5, min(1.5, lex)),
                max(0.5, min(1.5, sem))
            )
    
    def _trim_history(self) -> None:
        if len(self.history) > self.history_window:
            self.history = self.history[-self.history_window:]
    
    def _trim_type_performance(self, query_type: QueryType) -> None:
        if len(self.type_performance[query_type]) > 50:
            self.type_performance[query_type] = self.type_performance[query_type][-50:]
    
    def get_stats(self) -> Dict[str, Any]:
        """Retorna estatísticas para debug/monitoring."""
        stats = {}
        for qtype, perfs in self.type_performance.items():
            if perfs:
                stats[qtype.value] = {
                    "count": len(perfs),
                    "avg_score": sum(perfs) / len(perfs),
                    "recent_avg": sum(perfs[-10:]) / min(10, len(perfs)) if perfs else 0,
                }
        return {
            "total_queries": len(self.history),
            "with_feedback": sum(1 for r in self.history if r.feedback_score is not None),
            "type_stats": stats,
            "base_weights": {k.value: v for k, v in self.BASE_WEIGHTS.items()},
        }


# Instância global (singleton para simplicidade)
_adaptive_instance: Optional[AdaptiveWeights] = None

def get_adaptive_weights() -> AdaptiveWeights:
    """Retorna instância singleton de AdaptiveWeights."""
    global _adaptive_instance
    if _adaptive_instance is None:
        _adaptive_instance = AdaptiveWeights()
    return _adaptive_instance

def reset_adaptive_weights() -> None:
    """Reseta instância global (útil para testes)."""
    global _adaptive_instance
    _adaptive_instance = AdaptiveWeights()