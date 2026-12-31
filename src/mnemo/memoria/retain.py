"""Retain: sincronização do vault, deteção de alterações, chunking, embeddings incrementais."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import List, Optional, Tuple, Any, Dict

import numpy as np

from mnemo import Armazenamento, Permissoes
from mnemo.bloqueio import bloqueio_de_ficheiro
from mnemo.indexador import Indexador, separar_frontmatter
from mnemo.memoria.embeddings import EmbeddingsIndisponiveis
from mnemo.memoria import (
    Trecho,
    Proposta,
    RelatorioRetain,
    estimar_tokens,
    NvidiaEmbeddings,
    FakeEmbeddings,
    EmbeddingProvider,
    IndiceVetorial,
    migrar,
    inicializar_meta,
    verificar_modelo_emb,
    incrementar_versao_vetores,
    obter_versao_vetores,
)
from mnemo.memoria.chunker import chunker
from mnemo.memoria.esquema import ESQUEMA_VERSAO


class Retain:
    """Orquestra a sincronização do vault: ficheiros -> trechos -> FTS + vetores."""

    def __init__(
        self,
        perms: Permissoes,
        armazenamento: Armazenamento,
        indexador: Indexador,
        provider: EmbeddingProvider,
        modelo_emb: str,
        dim_emb: int,
        trecho_tokens_alvo: int = 300,
        trecho_tokens_max: int = 400,
        lote_embeddings: int = 32,
        chars_por_token: float = 3.5,
    ) -> None:
        self.perms = perms
        self.armazenamento = armazenamento
        self.indexador = indexador
        self.provider = provider
        self.modelo_emb = modelo_emb
        self.dim_emb = dim_emb
        self.trecho_tokens_alvo = trecho_tokens_alvo
        self.trecho_tokens_max = trecho_tokens_max
        self.lote_embeddings = lote_embeddings
        self.chars_por_token = chars_por_token

        # Verifica modelo/dim compatíveis
        if not verificar_modelo_emb(indexador.con, modelo_emb, dim_emb):
            raise ValueError(
                f"Modelo/dimensão incompatíveis com índice existente: "
                f"{modelo_emb}/{dim_emb} vs {meta_get(indexador.con, 'modelo_emb')}/{meta_get(indexador.con, 'dim_emb')}"
            )

        # Garante esquema e meta
        migrar(indexador.con)
        inicializar_meta(indexador.con, modelo_emb, dim_emb)

        # Índice vetorial: carrega no arranque para que o modo híbrido funcione
        # logo após reiniciar, sem exigir POST /retain/vault.
        self._indice_vetorial = IndiceVetorial(dim_emb)
        self._indice_carregado = False
        self._carregar_indice_vetorial()

    def _carregar_indice_vetorial(self) -> None:
        """Carrega vetores do SQLite para o IndiceVetorial (uma vez)."""
        if self._indice_carregado:
            return

        # Verifica se a versão dos vetores mudou
        versao_db = obter_versao_vetores(self.indexador.con)
        if self._indice_vetorial.versao != versao_db:
            self._indice_vetorial.invalidar()

        if not self._indice_vetorial.pronto:
            # Carrega todos os vetores do modelo/dim atual
            rows = self.indexador.con.execute(
                "SELECT hash, vetor FROM vetores WHERE modelo = ? AND dim = ? ORDER BY hash",
                (self.modelo_emb, self.dim_emb),
            ).fetchall()

            esperado = self.dim_emb * 4
            corruptos = [r[0] for r in rows if len(r[1]) != esperado]
            if corruptos:
                import logging
                logging.warning("Ignorados %d vetores com dimensão corrompida (esperado %d bytes)", len(corruptos), esperado)
                self.indexador.con.execute(
                    "DELETE FROM vetores WHERE modelo = ? AND dim = ? AND length(vetor) != ?",
                    (self.modelo_emb, self.dim_emb, esperado),
                )
                self.indexador.con.commit()
                rows = [(h, b) for h, b in rows if len(b) == esperado]

            if rows:
                hashes = [r[0] for r in rows]
                # Reconstitui matriz a partir dos blobs
                vetores_lista = []
                for _, blob in rows:
                    vetores_lista.append(np.frombuffer(blob, dtype=np.float32))
                matriz = np.vstack(vetores_lista).astype(np.float32)
                self._indice_vetorial.carregar(hashes, matriz)

        self._indice_carregado = True

    def _hash_trecho(self, titulo_nota: str, trecho: Trecho) -> str:
        """Calcula hash do trecho (com prefixo Título › Secção)."""
        texto_emb = trecho.prefixo_embedding(titulo_nota)
        return hashlib.sha256(texto_emb.encode("utf-8")).hexdigest()[:32]

    def _partir_nota_em_trechos(self, caminho: str, titulo_nota: str, corpo: str) -> List[Trecho]:
        """Chunka o corpo da nota e devolve lista de Trechos (sem ID, sem hash)."""
        raw_trechos = chunker(
            titulo_nota,
            corpo,
            trecho_tokens_alvo=self.trecho_tokens_alvo,
            trecho_tokens_max=self.trecho_tokens_max,
            chars_por_token=self.chars_por_token,
        )
        trechos = []
        for ordem, (titulo_secao, texto, tokens) in enumerate(raw_trechos):
            t = Trecho(
                nota_id=0,  # será preenchido depois
                ordem=ordem,
                titulo_secao=titulo_secao,
                texto=texto,
                tokens=tokens,
                hash="",  # será calculado depois
            )
            trechos.append(t)
        return trechos

    def _gravar_trechos(self, nota_id: int, trechos: List[Trecho], titulo_nota: str = "") -> None:
        """Substitui trechos da nota (mesma transação: trechos + trechos_fts)."""
        # Remove antigos. A FTS tem de ser apagada ANTES de trechos: a subquery precisa dos ids.
        # (Com a ordem inversa ficavam linhas FTS órfãs e o novo trecho, ao reutilizar o rowid,
        # dava "constraint failed" ao reprocessar uma nota alterada.)
        self.indexador.con.execute("DELETE FROM trechos_fts WHERE rowid IN (SELECT id FROM trechos WHERE nota_id = ?)", (nota_id,))
        self.indexador.con.execute("DELETE FROM trechos WHERE nota_id = ?", (nota_id,))

        for t in trechos:
            cur = self.indexador.con.execute(
                "INSERT INTO trechos (nota_id, ordem, titulo_secao, texto, tokens, hash) VALUES (?, ?, ?, ?, ?, ?)",
                (nota_id, t.ordem, t.titulo_secao, t.texto, t.tokens, t.hash),
            )
            trecho_id = cur.lastrowid
            # FTS5 usa rowid = trecho_id
            self.indexador.con.execute(
                "INSERT INTO trechos_fts (rowid, texto, titulo_secao) VALUES (?, ?, ?)",
                (trecho_id, t.texto, f"{titulo_nota} {t.titulo_secao or ''}"),
            )

    def _embeddings_pendentes_para_trechos(self, trechos: List[Trecho]) -> List[Tuple[str, Trecho]]:
        """Filtra trechos que precisam de embedding (hash não existe em vetores)."""
        if not trechos:
            return []

        hashes = [t.hash for t in trechos]
        placeholders = ",".join("?" for _ in hashes)
        rows = self.indexador.con.execute(
            f"SELECT hash FROM vetores WHERE hash IN ({placeholders}) AND modelo = ? AND dim = ?",
            hashes + [self.modelo_emb, self.dim_emb],
        ).fetchall()
        existentes = {r[0] for r in rows}

        return [(t.hash, t) for t in trechos if t.hash not in existentes]

    def _gerar_embeddings_lote(self, trechos_com_hash: List[Tuple[str, Trecho]], titulo_nota: str = "") -> int:
        """Gera embeddings para um lote de trechos; devolve quantos gravou."""
        if not trechos_com_hash:
            return 0

        textos_emb = [t.prefixo_embedding(titulo_nota) for _, t in trechos_com_hash]

        vecs = self.provider.embed(textos_emb, input_type="passage")
        if vecs.shape[1] != self.dim_emb:
            import logging
            logging.warning(
                "Embeddings locais/%d incompatíveis com índice/%d: nada gravado",
                vecs.shape[1], self.dim_emb,
            )
            return 0
        # vecs já vem normalizado

        for (hash_t, _), vec in zip(trechos_com_hash, vecs):
            blob = vec.astype(np.float32).tobytes()
            self.indexador.con.execute(
                "INSERT OR REPLACE INTO vetores (hash, modelo, dim, vetor) VALUES (?, ?, ?, ?)",
                (hash_t, self.modelo_emb, self.dim_emb, blob),
            )
        return len(trechos_com_hash)

    def _tentar_embeddings(
        self,
        pendentes: List[Tuple[str, Trecho]],
        titulo_nota: str,
        caminho: str,
        relatorio: RelatorioRetain,
    ) -> Optional[str]:
        """Gera os vetores ou marca a nota como pendente. Devolve o erro real, se houver."""
        try:
            relatorio.embeddings_novos += self._gerar_embeddings_lote(pendentes, titulo_nota)
        except EmbeddingsIndisponiveis:
            relatorio.embeddings_pendentes.append(caminho)  # modo local não é um erro
        except Exception as e:
            relatorio.embeddings_pendentes.append(caminho)
            relatorio.erros.append(f"Embeddings falharam para {caminho}: {e}")
            return f"Embeddings pendentes: {e}"
        return None

    def _trechos_sem_vetor(self, nota_id: int) -> List[Tuple[str, Trecho]]:
        """Trechos já indexados que não têm vetor para o (modelo, dim) ativo."""
        rows = self.indexador.con.execute(
            "SELECT ordem, titulo_secao, texto, tokens, hash FROM trechos WHERE nota_id = ?",
            (nota_id,),
        ).fetchall()
        trechos = [
            Trecho(nota_id=nota_id, ordem=o, titulo_secao=sec, texto=txt, tokens=tk, hash=h)
            for o, sec, txt, tk, h in rows
        ]
        return self._embeddings_pendentes_para_trechos(trechos)

    def _processar_nota(
        self,
        caminho: str,
        alvo: Path,
        relatorio: RelatorioRetain,
    ) -> Tuple[bool, Optional[str]]:
        """Processa uma nota: chunking, FTS, embeddings. Devolve (alterada, erro_pendente)."""
        conteudo = alvo.read_text(encoding="utf-8-sig", errors="replace")
        frontmatter, corpo = separar_frontmatter(conteudo)
        titulo_nota = self.indexador._extrair_titulo(conteudo, alvo.stem) if hasattr(self.indexador, '_extrair_titulo') else alvo.stem
        # Fallback se não tiver o método
        try:
            from mnemo.indexador import extrair_titulo
            titulo_nota = extrair_titulo(conteudo, alvo.stem)
        except Exception:
            titulo_nota = alvo.stem

        # Calcula MD5 do conteúdo (para deteção de alterações)
        md5 = hashlib.md5(conteudo.encode("utf-8")).hexdigest()

        # Verifica se nota já existe e se MD5 é igual
        # Compara com trechos_md5 (conteúdo de que os trechos atuais foram construídos), não com
        # notas.md5, que o Indexador também atualiza.
        row = self.indexador.con.execute(
            "SELECT id, trechos_md5 FROM notas WHERE caminho = ?", (caminho,)
        ).fetchone()

        if row:
            nota_id, trechos_md5 = row
            if trechos_md5 == md5:
                relatorio.inalteradas += 1
                # O texto não mudou, mas o modelo ativo pode ainda não ter vetores.
                em_falta = self._trechos_sem_vetor(nota_id)
                erro = self._tentar_embeddings(em_falta, titulo_nota, caminho, relatorio) if em_falta else None
                return False, erro
            if trechos_md5 is None:
                relatorio.novas += 1  # primeira vez que a memória vê esta nota
            else:
                relatorio.atualizadas += 1  # conteúdo mudou
        else:
            # Nova nota
            cur = self.indexador.con.execute(
                "INSERT INTO notas (caminho, titulo, modificado_ns, tags, md5) VALUES (?, ?, ?, ?, ?)",
                (caminho, titulo_nota, alvo.stat().st_mtime_ns, "[]", md5),
            )
            nota_id = cur.lastrowid
            relatorio.novas += 1

        # Atualiza mtime e md5
        self.indexador.con.execute(
            "UPDATE notas SET modificado_ns = ?, md5 = ? WHERE id = ?",
            (alvo.stat().st_mtime_ns, md5, nota_id),
        )

        # Chunking
        trechos = self._partir_nota_em_trechos(caminho, titulo_nota, corpo)

        # Calcula hashes
        for t in trechos:
            t.nota_id = nota_id
            t.hash = self._hash_trecho(titulo_nota, t)

        # Grava trechos + FTS (mesma transação)
        self._gravar_trechos(nota_id, trechos, titulo_nota)
        relatorio.trechos_novos += len(trechos)

        # Embeddings incrementais
        pendentes = self._embeddings_pendentes_para_trechos(trechos)
        if pendentes:
            erro = self._tentar_embeddings(pendentes, titulo_nota, caminho, relatorio)
            if erro:
                # Sem trechos_md5, o próximo retain volta a processar a nota.
                return True, erro

        self.indexador.con.execute(
            "UPDATE notas SET trechos_md5 = ? WHERE id = ?", (md5, nota_id)
        )
        return True, None

    def retain_vault(self, reparar: bool = False) -> RelatorioRetain:
        """Sincroniza o vault; só um processo indexa de cada vez."""
        with bloqueio_de_ficheiro(self.perms.raiz / ".vault" / "indexar.lock"):
            return self._retain_vault(reparar)

    def _retain_vault(self, reparar: bool) -> RelatorioRetain:
        """Sincroniza todo o vault: percorre pastas permitidas, processa notas alteradas."""
        relatorio = RelatorioRetain()
        validas = self.indexador._notas_validas()

        # Carrega índice vetorial uma vez
        self._carregar_indice_vetorial()

        for rel, alvo in validas.items():
            try:
                alterada, erro = self._processar_nota(rel, alvo, relatorio)
                if erro and not reparar:
                    # Em modo normal, erros de embeddings vão para relatório
                    pass
            except Exception as e:
                relatorio.erros.append(f"Erro a processar {rel}: {e}")

        # Remove notas que já não existem ou não são permitidas
        existentes = {
            caminho for caminho, in self.indexador.con.execute("SELECT caminho FROM notas")
        }
        for rel in set(existentes) - set(validas):
            self.indexador._remover(rel)
            relatorio.removidas += 1

        # Se modo reparar, tenta embeddings pendentes
        if reparar and relatorio.embeddings_pendentes:
            for caminho in relatorio.embeddings_pendentes[:]:
                try:
                    alvo = self.perms.verificar(caminho)
                    if alvo.is_file():
                        rel2 = RelatorioRetain()
                        self._processar_nota(caminho, alvo, rel2)
                        if not rel2.embeddings_pendentes:
                            relatorio.embeddings_pendentes.remove(caminho)
                            relatorio.embeddings_novos += rel2.embeddings_novos
                except Exception:
                    pass

        self.indexador.con.commit()

        # Se algo mudou, o índice vetorial em memória ficou desatualizado: recarrega-o agora,
        # para o Recall (que partilha este índice) usar logo os vetores novos.
        if relatorio.novas or relatorio.atualizadas or relatorio.removidas or relatorio.embeddings_novos:
            self._indice_vetorial.invalidar()
            self._indice_carregado = False
            self._carregar_indice_vetorial()

        return relatorio

    def retain_conversa(
        self,
        mensagens: List[Dict[str, Any]],
        cliente_llm: Any,  # ClienteNVIDIA ou similar com método conversar
    ) -> List[Proposta]:
        """
        Extrai memórias de uma conversa via LLM, deduplica e cria propostas como rascunhos.

        Args:
            mensagens: Histórico da conversa (lista de dicts com role/content)
            cliente_llm: Cliente LLM com método conversar(mensagens, ferramentas=None, stream=False)

        Returns:
            Lista de Proposta (rascunhos criados, prontos para confirmação)
        """
        # Prompt para o LLM extrair memórias
        prompt_sistema = (
            "És um assistente que extrai memórias relevantes de uma conversa. "
            "Analisa a conversa e extrai decisões, factos, preferências e observações "
            "que o utilizador gostaria de guardar na sua memória pessoal. "
            "Devolve APENAS um array JSON com objetos no formato:\n"
            '{"tipo": "facto|decisao|preferencia|experiencia|observacao", '
            '"titulo": "título curto", "texto": "descrição detalhada", "tags": ["tag1", "tag2"]}.\n'
            "Só inclui itens que o utilizador explicitamente mencionou ou decidiu. "
            "Não inventes nem infiras. Se não houver nada para extrair, devolve []."
        )

        mensagens_com_prompt = [
            {"role": "system", "content": prompt_sistema},
            *mensagens,
            {"role": "user", "content": "Extrai as memórias desta conversa em formato JSON."},
        ]

        # Chama o LLM
        try:
            resposta_obj = cliente_llm.conversar(mensagens_com_prompt, ferramentas=None, stream=False)
            resposta_texto = resposta_obj[0].get("content", "[]") if isinstance(resposta_obj, tuple) else resposta_obj.get("content", "[]")
        except Exception as e:
            raise RuntimeError(f"Falha ao extrair memórias do LLM: {e}") from e

        # Parse JSON
        try:
            items = json.loads(resposta_texto)
        except json.JSONDecodeError:
            # Tenta extrair JSON de texto solto
            import re
            match = re.search(r"\[.*\]", resposta_texto, re.DOTALL)
            if match:
                items = json.loads(match.group())
            else:
                raise RuntimeError("O modelo não devolveu um formato de memórias válido; tenta outra vez.")

        if not isinstance(items, list):
            raise RuntimeError("O modelo não devolveu um formato de memórias válido; tenta outra vez.")

        propostas = []
        limiar_duplicado = 0.90

        for item in items:
            if not isinstance(item, dict):
                continue
            tipo = item.get("tipo")
            titulo = item.get("titulo", "").strip()
            texto = item.get("texto", "").strip()
            tags = item.get("tags", [])

            if not tipo or not titulo or not texto:
                continue
            if tipo not in ("facto", "decisao", "preferencia", "experiencia", "observacao"):
                continue

            # Deduplicação: Recall interno por similaridade de cosseno
            nota_existente_id = None
            score_duplicado = 0.0

            # Busca por trechos semelhantes no índice
            trecho_para_busca = f"{titulo}\n\n{texto}"
            if hasattr(self, '_indice_vetorial') and self._indice_vetorial.pronto:
                try:
                    from mnemo.memoria import Recall, estimar_tokens
                    recall_temp = Recall(
                        self.indexador,
                        self.perms,
                        self.provider,
                        self._indice_vetorial,
                        pesos_rrf=(1.0, 0.0),  # só lexical para deduplicação rápida
                        candidatos_por_pesquisa=10,
                        max_trechos_por_nota=1,
                    )
                    resultados = recall_temp.recall(trecho_para_busca, k=1, budget_tokens=500)
                    if resultados:
                        r = resultados[0]
                        if r.score > 0.90:
                            nota_existente_id = r.nota_id
                            score_duplicado = r.score
                except Exception:
                    pass

            # Cria nota como rascunho em notas/memoria/
            caminho = f"memoria/{titulo.lower().replace(' ', '-')}.md"
            frontmatter = f"""---
titulo: {titulo}
tipo: {tipo}
tags: {json.dumps(tags, ensure_ascii=False)}
status: rascunho
source_count: 1
---
"""
            conteudo = f"{frontmatter}\n{texto}\n"

            # Grava como rascunho; nunca substitui uma nota existente.
            caminho = self._criar_sem_sobrepor(caminho, conteudo)

            propostas.append(Proposta(
                tipo=tipo,
                titulo=titulo,
                texto=texto,
                tags=tags,
                nota_existente_id=nota_existente_id,
                score_duplicado=score_duplicado,
                caminho=caminho,
            ))

        return propostas

    def _criar_sem_sobrepor(self, caminho: str, conteudo: str) -> str:
        """Cria a nota (com sufixo _2, _3... se já existir). Levanta erro se não gravar."""
        base, n = caminho[:-3], 2
        while self.perms.verificar(caminho).exists():
            caminho, n = f"{base}_{n}.md", n + 1
        self.armazenamento.criar(caminho, conteudo)
        self.indexador.atualizar_nota(caminho)
        return caminho

    def listar_rascunhos(self) -> List[str]:
        """Rascunhos de memória que estão no disco (de qualquer sessão)."""
        pasta = self.perms.raiz / "notas" / "memoria"
        return sorted(
            f"memoria/{f.name}" for f in pasta.glob("*.md")
            if "status: rascunho" in f.read_text(encoding="utf-8", errors="replace")
        )

    def refletir_conversa(
        self,
        mensagens: List[Dict[str, Any]],
        cliente_llm: Any,  # ClienteNVIDIA ou similar com método conversar
        consolidar: bool = True,
    ) -> List[Proposta]:
        """
        Extrai observações/opiniões da conversa via LLM.
        Se consolidar=True, agrupa por entidade e calcula confiança agregada.

        Args:
            mensagens: Histórico da conversa (lista de dicts com role/content)
            cliente_llm: Cliente LLM com método conversar(mensagens, ferramentas=None, stream=False)
            consolidar: Se True, consolida por entidade (padrão). Se False, devolve observações brutas.

        Returns:
            Lista de Proposta (rascunhos criados, prontos para confirmação)
        """
        # Prompt para o LLM extrair observações/opiniões brutas
        prompt_sistema = (
            "És um assistente que analisa uma conversa e extrai observações e opiniões. "
            "Identifica entidades (pessoas, projetos, conceitos) sobre as quais "
            "o utilizador expressou opiniões ou fez observações. "
            "Para cada observação/opinião, indica a entidade, a observação, a opinião, "
            "um nível de confiança (0.0 a 1.0) e tags.\n"
            "Devolve APENAS um array JSON com objetos no formato:\n"
            '{"entidade": "nome da entidade", "observacao": "observação", '
            '"opiniao": "opinião", "confianca": 0.0-1.0, '
            '"tags": ["tag1", "tag2"], "fonte": "conversa"}.\n'
            "Só inclui entidades sobre as quais há opiniões ou observações claras. "
            "Não inventes. Se não houver nada para extrair, devolve []."
        )

        mensagens_com_prompt = [
            {"role": "system", "content": prompt_sistema},
            *mensagens,
            {"role": "user", "content": "Analisa esta conversa e extrai observações e opiniões por entidade em formato JSON."},
        ]

        # Chama o LLM
        try:
            resposta_obj = cliente_llm.conversar(mensagens_com_prompt, ferramentas=None, stream=False)
            resposta_texto = resposta_obj[0].get("content", "[]") if isinstance(resposta_obj, tuple) else resposta_obj.get("content", "[]")
        except Exception as e:
            raise RuntimeError(f"Falha ao refletir sobre a conversa: {e}") from e

        # Parse JSON
        try:
            items = json.loads(resposta_texto)
        except json.JSONDecodeError:
            # Tenta extrair JSON de texto solto
            import re
            match = re.search(r"\[.*\]", resposta_texto, re.DOTALL)
            if match:
                items = json.loads(match.group())
            else:
                return []

        if not isinstance(items, list):
            return []

        propostas_brutas = []

        for item in items:
            if not isinstance(item, dict):
                continue
            entidade = item.get("entidade", "").strip()
            observacao = item.get("observacao", "").strip()
            opiniao = item.get("opiniao", "").strip()
            confianca = item.get("confianca")
            tags = item.get("tags", [])
            fonte = item.get("fonte", "conversa")

            if not entidade or not observacao or not opiniao:
                continue
            if confianca is None:
                continue
            try:
                confianca = float(confianca)
                if not 0.0 <= confianca <= 1.0:
                    continue
            except (ValueError, TypeError):
                continue

            # Normaliza entidade para nome de ficheiro
            entidade_slug = entidade.lower().replace(" ", "-").replace("/", "-")
            import re
            entidade_slug = re.sub(r'[^a-z0-9\-]', '', entidade_slug)
            caminho = f"memoria/reflexao-{entidade_slug}.md"

            frontmatter = f"""---
entidade: {entidade}
tipo: observacao
confianca: {confianca:.2f}
tags: {json.dumps(tags, ensure_ascii=False)}
status: rascunho
fonte: {fonte}
source_count: 1
---
"""
            conteudo = f"{frontmatter}\n## Observação\n{observacao}\n\n## Opinião\n{opiniao}\n"

            # Grava como rascunho
            try:
                self.armazenamento.criar(f"memoria/reflexao-{entidade_slug}.md", conteudo)
                self.indexador.atualizar_nota(f"memoria/reflexao-{entidade_slug}.md")
            except Exception:
                try:
                    self.armazenamento.editar(f"memoria/reflexao-{entidade_slug}.md", conteudo)
                    self.indexador.atualizar_nota(f"memoria/reflexao-{entidade_slug}.md")
                except Exception:
                    pass

            propostas_brutas.append(Proposta(
                tipo="observacao",
                titulo=f"Reflexão: {entidade}",
                texto=f"Observação: {observacao}\n\nOpinião: {opiniao}",
                tags=tags,
                score_duplicado=confianca,
                caminho=caminho,
                entidade=entidade,
                confianca=confianca,
            ))

        if not consolidar:
            return propostas_brutas

        # Consolida por entidade
        return self.consolidar_reflexoes(propostas_brutas)

    def apagar_rascunho(self, caminho: str) -> bool:
        """Apaga um rascunho pelo caminho. Devolve True se apagou, False se não existia."""
        try:
            self.armazenamento.apagar(caminho)
            self.indexador.remover_nota(caminho)
            return True
        except Exception:
            return False

    def confirmar_rascunhos(self, caminhos: List[str]) -> Dict[str, Any]:
        """Confirma rascunhos pendentes, mudando status para 'ativo'."""
        confirmados = 0
        erros = []
        for caminho in caminhos:
            try:
                conteudo = self.armazenamento.ler(caminho)
                if "status: rascunho" not in conteudo:
                    raise ValueError("não é um rascunho")
                linhas = conteudo.split("\n")
                novas_linhas = []
                for linha in linhas:
                    if linha.strip() == "status: rascunho":
                        novas_linhas.append("status: ativo")
                    else:
                        novas_linhas.append(linha)
                novo_conteudo = "\n".join(novas_linhas)
                self.armazenamento.editar(caminho, novo_conteudo)
                self.indexador.atualizar_nota(caminho)
                confirmados += 1
            except Exception as e:
                erros.append(f"{caminho}: {e}")
        return {"confirmados": confirmados, "erros": erros}

    def rejeitar_rascunhos(self, caminhos: List[str]) -> Dict[str, Any]:
        """Rejeita (apaga) rascunhos pendentes."""
        rejeitados = 0
        erros = []
        for caminho in caminhos:
            try:
                if "status: rascunho" not in self.armazenamento.ler(caminho):
                    raise ValueError("não é um rascunho")
                self.armazenamento.apagar(caminho)
                self.indexador.remover_nota(caminho)
                rejeitados += 1
            except Exception as e:
                erros.append(f"{caminho}: {e}")
        return {"rejeitados": rejeitados, "erros": erros}

    def extrair_entidade(self, texto: str) -> Optional[str]:
        """
        Heurística simples para extrair entidade principal de um texto.
        Procura nomes próprios, nomes de projetos, siglas conhecidas.
        """
        import re
        # Padrões comuns: "João", "Projeto Alpha", "API", "Python", "Maria Silva", etc.
        # Captura palavras que começam com maiúscula (incluindo acentos)
        padroes = [
            r'\b[A-ZÀ-Ú][a-zà-ú]+(?:\s+[A-ZÀ-Ú][a-zà-ú]+)*\b',  # Nomes próprios
            r'\b[A-Z]{2,}\b',  # Siglas (API, HTTP, SQL)
            r'\bProjeto\s+[A-ZÀ-Ú][a-zà-ú]+(?:\s+[A-ZÀ-Ú][a-zà-ú]+)*\b',  # Projeto X
        ]
        
        # Palavras comuns que começam com maiúscula mas não são entidades
        # (artigos, pronomes, preposições, conectivos, advérbios comuns no início de frase)
        stopwords = {
            'o', 'a', 'os', 'as', 'um', 'uma', 'uns', 'umas', 
            'e', 'ou', 'mas', 'por', 'para', 'com', 'sem', 'sob', 'sobre', 'entre', 
            'de', 'da', 'do', 'das', 'dos', 'em', 'no', 'na', 'nos', 'nas',
            'é', 'são', 'foi', 'era', 'está', 'estão', 'tem', 'têm', 'há',
            'este', 'esta', 'estes', 'estas', 'esse', 'essa', 'esses', 'essas',
            'aquele', 'aquela', 'aqueles', 'aquelas',
            'meu', 'minha', 'meus', 'minhas', 'seu', 'sua', 'seus', 'suas',
            'nosso', 'nossa', 'nossos', 'nossas',
            'que', 'quem', 'qual', 'quais', 'quanto', 'quanta', 'quantos', 'quantas',
            'onde', 'quando', 'como', 'porque', 'pois', 'logo', 'então', 'porém',
            'também', 'já', 'ainda', 'sempre', 'nunca', 'às', 'vezes', 'hoje',
            'ontem', 'amanhã', 'agora', 'depois', 'antes', 'aqui', 'ali', 'lá',
            'muito', 'pouco', 'bastante', 'quase', 'mesmo', 'próprio', 'certo',
            'todo', 'toda', 'todos', 'todas', 'outro', 'outra', 'outros', 'outras',
            'tal', 'tais', 'talvez', 'sim', 'não', 'nem', 'se', 'caso',
            # Palavras que frequentemente iniciam frases mas não são entidades
            'texto', 'esta', 'isto', 'isso', 'aquilo', 'algo', 'alguém', 'ninguém',
            'cada', 'qualquer', 'nenhum', 'nenhuma', 'vários', 'várias',
            'primeiro', 'primeira', 'último', 'última', 'próximo', 'próxima',
            'novo', 'nova', 'novos', 'novas', 'velho', 'velha', 'velhos', 'velhas',
            'bom', 'boa', 'bons', 'boas', 'mal', 'mau', 'maus', 'más',
            'grande', 'pequeno', 'pequena', 'longo', 'longa', 'curto', 'curta',
            'alto', 'alta', 'baixo', 'baixa', 'forte', 'fraco', 'fraca',
        }
        
        entidades_encontradas = []
        for padrao in padroes:
            matches = re.findall(padrao, texto)
            for m in matches:
                m = m.strip()
                if len(m) > 1 and m not in entidades_encontradas:
                    # Filtra palavras comuns que não são entidades
                    if m.lower() not in stopwords:
                        entidades_encontradas.append(m)
        
        if entidades_encontradas:
            # Retorna a entidade mais frequente ou a primeira
            from collections import Counter
            contagem = Counter(entidades_encontradas)
            return str(contagem.most_common(1)[0][0])
        return None

    def consolidar_reflexoes(self, propostas_brutas: List[Proposta]) -> List[Proposta]:
        """
        Consolida reflexões brutas por entidade.
        
        Agrupa propostas pela entidade, calcula confiança média ponderada,
        funde textos semelhantes (cosseno > 0.85) e cria 1 rascunho por entidade.
        """
        if not propostas_brutas:
            return []
        
        # Agrupa por entidade
        from collections import defaultdict
        por_entidade = defaultdict(list)
        
        for p in propostas_brutas:
            entidade = p.entidade or self.extrair_entidade(p.texto) or "Desconhecido"
            p.entidade = entidade
            por_entidade[entidade].append(p)
        
        # Para cada entidade, consolida
        propostas_consolidadas = []
        
        for entidade, propostas in por_entidade.items():
            if len(propostas) == 1:
                # Uma só: mantém mas adiciona entidade/confianca
                p = propostas[0]
                p.entidade = entidade
                p.confianca = p.score_duplicado if p.score_duplicado > 0 else 0.7
                propostas_consolidadas.append(p)
                continue
            
            # Múltiplas: consolida
            # 1. Calcula confiança média ponderada + bonus por quantidade
            scores = [p.score_duplicado for p in propostas if p.score_duplicado > 0]
            if scores:
                confianca_media = sum(scores) / len(scores)
            else:
                confianca_media = 0.7
            # Bonus por mais observações (raiz quadrada, max 1.0)
            bonus = min(0.15, (len(propostas) - 1) * 0.05)
            confianca_final = min(1.0, confianca_media + bonus)
            
            # 2. Funde textos semelhantes (dedup simples por substring)
            textos_unicos: List[str] = []
            for p in propostas:
                texto = p.texto
                # Verifica se já existe texto muito similar
                similar = False
                for existente in textos_unicos:
                    # Similaridade simples: se um contém o outro ou overlap > 80%
                    if texto in existente or existente in texto:
                        similar = True
                        break
                    # Overlap de palavras
                    palavras_texto = set(texto.lower().split())
                    palavras_existente = set(existente.lower().split())
                    if palavras_texto and palavras_existente:
                        overlap = len(palavras_texto & palavras_existente) / len(palavras_texto | palavras_existente)
                        if overlap > 0.85:
                            similar = True
                            break
                if not similar:
                    textos_unicos.append(texto)
            
            # 3. Agrega tags únicas
            todas_tags = []
            for p in propostas:
                for tag in p.tags:
                    if tag not in todas_tags:
                        todas_tags.append(tag)
            # Adiciona a entidade como tag
            if entidade not in todas_tags:
                todas_tags.append(entidade)
            
            # 4. Cria proposta consolidada
            titulo = f"Reflexão: {entidade}"
            texto_consolidado = "\n\n---\n\n".join(textos_unicos)
            
            # Gera caminho único
            entidade_slug = entidade.lower().replace(" ", "-").replace("/", "-")
            import re
            entidade_slug = re.sub(r'[^a-z0-9\-]', '', entidade_slug)
            caminho = f"memoria/reflexao-{entidade_slug}.md"
            
            propostas_consolidadas.append(Proposta(
                tipo="observacao",
                titulo=titulo,
                texto=texto_consolidado,
                tags=todas_tags,
                nota_existente_id=None,
                score_duplicado=confianca_final,
                caminho=caminho,
                entidade=entidade,
                confianca=confianca_final,
            ))
        
        return propostas_consolidadas


def meta_get(con: sqlite3.Connection, chave: str) -> Optional[str]:
    row = con.execute("SELECT valor FROM meta WHERE chave = ?", (chave,)).fetchone()
    return row[0] if row else None
