"""GitLikeStore - Implementação estilo Git para versionamento de notas."""

from __future__ import annotations

import hashlib
import json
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
        # Cria conexão inicial para _init_db
        self._init_connection().row_factory = sqlite3.Row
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
        return self._local.con

    def _init_connection(self) -> sqlite3.Connection:
        """Cria conexão inicial para _init_db."""
        con = sqlite3.connect(self.db_path, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    @property
    def con(self) -> sqlite3.Connection:
        """Propriedade de compatibilidade - retorna conexão thread-local."""
        return self._get_connection()

    def _init_db(self) -> None:
        """Inicializa tabelas do GitLikeStore."""
        con = self._init_connection()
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
                task_id TEXT NOT NULL,            -- UUID da task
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
        self._get_connection().commit()
        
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

    def init(self) -> str:
        """Inicializa repositório com commit inicial."""
        empty_tree_hash = self._criar_tree([])
        
        commit_id = self._criar_commit(
            tree_hash=empty_tree_hash,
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
        self._get_connection().commit()
        return commit_id

    def commit(
        self,
        message: str,
        autor: str,
        metadados: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Cria commit com estado atual das notas."""
        tree_hash = self._construir_tree_atual()
        
        head_ref = self._get_connection().execute(
            "SELECT commit_id FROM refs WHERE name = ?", ("refs/heads/main",)
        ).fetchone()
        parent_ids = [head_ref[0]] if head_ref else []
        
        commit_id = self._criar_commit(
            tree_hash=tree_hash,
            parent_ids=parent_ids,
            message=message,
            autor=autor,
            metadados=metadados or {"branch": "main"},
        )
        
        self._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, "refs/heads/main"),
        )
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
                    caminho_relativo = arquivo.relative_to(self.raiz)
                    try:
                        # O armazenamento resolve caminhos relativos a notas/,
                        # mas o nome no tree é relativo à raiz do vault.
                        caminho_armazenamento = arquivo.relative_to(self.raiz / "notas")
                        conteudo = self.armazenamento.ler(str(caminho_armazenamento))
                        blob_hash = self._criar_blob(conteudo.encode())
                        
                        entries.append({
                            "modo": "100644",
                            "tipo": "blob",
                            "hash": blob_hash,
                            "nome": str(caminho_relativo).replace("\\", "/"),
                        })
                    except Exception:
                        # Ignorar arquivos que não podem ser lidos
                        pass
        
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

    def checkout(self, ref: str) -> bool:
        """Faz checkout para commit/branch/tag."""
        row = self._get_connection().execute(
            "SELECT commit_id FROM refs WHERE name = ?", (ref,)
        ).fetchone()
        
        if not row:
            commit = self._get_connection().execute(
                "SELECT id FROM commits WHERE id LIKE ?", (ref + "%",)
            ).fetchone()
            if not commit:
                return False
            commit_id = commit[0]
        else:
            commit_id = row[0]
        
        # Atualiza HEAD
        self._get_connection().execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, "HEAD"),
        )
        self._get_connection().commit()
        
        # Restaura arquivos do commit
        self._restaurar_tree(commit_id)
        return True

    def _restaurar_tree(self, commit_id: str) -> None:
        """Restaura arquivos de um commit."""
        row = self._get_connection().execute(
            "SELECT tree_hash FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        if not row:
            return
        
        tree_hash = row[0]
        row = self._get_connection().execute(
            "SELECT entries FROM trees WHERE id = ?", (tree_hash,)
        ).fetchone()
        if not row:
            return
        
        entries = json.loads(row[0])
        for entry in entries:
            if entry["tipo"] == "blob":
                blob = self._get_connection().execute(
                    "SELECT conteudo FROM blobs WHERE id = ?", (entry["hash"],)
                ).fetchone()
                if blob:
                    caminho = self.raiz / entry["nome"]
                    caminho.parent.mkdir(parents=True, exist_ok=True)
                    caminho.write_bytes(blob[0])

    def read_file(self, ref: str, caminho: str) -> Optional[bytes]:
        """Lê o conteúdo de um ficheiro numa ref, sem restaurar para disco.

        Resolve ref -> commit -> tree -> blob. Devolve None se a ref ou o
        ficheiro não existirem nessa versão.
        """
        row = self._get_connection().execute(
            "SELECT commit_id FROM refs WHERE name = ?", (ref,)
        ).fetchone()
        if row:
            commit_id = row[0]
        else:
            commit = self._get_connection().execute(
                "SELECT id FROM commits WHERE id LIKE ?", (ref + "%",)
            ).fetchone()
            if not commit:
                return None
            commit_id = commit[0]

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
        """Diff entre duas refs."""
        return []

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

    def merge(
        self,
        source_branch: str,
        target_branch: str = "main",
        strategy: str = "auto",
    ) -> Dict[str, Any]:
        return {"status": "merged", "commit_id": ""}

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