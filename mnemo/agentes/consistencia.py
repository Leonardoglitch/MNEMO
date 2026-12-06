"""Agente de Consistência - Detecção de contradições, fatos desatualizados, links quebrados."""

from __future__ import annotations

from typing import List, Dict, Any, Optional, Tuple
from collections import defaultdict
import re

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult


class ConsistencyAgent(BaseAgent):
    """Agente de Consistência: Detecção de contradições, fatos desatualizados, links quebrados."""

    @property
    def nome(self) -> str:
        return "consistency"

    def __init__(
        self,
        memoria: Any,
        config: Optional[AgentConfig] = None,
        max_idade_fato_dias: int = 365,
        threshold_contradicao: float = 0.8,
    ):
        config = config or AgentConfig(
            nome="consistency",
            intervalo_horas=168,  # Semanal
            parametros={
                "max_idade_fato_dias": max_idade_fato_dias,
                "threshold_contradicao": threshold_contradicao,
            },
        )
        super().__init__(None, config)

    async def executar(self) -> AgentResult:
        """Executa verificação de consistência."""
        acoes = 0
        erros = 0
        detalhes = {
            "contradicoes_detectadas": 0,
            "fatos_desatualizados": 0,
            "links_quebrados": 0,
            "relatorios_gerados": 0,
        }

        try:
            # 1. Detecta contradições factuais
            contradicoes = await self._detectar_contradicoes()
            acoes += len(contradicoes)
            detalhes["contradicoes_detectadas"] = len(contradicoes)
            
            if contradicoes:
                await self._reportar_contradicoes(contradicoes)
                detalhes["relatorios_gerados"] += 1

            # 2. Identifica fatos potencialmente desatualizados
            desatualizados = await self._encontrar_fatos_desatualizados()
            detalhes["fatos_desatualizados"] = len(desatualizados)
            
            if desatualizados:
                await self._reportar_desatualizados(desatualizados)
                detalhes["relatorios_gerados"] += 1

            # 3. Verifica links internos quebrados
            links_quebrados = await self._verificar_links_quebrados()
            detalhes["links_quebrados"] = len(links_quebrados)
            
            if links_quebrados:
                await self._reportar_links_quebrados(links_quebrados)
                detalhes["relatorios_gerados"] += 1

        except Exception as e:
            self.logger.exception(f"Erro na verificação de consistência: {e}")
            return AgentResult(sucesso=False, erro=str(e), erros=1)

        return AgentResult(
            sucesso=True,
            acoes=detalhes["contradicoes_detectadas"] + detalhes["fatos_desatualizados"] + detalhes["links_quebrados"],
            erros=0,
            detalhes=detalhes,
        )

    async def _detectar_contradicoes(self) -> List[Dict[str, Any]]:
        """Detecta contradições factuais entre notas."""
        if not self.memoria or not self.memoria.recall:
            return []

        # Busca todas as notas do tipo 'fato'
        recall = self.memoria.recall
        resultados = self.memoria.recall.recall("", k=1000)
        
        # Filtra apenas fatos
        fatos = [r for r in resultados if self._eh_fato(r)]
        
        contradicoes = []
        
        # Compara pares de fatos sobre a mesma entidade
        entidades_fatos = defaultdict(list)
        for r in self._fatos:
            entidade = self._extrair_entidade_principal(r.texto)
            if entidade:
                self._entidades_fatos[entidade].append(r)
        
        for entidade, fatos_entidade in self._entidades_fatos.items():
            if len(fatos_entidade) < 2:
                continue
            
            # Compara pares de fatos sobre a mesma entidade
            for i, f1 in enumerate(fatos_entidade):
                for f2 in fatos_entidade[i+1:]:
                    if self._sao_contraditorios(f1, f2):
                        contradicoes.append({
                            "entidade": entidade,
                            "fato1": {
                                "caminho": f1.nota_caminho,
                                "titulo": f1.nota_titulo,
                                "texto": f1.texto[:500],
                            },
                            "fato2": {
                                "caminho": f2.nota_caminho,
                                "titulo": f2.nota_titulo,
                                "texto": f2.texto[:500],
                            },
                            "tipo": "contradicao_factual",
                        })
        
        return contradicoes

    def _eh_fato(self, resultado) -> bool:
        """Verifica se resultado é do tipo fato."""
        # Verifica no frontmatter ou no conteúdo
        conteudo = self.memoria.armazenamento.ler(resultado.nota_caminho)
        frontmatter, _ = self._separar_frontmatter(conteudo)
        for linha in frontmatter:
            if linha.lower().startswith("tipo:"):
                return "fato" in linha.lower()
        return False

    def _extrair_entidade_principal(self, texto: str) -> Optional[str]:
        """Extrai entidade principal do texto (heurística simples)."""
        # Procura por nomes próprios, nomes de projetos, etc.
        # Simplificado: procura por palavras capitalizadas no início
        padroes = [
            r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+(?:gosta|prefere|odeia|usa|trabalha|é|foi|será)",
            r"(?:Projeto|Project)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
            r"\b([A-Z][a-z]+)\s+(?:disse|falou|comentou|escreveu)",
        ]
        
        for padrao in padroes:
            match = re.search(padrao, texto)
            if match:
                return match.group(1)
        return None

    def _sao_contraditorios(self, r1, r2) -> bool:
        """Verifica se dois fatos são contraditórios (heurística)."""
        t1 = r1.texto.lower()
        t2 = r2.texto.lower()
        
        # Pares de contradição conhecidos
        contradicoes = [
            (["gosta", "ama", "ama"], ["odeia", "detesta", "não gosta"]),
            (["sim", "verdade", "verdadeiro"], ["não", "falso", "mentira"]),
            (["sempre", "todo"], ["nunca", "jamais"]),
            (["bom", "ótimo", "excelente"], ["ruim", "péssimo", "terrível"]),
        ]
        
        for pos, neg in contradicoes:
            tem_pos_1 = any(p in t1 for p in pos)
            tem_neg_1 = any(n in t1 for n in neg)
            tem_pos_2 = any(p in t2 for p in pos)
            tem_neg_2 = any(n in t2 for n in neg)
            
            if (tem_pos_1 and tem_neg_2) or (tem_neg_1 and tem_pos_2):
                return True
        
        return False

    async def _encontrar_fatos_desatualizados(self) -> List[Dict[str, Any]]:
        """Identifica fatos potencialmente desatualizados."""
        from datetime import datetime, timedelta
        
        max_idade = self.config.parametros.get("max_idade_fato_dias", 365)
        cutoff = datetime.now() - timedelta(days=max_idade)
        
        # Busca fatos antigos
        # Simplificado: retorna lista vazia
        return []

    async def _verificar_links_quebrados(self) -> List[Dict[str, Any]]:
        """Verifica links internos quebrados."""
        # Busca referências [[caminho]] em todas as notas
        # Simplificado: retorna lista vazia
        return []

    async def _reportar_contradicoes(self, contradicoes: List[Dict]) -> None:
        """Gera relatório de contradições para revisão humana."""
        # Salva relatório como nota especial
        pass

    async def _reportar_desatualizados(self, desatualizados: List[Dict]) -> None:
        pass

    async def _reportar_links_quebrados(self, links: List[Dict]) -> None:
        pass

    def _separar_frontmatter(self, conteudo: str) -> Tuple[List[str], str]:
        linhas = conteudo.splitlines()
        if linhas and linhas[0].strip() == "---":
            for i in range(1, len(linhas)):
                if linhas[i].strip() == "---":
                    return linhas[1:i], "\n".join(linhas[i + 1:])
        return [], conteudo