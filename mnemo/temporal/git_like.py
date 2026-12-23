"""GitLikeStore - Implementação estilo Git para versionamento de notas."""

from __future__ import annotations

import hashlib
import json
import re
import os
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from mnemo.permissoes import Permissoes
    from mnemo.armazenamento import Armazenamento
    from mnemo.indexador import Indexador

# Lazy imports to avoid circular imports at runtime
def _get_permissoes() -> Any:
    from mnemo.permissoes import Permissoes
    return Permissoes

def _get_armazenamento() -> Any:
    from mnemo.armazenamento import Armazenamento
    return Armazenamento

def _get_indexador() -> Any:
    from mnemo.indexador import Indexador
    return Indexador


@dataclass
class Blob:
    """Blob de conteúdo (arquivo)."""
    id: str                    # SHA256
    conteudo: bytes            # Conteúdo bruto
    tamanho: int


@dataclass
class TreeEntry:
    """Entrada em uma tree (arquivo ou diretório)."""
    modo: str                  # "100644" (file), "040000" (dir)
    tipo: str                  # "blob", "tree"
    hash: str                  # SHA256
    nome: str                  # nome do arquivo/diretório


@dataclass
class Tree:
    """Tree (diretório) - contém entradas."""
    id: str                    # SHA256
    entries: List["TreeEntry"] = field(default_factory=list)


@dataclass
class Commit:
    """Commit - snapshot do estado da memória."""
    id: str                    # SHA256
    parent_ids: List[str]      # Parents (merge = 2+ parents)
    message: str               # Commit message
    autor: str                 # user_id
    timestamp: datetime
    tree_hash: str             # Hash do tree (snapshot da base)
    metadados: Dict[str, Any] = field(default_factory=dict)  # branch, tags, etc.


@dataclass
class Ref:
    """Referência (branch, tag)."""
    nome: str                  # "refs/heads/main", "refs/tags/v1.0"
    commit_id: str             # Commit apontado
    updated_at: datetime


class GitLikeStore:
    """Armazenamento estilo Git para versionamento de notas.
    
    Usa thread-local connections com WAL mode para permitir leituras concorrentes.
    Cada thread obtém a sua própria conexão SQLite.
    """

    def __init__(
        self,
        raiz: Path,
        permissoes: Optional["Permissoes"] = None,
        armazenamento: Optional["Armazenamento"] = None,
        indexador: Optional["Indexador"] = None,
    ) -> None:
        self.raiz = raiz
        self.permissoes = permissoes or _get_permissoes()
        self.armazenamento = armazenamento or _get_armazenamento()
        self.indexador = indexador or _get_indexador()
        self.gitlike_dir = raiz / ".gitlike"
        self.gitlike_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.gitlike_dir / "gitlike.db"
        self._local = threading.local()
        self._all_connections: List[sqlite3.Connection] = []  # Track all connections for cleanup
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Retorna conexão thread-local, criando se necessário."""
        if not hasattr(self._local, 'con') or self._local.con is None:
            con = sqlite3.connect(self.db_path, check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA busy_timeout=5000")
            self._local.con = con
            self._all_connections.append(con)
        return self._local.con  # type: ignore[no-any-return]

    def _init_connection(self) -> sqlite3.Connection:
        """Cria conexão inicial para _init_db."""
        con = sqlite3.connect(self.db_path, check_same_thread=False)
        con.row_factory = sqlite3.Row
        self._all_connections.append(con)
        return con

    @property
    def con(self) -> sqlite3.Connection:
        """Propriedade de compatibilidade - retorna conexão thread-local."""
        return self._get_connection()

    def _init_db(self) -> None:
        """Inicializa tabelas do GitLikeStore."""
        con = self._init_connection()
        try:
            self._init_db_connection(con)
        finally:
            con.close()
            if con in self._all_connections:
                self._all_connections.remove(con)

    def _init_db_connection(self, con: sqlite3.Connection) -> None:
        """Cria/migra o esquema numa ligação temporária que o chamador fecha."""
        # WAL mode permite leituras concorrentes com escrita + busy_timeout evita locks longos
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=5000")  # 5s max wait for lock
        con.executescript("""
            CREATE TABLE IF NOT EXISTS blobs (
                id TEXT PRIMARY KEY,
                conteudo BLOB NOT NULL,
                tamanho INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trees (
                id TEXT PRIMARY KEY,
                entries TEXT NOT NULL  -- JSON array de TreeEntry
            );

            CREATE TABLE IF NOT EXISTS commits (
                id TEXT PRIMARY KEY,
                parent_ids TEXT NOT NULL,  -- JSON array
                message TEXT NOT NULL,
                autor TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                tree_hash TEXT NOT NULL,
                metadados TEXT DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS refs (
                name TEXT PRIMARY KEY,     -- "refs/heads/main", "refs/tags/v1.0"
                commit_id TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS notas_commits (
                nota_id TEXT NOT NULL,
                commit_id TEXT NOT NULL,
                versao INTEGER DEFAULT 1,
                PRIMARY KEY (nota_id, commit_id)
            );

            -- Estado do repositório: HEAD simbólico / branch ativa / detached.
            -- Invariantes:
            --   head.symbolic = '1' + head.ref = 'refs/heads/<nome>'  -> HEAD segue a branch
            --   head.symbolic = '0' + head.commit = '<hash>'          -> detached HEAD
            --   sem linhas                                            -> repositório sem commits
            CREATE TABLE IF NOT EXISTS repo_state (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_commits_autor ON commits(autor);
            CREATE INDEX IF NOT EXISTS idx_commits_timestamp ON commits(timestamp);
            CREATE INDEX IF NOT EXISTS idx_refs_commit ON refs(commit_id);

            -- Agentes especializados (F15)
            CREATE TABLE IF NOT EXISTS agentes_especializados (
                id TEXT PRIMARY KEY,              -- code_reviewer, research_assistant, etc.
                nome TEXT NOT NULL,
                descricao TEXT,
                capabilities JSON NOT NULL,       -- ["recall_code", "analyze_diff", ...]
                configuracao JSON DEFAULT '{}',   -- config específica do agente
                ativo BOOLEAN DEFAULT 1,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            -- Execuções de agentes especializados
            CREATE TABLE IF NOT EXISTS agente_especializado_execucoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agente_id TEXT NOT NULL REFERENCES agentes_especializados(id),
                task_id TEXT NOT NULL UNIQUE,     -- UUID da task
                input JSON NOT NULL,              -- Input da execução
                output JSON,                      -- Output/resultados
                findings JSON,                    -- Findings serializados
                metricas JSON,                    -- Métricas da execução
                status TEXT NOT NULL,             -- 'running', 'completed', 'failed', 'partial'
                erro TEXT,
                tempo_ms INTEGER,
                dry_run BOOLEAN DEFAULT 1,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                concluido_em TIMESTAMP
            );

            -- Findings de code review / security / etc.
            CREATE TABLE IF NOT EXISTS agente_findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                execucao_id INTEGER NOT NULL REFERENCES agente_especializado_execucoes(id),
                agente_id TEXT NOT NULL REFERENCES agentes_especializados(id),
                arquivo TEXT,
                linha_inicio INTEGER,
                linha_fim INTEGER,
                severidade TEXT,                  -- 'critical', 'high', 'medium', 'low', 'info'
                categoria TEXT,                   -- 'security', 'performance', 'style', 'bug', 'architecture'
                regra_id TEXT,                    -- ID da regra que disparou
                mensagem TEXT,
                sugestao TEXT,
                confianca REAL,
                codigo_trecho TEXT,
                status TEXT DEFAULT 'open',       -- 'open', 'fixed', 'wont_fix', 'false_positive'
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            -- Índices para agentes especializados
            CREATE INDEX IF NOT EXISTS idx_agente_execucoes_agente ON agente_especializado_execucoes(agente_id);
            CREATE INDEX IF NOT EXISTS idx_agente_execucoes_status ON agente_especializado_execucoes(status);
            CREATE INDEX IF NOT EXISTS idx_agente_execucoes_task ON agente_especializado_execucoes(task_id);
            CREATE INDEX IF NOT EXISTS idx_findings_execucao ON agente_findings(execucao_id);
            CREATE INDEX IF NOT EXISTS idx_findings_severidade ON agente_findings(severidade);
            CREATE INDEX IF NOT EXISTS idx_findings_categoria ON agente_findings(categoria);
            CREATE INDEX IF NOT EXISTS idx_findings_agente ON agente_findings(agente_id);
        """)
        con.commit()

        # Migração: bases antigas podem ter task_id duplicado (sem UNIQUE).
        # Remove duplicados mantendo a execução mais recente e cria índice único.
        con.execute("""
            DELETE FROM agente_especializado_execucoes
            WHERE id NOT IN (
                SELECT MAX(id) FROM agente_especializado_execucoes GROUP BY task_id
            )
        """)
        con.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_agente_execucoes_task_unique
            ON agente_especializado_execucoes(task_id)
        """)
        con.commit()

        # Migração: repositórios criados antes do repo_state têm refs mas sem HEAD
        # simbólico. Reconstroi o estado a partir de HEAD/main sem perder dados.
        head_legacy = con.execute(
            "SELECT commit_id FROM refs WHERE name = 'HEAD'"
        ).fetchone()
        if head_legacy and self._state_get("head.commit") is None:
            main_ref = con.execute(
                "SELECT commit_id FROM refs WHERE name = 'refs/heads/main'"
            ).fetchone()
            if main_ref and main_ref[0] == head_legacy[0]:
                self._set_head_branch("main", str(main_ref[0]))
            else:
                self._set_head_detached(str(head_legacy[0]))
            con.commit()

        # Seed initial agents if table is empty
        self._seed_agentes_especializados()

    def _hash_conteudo(self, conteudo: bytes) -> str:
        """Calcula SHA256 do conteúdo."""
        return hashlib.sha256(conteudo).hexdigest()

    def _hash_objeto(self, obj: Any) -> str:
        """Calcula SHA256 de um objeto serializado."""
        return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()

    def _criar_blob(self, conteudo: bytes) -> str:
        """Cria blob e retorna hash."""
        hash_id = self._hash_conteudo(conteudo)
        existing = self._get_connection().execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self._get_connection().execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict[str, Any]]) -> str:
        """Cria tree a partir de entradas e retorna hash."""
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self._get_connection().execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self._get_connection().execute(
                "INSERT INTO trees (id, entries) VALUES (?, ?)",
                (hash_id, entries_serialized),
            )
        return hash_id

    def _criar_commit(
        self,
        tree_hash: str,
        parent_ids: List[str],
        message: str,
        autor: str,
        metadados: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Cria commit e retorna hash."""
        commit_data = {
            "tree_hash": tree_hash,
            "parent_ids": parent_ids,
            "message": message,
            "autor": autor,
            "timestamp": datetime.now().isoformat(),
            "metadados": metadados or {},
        }
        commit_serialized = json.dumps(commit_data, sort_keys=True)
        commit_hash = self._hash_objeto(commit_data)
        
        self._get_connection().execute(
            """INSERT INTO commits (id, parent_ids, message, autor, timestamp, tree_hash, metadados)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                commit_hash,
                json.dumps([p for p in parent_ids]),
                message,
                autor,
                datetime.now().isoformat(),
                tree_hash,
                json.dumps(metadados or {}),
            ),
        )
        return commit_hash

    # ------------------------------------------------------------------
    # Estado de HEAD / branch ativa
    # ------------------------------------------------------------------

    def _state_get(self, key: str) -> Optional[str]:
        row = self._get_connection().execute(
            "SELECT value FROM repo_state WHERE key = ?", (key,)
        ).fetchone()
        return str(row[0]) if row else None

    def _state_set(self, key: str, value: str) -> None:
        self._get_connection().execute(
            "INSERT INTO repo_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def active_branch(self) -> Optional[str]:
        """Devolve o nome da branch ativa ('main', 'feature/x') ou None se detached."""
        symbolic = self._state_get("head.symbolic")
        if symbolic == "1":
            ref = self._state_get("head.ref")
            return ref[len("refs/heads/"):] if ref and ref.startswith("refs/heads/") else ref
        return None

    def head_state(self) -> Dict[str, Any]:
        """Devolve {'branch', 'commit', 'detached', 'initialized'}."""
        symbolic = self._state_get("head.symbolic")
        if symbolic == "1":
            ref = self._state_get("head.ref") or ""
            row = self._get_connection().execute(
                "SELECT commit_id FROM refs WHERE name = ?", (ref,)
            ).fetchone()
            commit = str(row[0]) if row else None
            return {
                "branch": ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref,
                "commit": commit,
                "detached": False,
                "initialized": commit is not None,
            }
        commit = self._state_get("head.commit")
        return {
            "branch": None,
            "commit": commit,
            "detached": bool(commit),
            "initialized": bool(commit),
        }

    def _set_head_branch(self, nome: str, commit_id: str) -> None:
        """HEAD passa a seguir a branch `nome` (refs/heads/<nome>)."""
        self._state_set("head.symbolic", "1")
        self._state_set("head.ref", f"refs/heads/{nome}")
        self._state_set("head.commit", commit_id)

    def _set_head_detached(self, commit_id: str) -> None:
        """HEAD passa a detached no commit dado."""
        self._state_set("head.symbolic", "0")
        self._state_set("head.ref", "")
        self._state_set("head.commit", commit_id)

    def _pais_do_commit(self, commit_id: str) -> List[str]:
        row = self._get_connection().execute(
            "SELECT parent_ids FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        return [str(x) for x in json.loads(row[0])] if row else []

    def resolve_ref(self, ref: str) -> Optional[str]:
        """Resolve refs simples e sufixos ancestrais como HEAD~1 ou HEAD^2."""
        if not ref:
            return None
        direto = self._resolve_ref_simples(ref)
        if direto is not None:
            return direto
        match = re.fullmatch(r"(.+?)((?:[~^]\d*)+)", ref)
        if not match:
            return None
        atual = self._resolve_ref_simples(match.group(1))
        for operador, numero in re.findall(r"([~^])(\d*)", match.group(2)):
            if atual is None:
                return None
            pais = self._pais_do_commit(atual)
            if operador == "~":
                for _ in range(int(numero) if numero else 1):
                    if not pais:
                        return None
                    atual = pais[0]
                    pais = self._pais_do_commit(atual)
            else:
                indice = int(numero) if numero else 1
                if indice == 0:
                    continue
                if indice > len(pais):
                    return None
                atual = pais[indice - 1]
        return atual

    def _resolve_ref_simples(self, ref: str) -> Optional[str]:
        """Resolve branch, ref completa ou hash (com prefixo não ambíguo) para commit."""
        if not ref:
            return None
        # HEAD primeiro
        if ref == "HEAD":
            return self._state_get("head.commit") or self._get_latest_commit_id()
        candidatos = [ref]
        if not ref.startswith("refs/"):
            candidatos.append(f"refs/heads/{ref}")
        for nome in candidatos:
            row = self._get_connection().execute(
                "SELECT commit_id FROM refs WHERE name = ?", (nome,)
            ).fetchone()
            if row:
                return str(row[0])
        # Hash exato
        row = self._get_connection().execute(
            "SELECT id FROM commits WHERE id = ?", (ref,)
        ).fetchone()
        if row:
            return str(row[0])
        # Prefixo de hash apenas se não ambíguo
        rows = self._get_connection().execute(
            "SELECT id FROM commits WHERE id LIKE ?", (ref + "%",)
        ).fetchall()
        if len(rows) == 1:
            return str(rows[0][0])
        return None

    def init(self) -> str:
        """Inicializa repositório com commit inicial do estado atual das notas.

        Se o repositório já estiver inicializado (já existe HEAD), não faz nada
        e devolve o commit actual.
        """
        # Verifica se já existe HEAD
        head_atual = self._state_get("head.commit")
        if head_atual:
            # Repositório já inicializado: não faz nada
            return head_atual

        tree_hash = self._construir_tree_atual()

        commit_id = self._criar_commit(
            tree_hash=tree_hash,
            parent_ids=[],
            message="Initial commit",
            autor="system",
            metadados={"branch": "main"},
        )
        
        self._get_connection().execute(
            "INSERT OR REPLACE INTO refs (name, commit_id) VALUES (?, ?)",
            ("refs/heads/main", commit_id),
        )
        self._get_connection().execute(
            "INSERT OR REPLACE INTO refs (name, commit_id) VALUES (?, ?)",
            ("HEAD", commit_id),
        )
        self._set_head_branch("main", commit_id)
        self._get_connection().commit()
        return commit_id

    def commit(
        self,
        message: str,
        autor: str,
        metadados: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Cria commit com estado atual das notas na branch ativa (ou detached)."""
        tree_hash = self._construir_tree_atual()

        estado = self.head_state()
        parent_ids = [estado["commit"]] if estado["commit"] else []
        branch = estado["branch"]
        meta = dict(metadados or {})
        if branch and "branch" not in meta:
            meta["branch"] = branch

        commit_id = self._criar_commit(
            tree_hash=tree_hash,
            parent_ids=parent_ids,
            message=message,
            autor=autor,
            metadados=meta,
        )

        if branch:
            # Atualiza APENAS a branch ativa — nunca outra branch.
            self._get_connection().execute(
                "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
                (commit_id, f"refs/heads/{branch}"),
            )
            self._set_head_branch(branch, commit_id)
        else:
            # Detached HEAD: atualiza apenas o estado detached.
            self._set_head_detached(commit_id)

        self._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, "HEAD"),
        )
        self._get_connection().commit()
        return commit_id

    def _construir_tree_atual(self) -> str:
        """Constrói tree do estado atual das notas do filesystem."""
        entries: List[Dict[str, Any]] = []
        
        # Ler arquivos do diretório de notas no filesystem
        notas_dir = self.raiz / "notas"
        if notas_dir.exists():
            for arquivo in notas_dir.rglob("*.md"):
                if arquivo.is_file():
                    # Rejeitar symlinks no snapshot (incluindo quebrados).
                    if arquivo.is_symlink():
                        raise ValueError(
                            f"Symlink não permitido no snapshot: {arquivo}"
                        )
                    caminho_relativo = arquivo.relative_to(self.raiz)
                    try:
                        # O snapshot reflete exatamente os bytes do working tree.
                        #_usar armazenamento.ler() normalizaria frontmatter e
                        # tornaria o checkout incapaz de comparar versões.
                        conteudo = arquivo.read_bytes()
                    except Exception as exc:
                        # Um ficheiro ilegível invalida o snapshot: nunca criar
                        # um commit incompleto.
                        raise ValueError(
                            f"Não é possível ler '{arquivo}' para o snapshot: {exc}"
                        ) from exc
                    blob_hash = self._criar_blob(conteudo)

                    entries.append({
                        "modo": "100644",
                        "tipo": "blob",
                        "hash": blob_hash,
                        "nome": str(caminho_relativo).replace("\\", "/"),
                    })
        
        return self._criar_tree(entries)

    def _get_latest_commit_id(self) -> Optional[str]:
        """Retorna o ID do commit mais recente (HEAD)."""
        row = self._get_connection().execute(
            "SELECT commit_id FROM refs WHERE name = ?", ("HEAD",)
        ).fetchone()
        if not row:
            row = self._get_connection().execute(
                "SELECT commit_id FROM refs WHERE name = ?", ("refs/heads/main",)
            ).fetchone()
        return row[0] if row else None

    def get_head_commit(self) -> Optional[str]:
        """Alias para _get_latest_commit_id."""
        return self._get_latest_commit_id()

    def log(
        self,
        limite: int = 20,
        autor: Optional[str] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        # Aliases em português para compatibilidade
        desde: Optional[datetime] = None,
        ate: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Retorna histórico de commits.
        
        Args:
            limite: Número máximo de commits a retornar
            autor: Filtrar por autor
            since/desde: Data inicial (ISO format)
            until/ate: Data final (ISO format)
        """
        # Suporta tanto since/until (inglês) quanto desde/ate (português)
        data_inicio = since or desde
        data_fim = until or ate
        
        query = "SELECT id, parent_ids, message, autor, timestamp, tree_hash, metadados FROM commits"
        params: List[Any] = []
        conditions: List[str] = []
        
        if autor:
            conditions.append("autor = ?")
            params.append(autor)
        if data_inicio:
            conditions.append("timestamp >= ?")
            params.append(data_inicio.isoformat())
        if data_fim:
            conditions.append("timestamp <= ?")
            params.append(data_fim.isoformat())
        
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        
        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limite)
        
        rows = self._get_connection().execute(query, params).fetchall()
        
        return [
            {
                "id": row[0],
                "parent_ids": json.loads(row[1]),
                "message": row[2],
                "autor": row[3],
                "timestamp": row[4],
                "tree_hash": row[5],
                "metadados": json.loads(row[6]),
            }
            for row in rows
        ]

    def checkout(self, ref: str, force: bool = False) -> bool:
        """Faz checkout para branch ou commit (detached HEAD).

        - `main`/`feature` são normalizados para refs/heads/<nome>;
        - refs completas (`refs/heads/main`, `refs/tags/...`) são usadas tal qual;
        - hashes (com prefixo não ambíguo) entram em detached HEAD;
        - referências inválidas são rejeitadas.
        """
        commit_id = self.resolve_ref(ref)
        if commit_id is None:
            return False

        # É branch apenas se existir ref refs/heads/<nome> apontando para o commit.
        nomes = [ref] if ref.startswith("refs/") else [f"refs/heads/{ref}", ref]
        branch_ref = next(
            (n for n in nomes if n.startswith("refs/heads/") and
             self._get_connection().execute(
                 "SELECT 1 FROM refs WHERE name = ? AND commit_id = ?", (n, commit_id)
             ).fetchone()),
            None,
        )

        # Verifica alterações locais antes de sobrescrever o working tree.
        # O working tree está limpo se corresponder ao HEAD ATUAL (não ao destino).
        head_atual = self._state_get("head.commit") or self._get_latest_commit_id()
        if not force and head_atual and not self._working_tree_clean(head_atual):
            raise ValueError(
                "Checkout recusado: existem alterações locais não guardadas. "
                "Use force=True para as descartar."
            )

        self._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, "HEAD"),
        )
        if branch_ref:
            self._set_head_branch(branch_ref[len("refs/heads/"):], commit_id)
        else:
            self._set_head_detached(commit_id)
        self._get_connection().commit()

        self._restaurar_tree(commit_id, head_atual)
        return True

    def _working_tree_clean(self, commit_id: str) -> bool:
        """True se o working tree dos ficheiros versionados corresponde ao snapshot."""
        snapshot = self._snapshot_files(commit_id)
        for nome, conteudo in snapshot.items():
            destino = self.raiz / nome
            if not destino.is_file() or destino.read_bytes() != conteudo:
                return False
        # Ficheiros versionados no disco mas ausentes do snapshot também são alteração.
        notas_dir = self.raiz / "notas"
        if notas_dir.exists():
            versionados_no_disco = {
                str(p.relative_to(self.raiz)).replace("\\", "/")
                for p in notas_dir.rglob("*.md") if p.is_file()
            }
            if versionados_no_disco - set(snapshot):
                return False
        return True

    def _snapshot_files(self, commit_id: str) -> Dict[str, bytes]:
        """Mapa caminho -> conteúdo dos blobs de um commit."""
        row = self._get_connection().execute(
            "SELECT tree_hash FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        if not row:
            return {}
        entries = self._get_connection().execute(
            "SELECT entries FROM trees WHERE id = ?", (row[0],)
        ).fetchone()
        if not entries:
            return {}
        resultado: Dict[str, bytes] = {}
        for entry in json.loads(entries[0]):
            if entry.get("tipo") != "blob":
                continue
            nome = str(entry.get("nome", "")).replace("\\", "/")
            if not nome or nome.startswith("/") or ".." in Path(nome).parts:
                continue  # proteção contra path traversal
            blob = self._get_connection().execute(
                "SELECT conteudo FROM blobs WHERE id = ?", (entry["hash"],)
            ).fetchone()
            if blob:
                resultado[nome] = bytes(blob[0])
        return resultado

    def _restaurar_tree(self, commit_id: str, current_head_id: Optional[str] = None) -> None:
        """Restaura EXATAMENTE o snapshot de um commit para os ficheiros versionados.

        Cria, modifica e remove ficheiros controlados pelo MNEMO. Nunca apaga
        ficheiros não versionados. Protege contra path traversal e symlinks.

        Args:
            commit_id: Commit alvo para restaurar.
            current_head_id: Commit HEAD atual (opcional). Se fornecido, apenas
                ficheiros versionados no HEAD atual serão removidos se não existirem
                no snapshot alvo. Ficheiros não versionados são preservados.
        """
        snapshot = self._snapshot_files(commit_id)
        raiz = self.raiz.resolve()

        # Obtém o snapshot do HEAD atual para saber quais ficheiros são versionados.
        current_snapshot = {}
        if current_head_id:
            current_snapshot = self._snapshot_files(current_head_id)

        # Remove ficheiros versionados no disco que não existem no snapshot alvo.
        # Apenas remove ficheiros que já eram versionados (existiam no HEAD atual).
        notas_dir = self.raiz / "notas"
        if notas_dir.exists():
            for arquivo in notas_dir.rglob("*.md"):
                if not arquivo.is_file():
                    continue
                rel = str(arquivo.relative_to(self.raiz)).replace("\\", "/")
                # Só remove se era versionado no HEAD atual E não existe no snapshot alvo.
                if rel in current_snapshot and rel not in snapshot:
                    destino = arquivo.resolve()
                    if raiz not in destino.parents:
                        raise ValueError(f"Caminho fora do vault: {arquivo}")
                    if arquivo.is_symlink():
                        raise ValueError(f"Symlink não pode ser restaurado: {arquivo}")
                    arquivo.unlink()

        # Cria/modifica os ficheiros do snapshot.
        for nome, conteudo in snapshot.items():
            destino = (self.raiz / nome)
            alvo_resolvido = destino.parent.resolve() / destino.name
            if raiz not in alvo_resolvido.parents:
                raise ValueError(f"Caminho fora do vault: {nome}")
            if destino.exists() and destino.is_symlink():
                raise ValueError(f"Symlink não pode ser restaurado: {nome}")
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(conteudo)

    def read_file(self, ref: str, caminho: str) -> Optional[bytes]:
        """Lê o conteúdo de um ficheiro numa ref, sem restaurar para disco.

        Resolve ref -> commit -> tree -> blob. Devolve None se a ref ou o
        ficheiro não existirem nessa versão.
        """
        commit_id = self.resolve_ref(ref)
        if commit_id is None:
            return None

        tree = self._get_connection().execute(
            "SELECT tree_hash FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        if not tree:
            return None

        entries = self._get_connection().execute(
            "SELECT entries FROM trees WHERE id = ?", (tree[0],)
        ).fetchone()
        if not entries:
            return None

        for entry in json.loads(entries[0]):
            if entry.get("nome") == caminho and entry.get("tipo") == "blob":
                blob = self._get_connection().execute(
                    "SELECT conteudo FROM blobs WHERE id = ?", (entry["hash"],)
                ).fetchone()
                return bytes(blob[0]) if blob else None
        return None

    def diff(self, ref1: str, ref2: str) -> List[Dict[str, Any]]:
        """Compara duas refs e devolve alterações reais entre as suas Trees.

        Contrato: lista de {'path', 'status', 'patch', 'conteudo_antigo',
        'conteudo_novo'}. status ∈ {'added', 'deleted', 'modified'}.
        Ficheiros sem alterações não aparecem. Conteúdo binário é assinalado
        com patch=None.
        """
        import difflib

        c1 = self.resolve_ref(ref1)
        c2 = self.resolve_ref(ref2)
        if c1 is None or c2 is None:
            raise ValueError(f"Ref inválida: {ref1 if c1 is None else ref2}")

        mapa1 = self._snapshot_files(c1)
        mapa2 = self._snapshot_files(c2)
        resultados: List[Dict[str, Any]] = []

        for path in sorted(set(mapa1) | set(mapa2)):
            antigo = mapa1.get(path)
            novo = mapa2.get(path)
            if antigo == novo:
                continue

            if antigo is None:
                status = "added"
            elif novo is None:
                status = "deleted"
            else:
                status = "modified"

            patch: Optional[str]
            try:
                texto_antigo = antigo.decode("utf-8") if antigo is not None else ""
                texto_novo = novo.decode("utf-8") if novo is not None else ""
            except UnicodeDecodeError:
                patch = None  # binário
            else:
                patch = "".join(difflib.unified_diff(
                    texto_antigo.splitlines(keepends=True),
                    texto_novo.splitlines(keepends=True),
                    fromfile=f"a/{path}",
                    tofile=f"b/{path}",
                ))

            resultados.append({
                "path": path,
                "status": status,
                "patch": patch,
                "conteudo_antigo": antigo.decode("utf-8", errors="replace") if antigo is not None else None,
                "conteudo_novo": novo.decode("utf-8", errors="replace") if novo is not None else None,
            })

        return resultados

    def branch(self, nome: str, base: Optional[str] = None) -> str:
        if base is None:
            # Try HEAD first, then fall back to main
            head = self._get_connection().execute(
                "SELECT commit_id FROM refs WHERE name = ?", ("HEAD",)
            ).fetchone()
            if not head:
                head = self._get_connection().execute(
                    "SELECT commit_id FROM refs WHERE name = ?", ("refs/heads/main",)
                ).fetchone()
            if not head:
                raise ValueError("HEAD não definido")
            base_commit = head[0]
        else:
            # Normaliza o nome da base (ex: "main" -> "refs/heads/main")
            base_ref = base if base.startswith("refs/") else f"refs/heads/{base}"
            row = self._get_connection().execute(
                "SELECT commit_id FROM refs WHERE name = ?", (base_ref,)
            ).fetchone()
            if not row:
                commit = self._get_connection().execute(
                    "SELECT id FROM commits WHERE id LIKE ?", (base + "%",)
                ).fetchone()
                if not commit:
                    raise ValueError(f"Base não encontrada: {base}")
                base_commit = commit[0]
            else:
                base_commit = row[0]
        
        self._get_connection().execute(
            "INSERT INTO refs (name, commit_id) VALUES (?, ?)",
            (f"refs/heads/{nome}", base_commit),
        )
        self._get_connection().commit()
        return f"refs/heads/{nome}"

    # ------------------------------------------------------------------
    # Merge real (三 vias)
    # ------------------------------------------------------------------

    def _commit_parents(self, commit_id: str) -> List[str]:
        row = self._get_connection().execute(
            "SELECT parent_ids FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        return list(json.loads(row[0])) if row else []

    def _ancestral_comum(self, a: str, b: str) -> Optional[str]:
        """Último ancestral comum por travessia BFS dos pais."""
        visitados_a: Set[str] = set()
        fila_a = [a]
        while fila_a:
            atual = fila_a.pop(0)
            if atual in visitados_a:
                continue
            visitados_a.add(atual)
            fila_a.extend(self._commit_parents(atual))

        visitados_b: Set[str] = set()
        fila_b = [b]
        while fila_b:
            atual = fila_b.pop(0)
            if atual in visitados_b:
                continue
            visitados_b.add(atual)
            if atual in visitados_a:
                return atual  # primeiro encontrado from b = mais recente
            fila_b.extend(self._commit_parents(atual))
        return None

    def three_way_merge_files(
        self, base: str, ours: str, theirs: str
    ) -> Tuple[bool, Dict[str, bytes], List[Dict[str, Any]]]:
        """Merge de três vias sobre mapas caminho->bytes.

        Devolve (sucesso, resultado, conflitos). O resultado inclui entradas
        'added', 'deleted' e 'modified'. Conflitos incluem base/ours/theirs.
        """
        base_m, ours_m, theirs_m = (
            self._snapshot_files(base), self._snapshot_files(ours), self._snapshot_files(theirs)
        )
        resultado = dict(ours_m)
        conflitos: List[Dict[str, Any]] = []

        for path in sorted(set(ours_m) | set(theirs_m) | set(base_m)):
            b, o, t = base_m.get(path), ours_m.get(path), theirs_m.get(path)
            if o == t:
                continue  # iguais ou ambos ausentes
            if o == b:
                # Só theirs mudou (ou adicionou)
                if t is None:
                    resultado.pop(path, None)
                else:
                    resultado[path] = t
            elif t == b:
                # Só ours mudou — mantém ours (já em resultado)
                if o is None:
                    resultado.pop(path, None)
            else:
                # Ambos mudaram de forma diferente
                if o is not None and t is not None and o == t:
                    continue
                conflitos.append({
                    "path": path,
                    "tipo": "conteudo",
                    "base": b.decode("utf-8", errors="replace") if b is not None else None,
                    "ours": o.decode("utf-8", errors="replace") if o is not None else None,
                    "theirs": t.decode("utf-8", errors="replace") if t is not None else None,
                })

        return (not conflitos), resultado, conflitos

    def _gravar_snapshot(self, arquivos: Dict[str, bytes]) -> str:
        """Cria blobs/tree a partir de um mapa caminho->bytes."""
        entries = []
        for nome, conteudo in sorted(arquivos.items()):
            entries.append({
                "modo": "100644",
                "tipo": "blob",
                "hash": self._criar_blob(conteudo),
                "nome": nome,
            })
        return self._criar_tree(entries)

    def merge(
        self,
        source_branch: str,
        target_branch: str = "main",
        strategy: str = "auto",
    ) -> Dict[str, Any]:
        """Merge real de source em target, com deteção de conflitos."""
        src = self.resolve_ref(source_branch)
        tgt = self.resolve_ref(target_branch)
        if src is None:
            raise ValueError(f"Branch de origem inválida: {source_branch}")
        if tgt is None:
            raise ValueError(f"Branch de destino inválida: {target_branch}")

        if src == tgt:
            return {"status": "up_to_date", "commit_id": tgt, "conflitos": []}

        base = self._ancestral_comum(src, tgt)
        if base is None:
            raise ValueError("Sem ancestral comum entre as branches")

        # Valida estratégia
        valid_strategies = {"auto", "ff", "fast_forward", "no_ff"}
        if strategy not in valid_strategies:
            raise ValueError(
                f"Estratégia inválida: '{strategy}'. "
                f"Suportadas: {', '.join(valid_strategies)}"
            )

        # Fast-forward: a origem descende diretamente do destino.
        if base == tgt and strategy in {"auto", "ff", "fast_forward"}:
            self._get_connection().execute(
                "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
                (src, f"refs/heads/{target_branch}"),
            )
            self._set_head_branch(target_branch, src)
            self._get_connection().commit()
            self._restaurar_tree(src, tgt)
            return {"status": "merged_ff", "commit_id": src, "conflitos": []}

        # Verifica se source já está integrado em target (up_to_date)
        if base == src:
            return {"status": "up_to_date", "commit_id": tgt, "conflitos": []}

        sucesso, arquivos, conflitos = self.three_way_merge_files(base, tgt, src)
        if not sucesso:
            return {
                "status": "conflict",
                "commit_id": None,
                "conflitos": conflitos,
                "mensagem": "Conflitos não resolvidos; nenhum commit de merge criado",
            }

        tree_hash = self._gravar_snapshot(arquivos)
        commit_id = self._criar_commit(
            tree_hash=tree_hash,
            parent_ids=[tgt, src],
            message=f"Merge {source_branch} into {target_branch}",
            autor="merge",
            metadados={"branch": target_branch, "merge": True},
        )
        self._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, f"refs/heads/{target_branch}"),
        )
        self._set_head_branch(target_branch, commit_id)
        self._get_connection().commit()
        self._restaurar_tree(commit_id, tgt)
        return {
            "status": "merged",
            "commit_id": commit_id,
            "conflitos": [],
            "pais": [tgt, src],
        }

    def close(self) -> None:
        """Fecha todas as conexões rastreadas."""
        for con in self._all_connections:
            try:
                con.close()
            except Exception:
                pass
        self._all_connections.clear()
        # Also close thread-local if exists
        if hasattr(self._local, 'con') and self._local.con:
            self._local.con = None

    def _seed_agentes_especializados(self) -> None:
        """Insere agentes especializados padrão se a tabela estiver vazia."""
        count = self._get_connection().execute("SELECT COUNT(*) FROM agentes_especializados").fetchone()[0]
        if count > 0:
            return
        
        agentes_default = [
            {
                "id": "code_reviewer",
                "nome": "Code Reviewer",
                "descricao": "Revisão automática de código: estilo, bugs, segurança, performance",
                "capabilities": json.dumps([
                    "recall_code", "analyze_diff_semantic", "check_style",
                    "find_bugs", "check_security", "suggest_improvements",
                    "generate_review_report"
                ]),
            },
            {
                "id": "research_assistant",
                "nome": "Research Assistant",
                "descricao": "Pesquisa profunda: coleta, sintetiza, cita fontes",
                "capabilities": json.dumps([
                    "recall_entities", "recall_code", "web_search",
                    "synthesize_findings", "fact_check", "generate_report",
                    "track_sources"
                ]),
            },
            {
                "id": "architect",
                "nome": "Architect",
                "descricao": "Design de sistemas: ADRs, diagramas, trade-offs",
                "capabilities": json.dumps([
                    "recall_code", "recall_temporal", "analyze_architecture",
                    "generate_adr", "analyze_tradeoffs", "suggest_patterns",
                    "diagram_architecture", "review_design"
                ]),
            },
            {
                "id": "doc_writer",
                "nome": "Doc Writer",
                "descricao": "Documentação técnica: API docs, guias, changelogs",
                "capabilities": json.dumps([
                    "recall_code", "generate_embeddings", "generate_api_docs",
                    "write_guide", "update_changelog", "lint_documentation",
                    "translate_docs", "extract_examples"
                ]),
            },
            {
                "id": "security_analyst",
                "nome": "Security Analyst",
                "descricao": "Análise de segurança: vulns, secrets, compliance",
                "capabilities": json.dumps([
                    "recall_code", "scan_secrets", "check_dependencies",
                    "analyze_auth", "check_compliance", "generate_threat_model",
                    "penetration_test_hints"
                ]),
            },
            {
                "id": "perf_profiler",
                "nome": "Perf Profiler",
                "descricao": "Análise de performance: bottlenecks, otimizações",
                "capabilities": json.dumps([
                    "recall_code", "analyze_profile", "find_bottlenecks",
                    "suggest_optimizations", "benchmark_comparison",
                    "memory_analysis"
                ]),
            },
            {
                "id": "test_generator",
                "nome": "Test Generator",
                "descricao": "Geração de testes: unit, integration, property-based, mutation",
                "capabilities": json.dumps([
                    "recall_code", "analyze_code_for_tests", "generate_unit_tests",
                    "generate_integration_tests", "generate_property_tests",
                    "find_coverage_gaps", "mutate_tests"
                ]),
            },
            {
                "id": "refactor",
                "nome": "Refactor",
                "descricao": "Refatoração segura: extract, inline, move, rename",
                "capabilities": json.dumps([
                    "recall_code", "analyze_coupling", "plan_refactor",
                    "execute_refactor", "verify_tests_pass", "suggest_modularization"
                ]),
            },
        ]
        
        for agente in agentes_default:
            self._get_connection().execute(
                """INSERT INTO agentes_especializados 
                   (id, nome, descricao, capabilities, ativo) 
                   VALUES (?, ?, ?, ?, 1)""",
                (agente["id"], agente["nome"], agente["descricao"], agente["capabilities"]),
            )
        self._get_connection().commit()

    def __enter__(self) -> "GitLikeStore":
        return self

    def __exit__(
        self,
        exc_type: Optional[type],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> None:
        self.close()
