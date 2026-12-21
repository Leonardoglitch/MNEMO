"""Agente de Sumarização - Gera sumários, key points, TL;DR para notas longas."""

from __future__ import annotations

from typing import List, Dict, Any, Optional, Tuple
import json

from mnemo.agentes.base import BaseAgent, AgentConfig, AgentResult


class SummarizerAgent(BaseAgent):
    """Agente de Sumarização: Gera sumários, key points, TL;DR para notas longas."""

    @property
    def nome(self) -> str:
        return "summarizer"

    def __init__(
        self,
        memoria: Any,
        config: Optional[AgentConfig] = None,
        min_tokens_para_sumario: int = 500,
        max_tokens_sumario: int = 200,
    ):
        config = config or AgentConfig(
            nome="summarizer",
            intervalo_horas=168,  # Semanal
            parametros={
                "min_tokens_para_sumario": min_tokens_para_sumario,
                "max_tokens_sumario": max_tokens_sumario,
            },
        )
        super().__init__(None, config)
        self.min_tokens_para_sumario = min_tokens_para_sumario
        self.max_tokens_sumario = max_tokens_sumario
        self._cliente_llm = None

    @property
    def cliente_llm(self):
        """Lazy loading do cliente LLM."""
        if self._cliente_llm is None and self.memoria:
            self._cliente_llm = self.memoria.cliente_llm
        return self._cliente_llm

    async def executar(self) -> AgentResult:
        """Executa sumarização de notas longas sem sumário."""
        if not self.cliente_llm:
            return AgentResult(sucesso=False, erro="LLM não configurado")

        acoes = 0
        erros = 0
        sumarios_gerados = 0
        key_points_extraidos = 0

        try:
            # 1. Encontra notas longas sem sumário
            notas_longas = await self._encontrar_notas_sem_sumario()
            
            for nota_info in notas_longas:
                try:
                    # Gera sumário
                    resumo = await self._gerar_sumario(nota_info["texto"])
                    if resumo:
                        # Salva sumário na nota
                        await self._salvar_sumario(nota_info["caminho"], resumo)
                        sumarios_gerados += 1
                    
                    # Extrai key points
                    key_points = await self._extrair_key_points(nota_info["texto"])
                    if key_points:
                        await self._salvar_key_points(nota_info["caminho"], key_points)
                        key_points_extraidos += len(key_points)
                    
                    acoes += 1
                except Exception as e:
                    self.logger.error(f"Erro ao sumarizar {nota_info.get('caminho', '?')}: {e}")
                    erros += 1

            # Gera digest semanal
            await self._gerar_digest_semanal()

        except Exception as e:
            return AgentResult(sucesso=False, erro=str(e))

        return AgentResult(
            sucesso=True,
            acoes=sumarios_gerados + key_points_extraidos,
            erros=erros,
            detalhes={
                "sumarios_gerados": sumarios_gerados,
                "key_points_extraidos": key_points_extraidos,
            },
        )

    async def _encontrar_notas_sem_sumario(self) -> List[Dict[str, Any]]:
        """Encontra notas longas que não têm sumário no frontmatter."""
        # Usa recall para buscar todas as notas
        if not self.memoria or not self.memoria.recall:
            return []
        
        resultados = self.memoria.recall.recall("", k=500)
        
        candidatos = []
        for r in resultados:
            # Verifica se já tem sumário no frontmatter
            conteudo = self.memoria.armazenamento.ler(r.nota_caminho)
            frontmatter, corpo = self._separar_frontmatter(conteudo)
            
            tem_sumario = any(linha.lower().startswith("summary:") or 
                             linha.lower().startswith("resumo:") 
                             for linha in frontmatter)
            
            # Estima tokens (aprox 4 chars = 1 token)
            tokens_estimados = len(corpo) // 4
            
            if not tem_sumario and tokens_estimados >= self.config.parametros.get("min_tokens_para_sumario", 500):
                candidatos.append({
                    "caminho": r.nota_caminho,
                    "titulo": r.nota_titulo,
                    "texto": corpo[:10000],  # Limita para LLM
                    "tokens_estimados": tokens_estimados,
                })
        
        return candidatos

    async def _gerar_sumario(self, texto: str) -> Optional[str]:
        """Gera sumário via LLM."""
        if not self.cliente_llm:
            return None
        
        prompt = f"""Resuma o texto abaixo em no máximo {self.config.parametros.get('max_tokens_sumario', 200)} tokens.
Seja conciso, capture os pontos principais e conclusões.

TEXTO:
{texto[:8000]}

RESUMO:"""

        try:
            resposta = self.cliente_llm.conversar(
                [{"role": "user", "content": prompt}],
                ferramentas=None,
                stream=False,
            )
            conteudo = resposta[0].get("content", "") if isinstance(resposta, tuple) else resposta.get("content", "")
            return conteudo.strip() if conteudo else None
        except Exception as e:
            self.logger.error(f"Erro ao gerar sumário: {e}")
            return None

    async def _extrair_key_points(self, texto: str) -> List[str]:
        """Extrai key points do texto."""
        if not self.cliente_llm:
            return []
        
        prompt = f"""Extraia os 5-7 pontos principais (key points) do texto abaixo.
Formato: lista com bullet points, uma frase cada.

TEXTO:
{texto[:6000]}

KEY POINTS:"""

        try:
            resposta = self.cliente_llm.conversar(
                [{"role": "user", "content": prompt}],
                ferramentas=None,
                stream=False,
            )
            conteudo = resposta[0].get("content", "") if isinstance(resposta, tuple) else resposta.get("content", "")
            
            # Parse bullet points
            pontos = []
            for linha in conteudo.strip().split("\n"):
                linha = linha.strip()
                if linha.startswith(("- ", "* ", "• ")):
                    pontos.append(linha[2:].strip())
                elif linha and linha[0].isdigit() and "." in linha[:3]:
                    pontos.append(linha.split(".", 1)[1].strip())
            
            return pontos[:7]
        except Exception as e:
            self.logger.error(f"Erro ao extrair key points: {e}")
            return []

    async def _salvar_sumario(self, caminho: str, sumario: str) -> None:
        """Salva sumário no frontmatter da nota."""
        conteudo = self.memoria.armazenamento.ler(caminho)
        frontmatter, corpo = self._separar_frontmatter(conteudo)
        
        # Atualiza ou adiciona sumario
        novas_linhas = []
        tem_sumario = False
        for linha in frontmatter:
            if linha.lower().startswith("summary:") or linha.lower().startswith("resumo:"):
                novas_linhas.append(f"resumo: {sumario}")
                tem_sumario = True
            else:
                novas_linhas.append(linha)
        
        if not tem_sumario:
            novas_linhas.append(f"resumo: {sumario}")
        
        novo_conteudo = "---\n" + "\n".join(novas_linhas) + "\n---\n" + corpo
        self.memoria.armazenamento.editar(caminho, novo_conteudo)
        self.memoria.indexador.atualizar_nota(caminho)

    async def _salvar_key_points(self, caminho: str, key_points: List[str]) -> None:
        """Salva key points no frontmatter."""
        conteudo = self.memoria.armazenamento.ler(caminho)
        frontmatter, corpo = self._separar_frontmatter(conteudo)
        
        # Atualiza ou adiciona key_points
        novas_linhas = []
        tem_kp = False
        for linha in frontmatter:
            if linha.lower().startswith("key_points:") or linha.lower().startswith("pontos_chave:"):
                # Substitui pela nova lista
                kp_str = "[" + ", ".join(f'"{p}"' for p in key_points) + "]"
                novas_linhas.append(f"key_points: {kp_str}")
                tem_kp = True
            else:
                novas_linhas.append(linha)
        
        if not tem_kp:
            kp_str = "[" + ", ".join(f'"{p}"' for p in key_points) + "]"
            novas_linhas.append(f"key_points: {kp_str}")
        
        novo_conteudo = "---\n" + "\n".join(novas_linhas) + "\n---\n" + corpo
        self.memoria.armazenamento.editar(caminho, novo_conteudo)
        self.memoria.indexador.atualizar_nota(caminho)

    async def _gerar_digest_semanal(self) -> None:
        """Gera digest semanal de novas entradas."""
        # Implementação simplificada
        pass

    def _separar_frontmatter(self, conteudo: str) -> Tuple[List[str], str]:
        linhas = conteudo.splitlines()
        if linhas and linhas[0].strip() == "---":
            for i in range(1, len(linhas)):
                if linhas[i].strip() == "---":
                    return linhas[1:i], "\n".join(linhas[i + 1:])
        return [], conteudo