"""Recall: busca híbrida (BM25 + embeddings), fusão RRF, diversidade, budget de tokens."""

from __future__ import annotations

from typing import List, Optional, Set, Tuple, Any, Dict

import numpy as np

from mnemo import Permissoes
from mnemo.indexador import Indexador
from mnemo.memoria.embeddings import EmbeddingsIndisponiveis
from mnemo.memoria import (
    Resultado,
    IndiceVetorial,
    EmbeddingProvider,
    FakeEmbeddings,
    ConsultaCache,
    estimar_tokens,
)
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass


@dataclass
class RecallParams:
    """Parâmetros avançados para busca recall."""
    k: int = 8
    budget_tokens: int = 2000
    tags: Optional[List[str]] = None
    tipos: Optional[List[str]] = None
    status: Optional[List[str]] = None
    entidade: Optional[str] = None
    since_ns: Optional[int] = None
    until_ns: Optional[int] = None
    peso_recencia: float = 0.1
    peso_confianca: float = 0.15
    explicar: bool = False

    @staticmethod
    def from_query_params(
        k: int = 8,
        budget_tokens: int = 2000,
        tags: Optional[List[str]] = None,
        tipos: Optional[List[str]] = None,
        status: Optional[List[str]] = None,
        entidade: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        peso_recencia: float = 0.1,
        peso_confianca: float = 0.15,
        explicar: bool = False,
    ) -> "RecallParams":
        """Cria RecallParams a partir de parâmetros de query (strings ISO para datas)."""
        since_ns = None
        until_ns = None
        if since:
            try:
                dt = datetime.fromisoformat(since)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                since_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'since' inválida: {since}") from exc
        if until:
            try:
                dt = datetime.fromisoformat(until)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                until_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'until' inválida: {until}") from exc
        return RecallParams(
            k=k,
            budget_tokens=budget_tokens,
            tags=tags,
            tipos=tipos,
            status=status,
            entidade=entidade,
            since_ns=since_ns,
            until_ns=until_ns,
            peso_recencia=peso_recencia,
            peso_confianca=peso_confianca,
            explicar=explicar,
        )


class Recall:
    """Busca híbrida: lexical (BM25) + semântica (cosseno) com fusão RRF."""

    def __init__(
        self,
        indexador: Indexador,
        permissoes: Permissoes,
        provider: EmbeddingProvider,
        indice_vetorial: IndiceVetorial,
        pesos_rrf: Tuple[float, float] = (1.0, 1.0),
        k0_rrf: int = 60,
        candidatos_por_pesquisa: int = 50,
        max_trechos_por_nota: int = 2,
        chars_por_token: float = 3.5,
    ) -> None:
        self.indexador = indexador
        self.permissoes = permissoes
        self.provider = provider
        self.indice_vetorial = indice_vetorial
        self.pesos_rrf = pesos_rrf  # (peso_lex, peso_sem)
        self.k0_rrf = k0_rrf
        self.candidatos_por_pesquisa = candidatos_por_pesquisa
        self.max_trechos_por_nota = max_trechos_por_nota
        self.chars_por_token = chars_por_token
        self._cache_consulta = ConsultaCache()

    def _ids_permitidos(
        self,
        tags: Optional[List[str]] = None,
        tipos: Optional[List[str]] = None,
        status: Optional[List[str]] = None,
        entidade: Optional[str] = None,
        since_ns: Optional[int] = None,
        until_ns: Optional[int] = None,
    ) -> List[int]:
        """Devolve IDs de notas permitidas (filtro por pastas + tags + tipos + status + entidade + temporal)."""
        # Começa com todas as notas permitidas por pastas
        validas = self.indexador._notas_validas()
        if not validas:
            return []

        # Obtém IDs das notas válidas com filtros adicionais no SQL
        placeholders = ",".join("?" for _ in validas)
        conditions = ["caminho IN (" + placeholders + ")"]
        params_list: List[Any] = list(validas.keys())

        # Filtro por tags
        if tags:
            tags_norm = [t.lower() for t in tags]
            ph_tags = ",".join("?" for _ in tags_norm)
            conditions.append(f"id IN (SELECT nota_id FROM nota_tags WHERE tag IN ({ph_tags}) GROUP BY nota_id HAVING COUNT(DISTINCT tag) = ?)")
            params_list.extend(tags_norm)
            params_list.append(len(tags_norm))

        # Filtro por tipo
        if tipos:
            ph_tipos = ",".join("?" for _ in tipos)
            conditions.append(f"tipo IN ({ph_tipos})")
            params_list.extend(tipos)

        # Filtro por status
        if status:
            ph_status = ",".join("?" for _ in status)
            conditions.append(f"status IN ({ph_status})")
            params_list.extend(status)

        # Filtro por entidade
        if entidade:
            conditions.append("entidade = ?")
            params_list.append(entidade)

        # Filtro temporal since
        if since_ns is not None:
            conditions.append("modificado_ns >= ?")
            params_list.append(since_ns)

        # Filtro temporal until
        if until_ns is not None:
            conditions.append("modificado_ns <= ?")
            params_list.append(until_ns)

        where_clause = " AND ".join(conditions)
        query = f"SELECT id FROM notas WHERE {where_clause}"
        rows = self.indexador.con.execute(query, params_list).fetchall()
        return [r[0] for r in rows]

    def _bm25(self, consulta: str, ids_permitidos: List[int], n: int) -> List[Tuple[int, int, float]]:
        """Busca lexical no trechos_fts. Devolve [(trecho_id, nota_id, score_bm25), ...]."""
        if not ids_permitidos:
            return []

        import re

        # Stopwords comuns em português (ignoradas na pesquisa lexical).
        stopwords = {
            "de", "a", "o", "que", "e", "do", "da", "em", "um", "para",
            "com", "não", "uma", "os", "no", "se", "na", "por", "mais",
            "as", "dos", "como", "mas", "ao", "ele", "das", "à", "seu",
            "sua", "ou", "quando", "muito", "nos", "já", "eu", "também",
            "só", "pelo", "pela", "até", "isso", "ela", "entre", "depois",
            "sem", "mesmo", "aos", "seus", "quem", "nas", "me", "esse",
            "eles", "você", "essa", "num", "numa", "pelos", "pelas", "qual",
            "nós", "lhe", "deles", "delas", "qualquer", "ontem", "hoje", "amanhã",
        }
        termos = [t for t in re.findall(r"\w+", consulta.lower()) if t not in stopwords]
        if not termos:
            return []

        # OR implícito: devolver trechos que contenham QUALQUER termo,
        # ordenados por relevância BM25 (não AND como antes).
        expressao = " OR ".join(f'"{t}"*' for t in termos)
        placeholders = ",".join("?" for _ in ids_permitidos)

        sql = f"""
            SELECT t.id, t.nota_id, bm25(trechos_fts, 1.0, 0.5)
            FROM trechos_fts JOIN trechos t ON t.id = trechos_fts.rowid
            WHERE trechos_fts MATCH ?
              AND t.nota_id IN ({placeholders})
            ORDER BY bm25(trechos_fts, 1.0, 0.5)
            LIMIT ?
        """
        params = (expressao,) + tuple(ids_permitidos) + (n,)
        rows = self.indexador.con.execute(sql, params).fetchall()
        return [(r[0], r[1], -r[2]) for r in rows]  # score positivo (maior = melhor)

    def _semantica(self, consulta: str, ids_permitidos: List[int], n: int) -> List[Tuple[int, int, float]]:
        """Busca semântica via cosseno. Devolve [(trecho_id, nota_id, score_cos), ...].
        
        Degradação graciosa: se embeddings falharem (rede, API, índice vazio), 
        retorna lista vazia para que o recall funcione só com BM25.
        """
        if not self.indice_vetorial.pronto or not ids_permitidos:
            return []

        # Obtém embedding da consulta (com cache)
        cache_key = f"{self.provider.modelo}:{self.provider.dim}:query:{consulta}"
        vetor_consulta = self._cache_consulta.get(cache_key)
        if vetor_consulta is None:
            try:
                vecs = self.provider.embed([consulta], input_type="query")
                vetor_consulta = vecs[0]
                if vetor_consulta.shape[0] != self.indice_vetorial.dim:
                    import logging
                    logging.warning(
                        "Dimensão da consulta (%d) != índice (%d): pesquisa só por texto",
                        vetor_consulta.shape[0], self.indice_vetorial.dim,
                    )
                    return []
                self._cache_consulta.set(cache_key, vetor_consulta)
            except EmbeddingsIndisponiveis:
                return []  # modo local: só BM25, sem aviso em cada pergunta
            except Exception as e:
                # Degradação graciosa: loga e retorna vazio para fallback lexical
                import logging
                logging.warning(f"Falha ao embeber consulta (fallback lexical): {e}")
                return []

        # Mapeia ids_permitidos (nota_ids) para índices locais em _hashes
        # Precisamos de saber quais trechos pertencem a notas permitidas
        if not ids_permitidos:
            return []

        placeholders = ",".join("?" for _ in ids_permitidos)
        rows = self.indexador.con.execute(
            f"SELECT id FROM trechos WHERE nota_id IN ({placeholders}) ORDER BY id",
            list(ids_permitidos),
        ).fetchall()
        trecho_ids_permitidos = [r[0] for r in rows]

        if not trecho_ids_permitidos:
            return []

        # Obtém hashes dos trechos permitidos
        hashes_permitidos = self._hashes_por_trecho_id(trecho_ids_permitidos)

        # Top-k no índice vetorial (sem filtro de índices, filtraremos depois)
        top_k = self.indice_vetorial.top_k(vetor_consulta, n * 3)  # busca mais para compensar filtragem

        # Mapeia de volta para trecho_id, filtrando apenas os permitidos
        hash_list = self.indice_vetorial._hashes
        hashes_permitidos_set = set(hashes_permitidos)
        resultados = []
        for idx_local, score in top_k:
            if 0 <= idx_local < len(hash_list):
                hash_t = hash_list[idx_local]
                if hash_t not in hashes_permitidos_set:
                    continue
                # Obtém trecho_id e nota_id do hash
                row = self.indexador.con.execute(
                    "SELECT id, nota_id FROM trechos WHERE hash = ?", (hash_t,)
                ).fetchone()
                if row:
                    resultados.append((row[0], row[1], score))

        return resultados

    def _hashes_por_trecho_id(self, trecho_ids: List[int]) -> List[str]:
        if not trecho_ids:
            return []
        placeholders = ",".join("?" for _ in trecho_ids)
        rows = self.indexador.con.execute(
            f"SELECT hash FROM trechos WHERE id IN ({placeholders})",
            trecho_ids,
        ).fetchall()
        return [r[0] for r in rows]

    def _rrf_fusion(
        self,
        lex: List[Tuple[int, int, float]],
        sem: List[Tuple[int, int, float]],
        peso_lex: Optional[float] = None,
        peso_sem: Optional[float] = None,
    ) -> List[Tuple[int, int, float, dict[str, Any]]]:
        """
        Fusão RRF: score = sum(peso / (k0 + rank)).
        Devolve [(trecho_id, nota_id, score_rrf, {"lex": rank, "sem": rank, "score_lex": float, "score_sem": float}), ...]
        """
        if peso_lex is None:
            peso_lex = self.pesos_rrf[0]
        if peso_sem is None:
            peso_sem = self.pesos_rrf[1]

        # Rank de cada resultado em cada lista (1-indexed)
        rank_lex = {tid: i + 1 for i, (tid, _, _) in enumerate(lex)}
        rank_sem = {tid: i + 1 for i, (tid, _, _) in enumerate(sem)}
        
        # Scores originais (BM25 e cosseno)
        score_lex_dict = {tid: score for tid, _, score in lex}
        score_sem_dict = {tid: score for tid, _, score in sem}

        # Todos os trechos únicos
        todos_ids = set(rank_lex.keys()) | set(rank_sem.keys())

        fundidos = []
        for tid in todos_ids:
            score = 0.0
            origem: dict[str, Any] = {}
            if tid in rank_lex:
                score += peso_lex / (self.k0_rrf + rank_lex[tid])
                origem["lex"] = rank_lex[tid]
                origem["score_lex"] = score_lex_dict[tid]
            if tid in rank_sem:
                score += peso_sem / (self.k0_rrf + rank_sem[tid])
                origem["sem"] = rank_sem[tid]
                origem["score_sem"] = score_sem_dict[tid]

            # Obtém nota_id
            row = self.indexador.con.execute("SELECT nota_id FROM trechos WHERE id = ?", (tid,)).fetchone()
            if row:
                fundidos.append((tid, row[0], score, origem))

        # Ordena por score descendente
        fundidos.sort(key=lambda x: x[2], reverse=True)
        return fundidos

    def _diversificar(self, fundidos: List[Tuple[int, int, float, dict[str, int]]]) -> List[Tuple[int, int, float, dict[str, int]]]:
        """Limita a max_trechos_por_nota."""
        if self.max_trechos_por_nota <= 0:
            return fundidos

        contagem_por_nota: dict[int, int] = {}
        resultado = []
        for tid, nid, score, origem in fundidos:
            cnt = contagem_por_nota.get(nid, 0)
            if cnt < self.max_trechos_por_nota:
                resultado.append((tid, nid, score, origem))
                contagem_por_nota[nid] = cnt + 1
        return resultado

    def recall_vetorial(
        self,
        consulta: str,
        *,
        k: int = 8,
        budget_tokens: int = 2000,
        tags: Optional[List[str]] = None,
        tipos: Optional[List[str]] = None,
        status: Optional[List[str]] = None,
        entidade: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        explicar: bool = False,
    ) -> List[Resultado]:
        """Busca APENAS semântica (embeddings + cosseno), sem BM25/RRF.
        
        Útil para consultas conceituais onde palavras-chave falham.
        
        Args:
            consulta: Texto da consulta
            k: Número máximo de resultados
            budget_tokens: Orçamento de tokens para resultados
            tags: Filtrar por tags (todas devem estar presentes)
            tipos: Filtrar por tipo (facto, decisao, preferencia, experiencia, observacao)
            status: Filtrar por status (ativo, rascunho, arquivado)
            entidade: Filtrar por entidade (ex: "João", "Projeto Alpha")
            since: Data ISO (ex: "2026-01-01") - só notas modificadas depois
            until: Data ISO (ex: "2026-12-31") - só notas modificadas antes
            explicar: Se True, inclui breakdown do score na origem
            adaptativo: Se True, usa pesos adaptativos baseados em feedback histórico
        """
        from datetime import datetime, timezone
        
        # Converte since/until strings para nanossegundos
        since_ns = None
        until_ns = None
        if since:
            try:
                dt = datetime.fromisoformat(since)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                since_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'since' inválida: {since}") from exc
        if until:
            try:
                dt = datetime.fromisoformat(until)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                until_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'until' inválida: {until}") from exc
        
        ids_permitidos = self._ids_permitidos(
            tags=tags,
            tipos=tipos,
            status=status,
            entidade=entidade,
            since_ns=since_ns,
            until_ns=until_ns,
        )
        
        # APENAS busca semântica (sem BM25, sem RRF)
        sem = self._semantica(consulta, ids_permitidos, self.candidatos_por_pesquisa)
        
        if not sem:
            return []  # graceful degradation: sem embeddings = sem resultados
        
        # Para busca vetorial pura, o score é só o cosseno
        fundidos: List[Tuple[int, int, float, Dict[str, int]]] = []
        for tid, nid, score_cos in sem:
            # Obtém nota_id do trecho
            row = self.indexador.con.execute("SELECT nota_id FROM trechos WHERE id = ?", (tid,)).fetchone()
            if row:
                fundidos.append((tid, row[0], score_cos, {"sem": 1}))
        
        # Diversidade
        fundidos = self._diversificar(fundidos)
        
        # Empacota resultados (sem peso_recencia/peso_confianca para busca vetorial pura)
        resultados = self._empacotar_resultados(fundidos, k, budget_tokens, 0.0, 0.0, explicar)
        
        if explicar:
            # Adiciona info de debug
            for r in resultados:
                r.origem["explicar"] = {
                    "sem_count": len(sem),
                    "ids_permitidos": len(ids_permitidos),
                }
        
        return resultados

    def timeline(
        self,
        *,
        granularidade: str = "day",  # "day", "week", "month"
        since: Optional[str] = None,
        until: Optional[str] = None,
        entidade: Optional[str] = None,
        tipo: Optional[str] = None,
        top_k_topicos: int = 5,
    ) -> Dict[str, Any]:
        """Agrega memórias em linha do tempo por período.
        
        Args:
            granularidade: "day", "week" ou "month"
            since: Data ISO inicial (ex: "2026-01-01")
            until: Data ISO final (ex: "2026-12-31")
            entidade: Filtrar por entidade específica
            tipo: Filtrar por tipo (facto, decisao, preferencia, experiencia, observacao)
            top_k_topicos: Quantos tópicos principais por bucket
            
        Returns:
            Dict com granularidade, período e buckets da timeline
        """
        from datetime import datetime, timezone
        from collections import Counter
        import re
        
        # Valida granularidade
        if granularidade not in ("day", "week", "month"):
            raise ValueError(f"Granularidade inválida: {granularidade}. Use 'day', 'week' ou 'month'")
        
        # Converte since/until strings para nanossegundos
        since_ns = None
        until_ns = None
        if since:
            try:
                dt = datetime.fromisoformat(since)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                since_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'since' inválida: {since}") from exc
        if until:
            try:
                dt = datetime.fromisoformat(until)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                until_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'until' inválida: {until}") from exc
        
        # Obtém IDs permitidos com filtros
        ids_permitidos = self._ids_permitidos(
            tags=None,
            tipos=[tipo] if tipo else None,
            status=None,
            entidade=entidade,
            since_ns=since_ns,
            until_ns=until_ns,
        )
        
        if not ids_permitidos:
            return {
                "granularidade": granularidade,
                "periodo": {"desde": since, "ate": until},
                "buckets": []
            }
        
        # Busca todas as notas no período (sem busca textual, só filtro temporal/entidade/tipo)
        # Obtém todas as notas dos IDs permitidos com suas infos
        placeholders = ",".join("?" for _ in ids_permitidos)
        query = f"""
            SELECT id, caminho, titulo, tipo, status, entidade, modificado_ns
            FROM notas
            WHERE id IN ({placeholders})
            ORDER BY modificado_ns
        """
        rows = self.indexador.con.execute(query, ids_permitidos).fetchall()
        
        if not rows:
            return {
                "granularidade": granularidade,
                "periodo": {"desde": since, "ate": until},
                "buckets": []
            }
        
        # Função para obter chave do bucket baseada na granularidade
        def bucket_key(modificado_ns: int) -> str:
            dt = datetime.fromtimestamp(modificado_ns / 1_000_000_000, tz=timezone.utc)
            if granularidade == "day":
                return dt.strftime("%Y-%m-%d")
            elif granularidade == "week":
                # ISO week format: YYYY-WWW
                return dt.strftime("%G-W%V")
            else:  # month
                return dt.strftime("%Y-%m")
        
        def bucket_range(modificado_ns: int) -> Tuple[int, int]:
            dt = datetime.fromtimestamp(modificado_ns / 1_000_000_000, tz=timezone.utc)
            if granularidade == "day":
                inicio = dt.replace(hour=0, minute=0, second=0, microsecond=0)
                fim = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
            elif granularidade == "week":
                # Início da semana (segunda-feira)
                inicio = dt - timedelta(days=dt.weekday())
                inicio = inicio.replace(hour=0, minute=0, second=0, microsecond=0)
                fim = inicio + timedelta(days=6, hours=23, minutes=59, seconds=59)
            else:  # month
                inicio = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                if dt.month == 12:
                    fim = dt.replace(year=dt.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(microseconds=1)
                else:
                    fim = dt.replace(month=dt.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(microseconds=1)
            return (
                int(inicio.timestamp() * 1_000_000_000),
                int(fim.timestamp() * 1_000_000_000)
            )
        
        from datetime import timedelta
        
        # Agrupa por bucket
        buckets: Dict[str, Dict[str, Any]] = {}
        
        for row in rows:
            nid, caminho, titulo, tipo_nota, status_nota, entidade_nota, modificado_ns = row
            
            key = bucket_key(modificado_ns)
            inicio_ns, fim_ns = bucket_range(modificado_ns)
            
            if key not in buckets:
                buckets[key] = {
                    "periodo": key,
                    "inicio_ns": inicio_ns,
                    "fim_ns": fim_ns,
                    "notas": [],
                    "tipos": Counter(),
                    "entidades": Counter(),
                    "termos": Counter(),
                }
            
            bucket = buckets[key]
            bucket["notas"].append(nid)
            if tipo_nota:
                bucket["tipos"][tipo_nota] += 1
            if entidade_nota:
                bucket["entidades"][entidade_nota] += 1
            
            # Extrai termos do título e caminho para tópicos
            # Busca trechos da nota para extrair termos
            trechos_query = "SELECT texto FROM trechos WHERE nota_id = ?"
            trechos_rows = self.indexador.con.execute(trechos_query, (nid,)).fetchall()
            for (texto,) in trechos_rows:
                # Extrai palavras significativas (mais de 3 chars, não stopwords)
                palavras = re.findall(r'\b[a-záàâãéêíóôõúüç]{4,}\b', texto.lower())
                stopwords = {'para', 'sobre', 'entre', 'sobre', 'sobre', 'sobre', 'esta', 'este', 'essa', 'esses', 
                            'aquela', 'aqueles', 'aquela', 'aqueles', 'muito', 'muitos', 'muitas', 'muita',
                            'também', 'mais', 'menos', 'pelo', 'pela', 'pelos', 'pelas', 'pelo', 'pela',
                            'quando', 'onde', 'como', 'porque', 'pois', 'logo', 'então', 'porém', 'contudo',
                            'todavia', 'entretanto', 'mas', 'porem', 'logo', 'assim', 'pois', 'sim', 'não',
                            'ser', 'ter', 'haver', 'fazer', 'dizer', 'ver', 'vir', 'ir', 'dar', 'fazer'}
                for p in palavras:
                    if p not in stopwords and len(p) >= 4:
                        bucket["termos"][p] += 1
        
        # Constrói resultado final
        buckets_ordenados = []
        for key in sorted(buckets.keys()):
            bucket = buckets[key]
            inicio_ns = bucket["inicio_ns"]
            fim_ns = bucket["fim_ns"]
            
            inicio_dt = datetime.fromtimestamp(inicio_ns / 1_000_000_000, tz=timezone.utc)
            fim_dt = datetime.fromtimestamp(fim_ns / 1_000_000_000, tz=timezone.utc)
            
            total_notas = len(bucket["notas"])
            
            # Conta tipos
            tipos_dict = dict(bucket["tipos"])
            
            # Entidades principais
            entidades_principais = [e for e, _ in bucket["entidades"].most_common(5)]
            
            # Tópicos principais
            topicos = [{"termo": t, "freq": f} for t, f in bucket["termos"].most_common(top_k_topicos)]
            
            buckets_ordenados.append({
                "periodo": key,
                "inicio": inicio_dt.strftime("%Y-%m-%d"),
                "fim": fim_dt.strftime("%Y-%m-%d"),
                "total_notas": total_notas,
                "tipos": tipos_dict,
                "entidades_principais": entidades_principais,
                "topicos": topicos,
            })
        
        # Determina período geral
        todas_datas = [r[6] for r in rows]
        periodo_inicio = datetime.fromtimestamp(min(todas_datas) / 1_000_000_000, tz=timezone.utc)
        periodo_fim = datetime.fromtimestamp(max(todas_datas) / 1_000_000_000, tz=timezone.utc)
        
        return {
            "granularidade": granularidade,
            "periodo": {
                "desde": periodo_inicio.strftime("%Y-%m-%d"),
                "ate": periodo_fim.strftime("%Y-%m-%d"),
            },
            "buckets": buckets_ordenados,
        }

    def _calcular_score_final(
        self,
        score_rrf: float,
        nid: int,
        peso_recencia: float,
        peso_confianca: float,
    ) -> Tuple[float, Dict[str, float]]:
        """Calcula score final combinando RRF + recência + confiança.
        
        Returns: (score_final, breakdown_dict)
        """
        if peso_recencia == 0 and peso_confianca == 0:
            return score_rrf, {"rrf": score_rrf}
        
        # Busca modificado_ns e confianca (do frontmatter status/tipo)
        row = self.indexador.con.execute(
            "SELECT modificado_ns, tipo, status, entidade FROM notas WHERE id = ?",
            (nid,),
        ).fetchone()
        
        if not row:
            return score_rrf, {"rrf": score_rrf}
        
        modificado_ns, tipo, status, entidade = row
        breakdown = {"rrf": score_rrf}
        score_final = score_rrf
        
        # Recência: normaliza para 0-1 baseado em janela de 30 dias
        if peso_recencia > 0 and modificado_ns:
            import time
            agora_ns = int(time.time() * 1_000_000_000)
            janela_ns = 30 * 24 * 60 * 60 * 1_000_000_000  # 30 dias
            idade_ns = agora_ns - modificado_ns
            recencia_norm = max(0.0, 1.0 - (idade_ns / janela_ns))
            score_final += peso_recencia * recencia_norm
            breakdown["recencia"] = recencia_norm
            breakdown["recencia_weight"] = peso_recencia
        
        # Confiança: extrai do frontmatter (campo confianca ou score_duplicado)
        # Para notas de memória, pode haver confianca no frontmatter
        # Como não temos coluna confianca, usamos heurística baseada em status/tipo
        if peso_confianca > 0:
            confianca = 0.5  # default
            if status == "ativo":
                confianca = 0.8
            elif status == "rascunho":
                confianca = 0.4
            elif tipo == "facto":
                confianca = 0.9
            elif tipo == "decisao":
                confianca = 0.85
            elif tipo == "observacao":
                confianca = 0.6
            score_final += peso_confianca * confianca
            breakdown["confianca"] = confianca
            breakdown["confianca_weight"] = peso_confianca
        
        return score_final, breakdown

    def _empacotar_resultados(
        self,
        fundidos: List[Tuple[int, int, float, Dict[str, Any]]],
        k: int,
        budget_tokens: int,
        peso_recencia: float = 0.1,
        peso_confianca: float = 0.15,
        explicar: bool = False,
    ) -> List[Resultado]:
        """Converte para objetos Resultado, respeitando budget de tokens e aplicando ranking final."""
        # Primeiro calcula scores finais para todos os candidatos
        candidatos_com_score = []
        for tid, nid, score_rrf, origem in fundidos:
            score_final, breakdown = self._calcular_score_final(score_rrf, nid, peso_recencia, peso_confianca)
            candidatos_com_score.append((tid, nid, score_final, origem, breakdown))
        
        # Reordena por score final
        candidatos_com_score.sort(key=lambda x: x[2], reverse=True)
        
        resultados: List[Resultado] = []
        tokens_acumulados = 0

        for tid, nid, score_final, origem, breakdown in candidatos_com_score[:k]:
            row = self.indexador.con.execute(
                "SELECT nota_id, ordem, titulo_secao, texto, tokens FROM trechos WHERE id = ?",
                (tid,),
            ).fetchone()
            if not row:
                continue

            _, ordem, titulo_secao, texto, tokens = row

            # Nota info
            row_nota = self.indexador.con.execute(
                "SELECT caminho, titulo, tipo, status, entidade, modificado_ns FROM notas WHERE id = ?", (nid,)
            ).fetchone()
            if not row_nota:
                continue
            caminho, titulo, tipo, status, entidade, modificado_ns = row_nota

            # Verifica permissão final (defesa em profundidade)
            try:
                self.permissoes.verificar(caminho)
            except Exception:
                continue

            tokens_trecho = estimar_tokens(texto, self.chars_por_token)
            if tokens_acumulados + tokens_trecho > budget_tokens and resultados:
                break

            # Adiciona info de explainability se pedido
            origem_final = dict(origem)
            if explicar:
                origem_final["explicar"] = {
                    "lex_count": len([1 for o in origem if "lex" in o]),
                    "sem_count": len([1 for o in origem if "sem" in o]),
                    "score_breakdown": breakdown,
                    "nota_info": {
                        "tipo": tipo,
                        "status": status,
                        "entidade": entidade,
                        "modificado_ns": modificado_ns,
                    },
                }

            r = Resultado(
                nota_id=nid,
                nota_caminho=caminho,
                nota_titulo=titulo,
                trecho_id=tid,
                trecho_ordem=ordem,
                titulo_secao=titulo_secao or "",
                texto=texto,
                score=score_final,
                origem=origem_final,
                citacao=f"[[{caminho}]]",
                modo="hibrido" if ("lex" in origem and "sem" in origem) else ("lexical" if "lex" in origem else "semantica"),
            )
            resultados.append(r)
            tokens_acumulados += tokens_trecho

        return resultados

    def recall(
        self,
        consulta: str,
        *,
        k: int = 8,
        budget_tokens: int = 2000,
        tags: Optional[List[str]] = None,
        tipos: Optional[List[str]] = None,
        status: Optional[List[str]] = None,
        entidade: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        peso_recencia: float = 0.1,
        peso_confianca: float = 0.15,
        explicar: bool = False,
        adaptativo: bool = False,
    ) -> List[Resultado]:
        """Busca híbrida principal com filtros avançados.
        
        Args:
            consulta: Texto da consulta
            k: Número máximo de resultados
            budget_tokens: Orçamento de tokens para resultados
            tags: Filtrar por tags (todas devem estar presentes)
            tipos: Filtrar por tipo (facto, decisao, preferencia, experiencia, observacao)
            status: Filtrar por status (ativo, rascunho, arquivado)
            entidade: Filtrar por entidade (ex: "João", "Projeto Alpha")
            since: Data ISO (ex: "2026-01-01") - só notas modificadas depois
            until: Data ISO (ex: "2026-12-31") - só notas modificadas antes
            peso_recencia: Peso da recência no ranking final (0-1)
            peso_confianca: Peso da confiança no ranking final (0-1)
            explicar: Se True, inclui breakdown do score na origem
            adaptativo: Se True, usa pesos adaptativos baseados em feedback histórico
        """
        from datetime import datetime, timezone
        
        # Converte since/until strings para nanossegundos
        since_ns = None
        until_ns = None
        if since:
            try:
                dt = datetime.fromisoformat(since)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                since_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'since' inválida: {since}") from exc
        if until:
            try:
                dt = datetime.fromisoformat(until)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                until_ns = int(dt.timestamp() * 1_000_000_000)
            except ValueError as exc:
                raise ValueError(f"Data 'until' inválida: {until}") from exc
        
        ids_permitidos = self._ids_permitidos(
            tags=tags,
            tipos=tipos,
            status=status,
            entidade=entidade,
            since_ns=since_ns,
            until_ns=until_ns,
        )

        # Determina pesos RRF
        if adaptativo:
            from mnemo.memoria.adaptive import get_adaptive_weights
            adaptive = get_adaptive_weights()
            peso_lex, peso_sem = adaptive.get_weights(consulta, {})
            adaptive.record_result(consulta, peso_lex, peso_sem, 0)
        else:
            peso_lex, peso_sem = self.pesos_rrf

        # Busca lexical
        lex = self._bm25(consulta, ids_permitidos, self.candidatos_por_pesquisa)

        # Busca semântica
        sem = self._semantica(consulta, ids_permitidos, self.candidatos_por_pesquisa)

        # Fusão RRF
        # Fusão RRF com pesos adaptativos
        fundidos = self._rrf_fusion(lex, sem, peso_lex, peso_sem)

        # Diversidade
        fundidos = self._diversificar(fundidos)

        # Empacota resultados com ranking final
        resultados = self._empacotar_resultados(fundidos, k, budget_tokens, peso_recencia, peso_confianca, explicar)

        return resultados