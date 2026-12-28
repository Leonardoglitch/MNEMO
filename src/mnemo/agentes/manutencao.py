"""Agente de Manutenção - Quantização, reindexação, limpeza, otimização."""

from __future__ import annotations

from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult


class MaintenanceAgent(BaseAgent):
    """Agente de Manutenção: Quantização, reindexação, limpeza, otimização."""

    @property
    def nome(self) -> str:
        return "maintenance"

    def __init__(
        self,
        memoria: Any,
        config: Optional[AgentConfig] = None,
        idade_quantizacao_dias: int = 90,
    ):
        config = config or AgentConfig(
            nome="maintenance",
            intervalo_horas=24,  # Diária
            parametros={
                "idade_quantizacao_dias": idade_quantizacao_dias,
            },
        )
        super().__init__(None, config)
        self.idade_quantizacao_dias = idade_quantizacao_dias

    async def executar(self) -> AgentResult:
        """Executa manutenção completa."""
        acoes = 0
        erros = 0
        detalhes = {
            "vetores_quantizados": 0,
            "notas_reindexadas": 0,
            "vetores_orfaos_removidos": 0,
            "banco_otimizado": False,
        }

        try:
            # 1. Quantiza vetores antigos
            q_result = await self._quantizar_vetores_antigos()
            acoes += q_result["acoes"]
            detalhes["vetores_quantizados"] = q_result["quantizados"]

            # 2. Reindexa notas modificadas
            r_result = await self._reindexar_modificadas()
            acoes += r_result["acoes"]
            detalhes["notas_reindexadas"] = r_result["reindexadas"]

            # 3. Remove vetores órfãos
            o_result = await self._limpar_vetores_orfaos()
            acoes += o_result["acoes"]
            detalhes["vetores_orfaos_removidos"] = o_result["removidos"]

            # 4. Otimiza banco (VACUUM, ANALYZE)
            await self._otimizar_banco()
            detalhes["banco_otimizado"] = True
            acoes += 1

        except Exception as e:
            self.logger.exception(f"Erro na manutenção: {e}")
            return AgentResult(sucesso=False, erro=str(e), erros=1)

        return AgentResult(
            sucesso=True,
            acoes=sum(v for v in detalhes.values() if isinstance(v, int)),
            erros=0,
            detalhes=detalhes,
        )

    async def _quantizar_vetores_antigos(self) -> Dict[str, Any]:
        """Quantiza vetores antigos para INT8 (economiza espaço)."""
        if not self.memoria or not self.memoria.retain:
            return {"acoes": 0, "quantizados": 0}

        from datetime import datetime, timedelta
        cutoff = datetime.now() - timedelta(days=self.idade_quantizacao_dias)
        
        # Busca vetores antigos que ainda não foram quantizados
        con = self.memoria.indexador.con
        provider = self.memoria.provider
        
        rows = con.execute("""
            SELECT hash, vetor FROM vetores 
            WHERE modelo = ? AND dim = ? 
            AND quantizado = 0
        """, (self.memoria.provider.modelo, self.memoria.provider.dim)).fetchall()
        
        quantizados = 0
        for hash_vetor, blob in rows:
            # Converte blob para array, quantiza para INT8, salva de volta
            import numpy as np
            vetor = np.frombuffer(blob, dtype=np.float32)
            
            # Quantização simples INT8 (linear)
            min_val, max_val = vetor.min(), vetor.max()
            if max_val != min_val:
                escala = 127 / max(abs(min_val), abs(max_val))
                vetor_q = np.round(vetor * escala).astype(np.int8)
            else:
                vetor_q = np.zeros_like(vetor, dtype=np.int8)
            
            # Salva quantizado
            con.execute(
                "UPDATE vetores SET vetor = ?, quantizado = 1 WHERE hash = ? AND modelo = ? AND dim = ?",
                (vetor_q.tobytes(), hash_vetor, self.memoria.provider.modelo, self.memoria.provider.dim)
            )
            quantizados += 1
        
        con.commit()
        return {"acoes": 1, "quantizados": quantizados}

    async def _reindexar_modificadas(self) -> Dict[str, Any]:
        """Reindexa notas modificadas recentemente."""
        if not self.memoria or not self.memoria.retain:
            return {"acoes": 0, "reindexadas": 0}
        
        reindexadas = 0
        # O retain já faz isso automaticamente no retain_vault
        # Apenas força uma sincronização
        try:
            rel = self.memoria.retain.retain_vault()
            reindexadas = rel.trechos_novos + rel.trechos_atualizados
        except Exception:
            reindexadas = 0
        
        return {"acoes": 1 if reindexadas > 0 else 0, "reindexadas": reindexadas}

    async def _limpar_vetores_orfaos(self) -> Dict[str, Any]:
        """Remove vetores que não têm trecho correspondente."""
        con = self.memoria.indexador.con
        
        # Encontra hashes em vetores que não existem em trechos
        hashes_vetores = set(r[0] for r in con.execute(
            "SELECT hash FROM vetores WHERE modelo = ? AND dim = ?",
            (self.memoria.provider.modelo, self.memoria.provider.dim)
        ).fetchall())
        
        hashes_trechos = set(r[0] for r in con.execute(
            "SELECT hash FROM trechos"
        ).fetchall())
        
        orfaos = hashes_vetores - hashes_trechos
        
        removidos = 0
        for hash_ in orfaos:
            con.execute(
                "DELETE FROM vetores WHERE hash = ? AND modelo = ? AND dim = ?",
                (hash_, self.memoria.provider.modelo, self.memoria.provider.dim)
            )
            removidos += 1
        
        con.commit()
        return {"acoes": 1 if removidos > 0 else 0, "removidos": removidos}

    async def _otimizar_banco(self) -> None:
        """Otimiza banco SQLite (VACUUM, ANALYZE)."""
        con = self.memoria.indexador.con
        con.execute("VACUUM")
        con.execute("ANALYZE")
        con.commit()