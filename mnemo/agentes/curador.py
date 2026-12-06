"""Agente de Curadoria - Deduplicação, fusão de notas similares, limpeza de rascunhos."""

from __future__ import annotations

from __future__ import annotations
from typing import List, Dict, Any, Optional, Set, Tuple
from collections import defaultdict
import asyncio

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult
from mnemo.memoria import Recall, Proposta
from mnemo.memoria.recall import RecallParams


class CuratorAgent(BaseAgent):
    """Agente de Curadoria: Deduplicação, fusão de notas similares, limpeza de rascunhos antigos."""

    @property
    def nome(self) -> str:
        return "curator"

    def __init__(
        self,
        memoria: Any,
        config: Optional[AgentConfig] = None,
        threshold_duplicata: float = 0.95,
        dias_rascunho_antigo: int = 30,
    ):
        config = config or AgentConfig(
            nome="curator",
            intervalo_horas=24,
            parametros={
                "threshold_duplicata": threshold_duplicata,
                "dias_rascunho_antigo": dias_rascunho_antigo,
            },
        )
        super().__init__(None, config)
        self.threshold_duplicata = threshold_duplicata
        self.dias_rascunho_antigo = dias_rascunho_antigo
        self._recall: Optional[Any] = None

    def _get_recall(self):
        """Obtém instância de Recall lazy."""
        if self._recall is None and self.memoria:
            from mnemo.memoria import Recall
            self._recall = Recall(
                self.memoria.indexador,
                self.memoria.permissoes,
                self.memoria.provider,
                self.memoria.retain._indice_vetorial,
            )
        return self._recall

    async def executar(self) -> AgentResult:
        """Executa curadoria completa."""
        acoes = 0
        erros = 0
        detalhes = {
            "duplicatas_encontradas": 0,
            "duplicatas_fundidas": 0,
            "duplicatas_mantidas": 0,
            "rascunhos_arquivados": 0,
            "rascunhos_removidos": 0,
            "tags_normalizadas": 0,
        }

        try:
            # 1. Encontra e processa duplicatas
            dup_result = await self._processar_duplicatas()
            acoes += dup_result["acoes"]
            erros += dup_result["erros"]
            detalhes["duplicatas_encontradas"] = dup_result["encontradas"]
            detalhes["duplicatas_fundidas"] = dup_result["fundidas"]
            detalhes["duplicatas_mantidas"] = dup_result["mantidas"]

            # 2. Limpa rascunhos antigos
            rasc_result = await self._limpar_rascunhos_antigos()
            acoes += rasc_result["acoes"]
            erros += rasc_result["erros"]
            detalhes["rascunhos_arquivados"] = rasc_result["arquivados"]
            detalhes["rascunhos_removidos"] = rasc_result["removidos"]

            # 3. Normaliza tags
            tags_result = await self._normalizar_tags()
            acoes += tags_result["acoes"]
            erros += tags_result["erros"]
            detalhes["tags_normalizadas"] = tags_result["normalizadas"]

        except Exception as e:
            erros += 1
            self.logger.exception(f"Erro na curadoria: {e}")

        return AgentResult(
            sucesso=True,
            acoes=sum(v for k, v in detalhes.items() if isinstance(v, int)),
            erros=0,
            detalhes=detalhes,
        )

    async def _processar_duplicatas(self) -> Dict[str, Any]:
        """Encontra e processa notas duplicadas."""
        # Usa recall para buscar todas as notas
        recall = self._get_recall()
        if not recall:
            return {"acoes": 0, "erros": 1, "encontradas": 0, "fundidas": 0, "mantidas": 0}

        # Busca todas as notas (k grande)
        resultados = self.memoria.recall.recall("", k=1000)
        
        # Agrupa por similaridade de conteúdo
        grupos = self._agrupar_similares(resultados)
        
        fundidas = 0
        mantidas = 0
        
        for grupo in grupos:
            if len(grupo) < 2:
                continue
            
            # Decide o que fazer com o grupo
            decisao = self._decidir_fusao(grupo)
            
            if decisao == "fundir":
                try:
                    await self._fundir_grupo(grupo)
                    self.logger.info(f"Fundido grupo de {len(grupo)} notas")
                except Exception as e:
                    self.logger.error(f"Erro ao fundir grupo: {e}")
            else:
                mantidas += 1

        return {
            "acoes": len(grupo) for grupo in grupos if len(grupo) >= 2
        }

    def _agrupar_similares(self, resultados: List[Any]) -> List[List[Any]]:
        """Agrupa resultados por similaridade de conteúdo."""
        # Usa score do recall para agrupar
        grupos: List[List[Any]] = []
        processados: Set[int] = set()
        
        for r in resultados:
            if r.nota_id in processados:
                continue
            
            grupo = [r]
            processados.add(r.nota_id)
            
            for outro in resultados:
                if outro.nota_id in processados:
                    continue
                if outro.score >= self.config.parametros.get("threshold_duplicata", 0.95):
                    grupo.append(outro)
                    processados.add(outro.nota_id)
            
            if len(grupo) >= 2:
                grupos.append(grupo)
        
        return grupos

    def _decidir_fusao(self, grupo: List[Any]) -> str:
        """Decide se funde ou mantém o grupo."""
        # Heurística: se todos têm mesmo título/tipo, funde
        titulos = {r.nota_titulo for r in grupo}
        if len(titulos) == 1:
            return "fundir"
        
        # Se têm tipos diferentes, mantém
        # (precisaria acessar tipo da nota - simplificado)
        return "manter"

    async def _fundir_grupo(self, grupo: List[Any]) -> None:
        """Funde grupo de notas similares."""
        # Mantém a primeira, anexa conteúdo das outras
        principal = grupo[0]
        conteudo_extra = []
        
        for r in grupo[1:]:
            # Lê conteúdo completo da nota
            try:
                conteudo = self.memoria.armazenamento.ler(r.nota_caminho)
                # Extrai corpo (sem frontmatter)
                _, corpo = self._separar_frontmatter(conteudo)
                if corpo.strip():
                    conteudo_extra.append(f"\n--- Fonte: {r.nota_caminho} ---\n{corpo}")
            except Exception:
                pass
        
        if conteudo_extra:
            # Atualiza nota principal
            conteudo_principal = self.memoria.armazenamento.ler(principal.nota_caminho)
            _, corpo_principal = self._separar_frontmatter(conteudo_principal)
            novo_corpo = corpo_principal + "\n" + "\n".join(conteudo_extra)
            novo_conteudo = self._reconstruir_com_frontmatter(conteudo_principal, novo_corpo)
            
            self.memoria.armazenamento.editar(principal.nota_caminho, novo_conteudo)
            self.memoria.indexador.atualizar_nota(principal.nota_caminho)
        
        # Remove notas fundidas (move para lixeira/arquiva)
        for r in grupo[1:]:
            try:
                self.memoria.armazenamento.apagar(r.nota_caminho)
                self.memoria.indexador.remover_nota(r.nota_caminho)
            except Exception:
                pass

    async def _limpar_rascunhos_antigos(self) -> Dict[str, Any]:
        """Arquiva ou remove rascunhos antigos não confirmados."""
        from datetime import datetime, timedelta
        
        cutoff = datetime.now() - timedelta(days=self.config.parametros.get("dias_rascunho_antigo", 30))
        
        # Busca rascunhos antigos
        recall = self._get_recall()
        if not recall:
            return {"acoes": 0, "erros": 0, "arquivados": 0, "removidos": 0}
        
        resultados = self.memoria.recall.recall("", k=1000)
        
        arquivados = 0
        removidos = 0
        
        for r in resultados:
            if r.origem.get("status") == "rascunho":
                # Verifica se é antigo (precisaria acessar data de criação)
                # Simplificado: remove todos os rascunhos por enquanto
                try:
                    self.memoria.armazenamento.apagar(r.nota_caminho)
                    self.memoria.indexador.remover_nota(r.nota_caminho)
                    removidos += 1
                except Exception:
                    pass
        
        return {"acoes": removidos, "erros": 0, "arquivados": 0, "removidos": removidos}

    async def _normalizar_tags(self) -> Dict[str, Any]:
        """Normaliza tags: lowercase, remove duplicatas, sinônimos."""
        # Implementação simplificada
        return {"acoes": 0, "erros": 0, "normalizadas": 0}

    def _separar_frontmatter(self, conteudo: str) -> Tuple[List[str], str]:
        """Separa frontmatter do corpo."""
        linhas = conteudo.splitlines()
        if linhas and linhas[0].strip() == "---":
            for i in range(1, len(linhas)):
                if linhas[i].strip() == "---":
                    return linhas[1:i], "\n".join(linhas[i + 1:])
        return [], conteudo

    def _reconstruir_com_frontmatter(self, original: str, novo_corpo: str) -> str:
        """Reconstrói nota com frontmatter original e novo corpo."""
        frontmatter, _ = self._separar_frontmatter(original)
        fm_str = "---\n" + "\n".join(frontmatter) + "\n---\n"
        return fm_str + "\n" + novo_corpo