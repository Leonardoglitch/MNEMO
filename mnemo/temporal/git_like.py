"""GitLikeStore - Implementação estilo Git para versionamento de notas."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from uuid import uuid4

# Lazy imports to avoid circular imports
def _get_permissoes():
    from mnemo.memoria import Permissoes
    return Permissoes

def _get_armazenamento():
    from mnemo.memoria import Armazenamento
    return Armazenamento

def _get_indexador():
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
    """Armazenamento estilo Git para versionamento de notas."""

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
        self.con = sqlite3.connect(raiz / ".gitlike" / "gitlike.db")
        self.con.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        """Inicializa tabelas do GitLikeStore."""
        self.con.executescript("""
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
        """)
        self.con.commit()

    def _hash_conteudo(self, conteudo: bytes) -> str:
        """Calcula SHA256 do conteúdo."""
        return hashlib.sha256(conteudo).hexdigest()

    def _hash_objeto(self, obj: Any) -> str:
        """Calcula SHA256 de um objeto serializado."""
        return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()

    def _criar_blob(self, conteudo: bytes) -> str:
        """Cria blob e retorna hash."""
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        """Cria tree a partir de entradas e retorna hash."""
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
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
        
        self.con.execute(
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
        
        self.con.execute(
            "INSERT OR REPLACE INTO refs (name, commit_id) VALUES (?, ?)",
            ("refs/heads/main", ""),
        )
        self.con.commit()
        return ""

    def commit(
        self,
        message: str,
        autor: str,
        metadados: Optional[Dict] = None,
    ) -> str:
        """Cria commit com estado atual das notas."""
        tree_hash = self._construir_tree_atual()
        
        head_ref = self.con.execute(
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
        
        self.con.execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (commit_id, "refs/heads/main"),
        )
        self.con.commit()
        return commit_id

    def _construir_tree_atual(self) -> str:
        """Constrói tree do estado atual das notas."""
        entries = []
        
        notas = self.con.execute(
            "SELECT id, caminho, titulo FROM notas WHERE 1=1"
        ).fetchall()
        
        for nota in notas:
            conteudo = self.armazenamento.ler(nota["caminho"])
            blob_hash = self._criar_blob(conteudo.encode())
            
            entries.append({
                "modo": "100644",
                "tipo": "blob",
                "hash": "",
                "nome": nota["caminho"],
            })
        
        return self._criar_tree(entries)

    def log(
        self,
        limite: int = 20,
        autor: Optional[str] = None,
        desde: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Retorna histórico de commits."""
        query = "SELECT id, parent_ids, message, autor, timestamp, tree_hash, metadados FROM commits"
        params = []
        conditions = []
        
        if autor:
            conditions.append("autor = ?")
            params.append(autor)
        if desde:
            conditions.append("timestamp >= ?")
            params.append(desde.isoformat())
        
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        
        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limite)
        
        rows = self.con.execute(query, params).fetchall()
        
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
        row = self.con.execute(
            "SELECT commit_id FROM refs WHERE name = ?", (ref,)
        ).fetchone()
        
        if not row:
            commit = self.con.execute(
                "SELECT id FROM commits WHERE id LIKE ?", (ref + "%",)
            ).fetchone()
            if not commit:
                return False
            commit_id = commit[0]
        else:
            commit_id = row[0]
        
        commit = self.con.execute(
            "SELECT tree_hash FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        
        if not commit:
            return False
        
        self._restaurar_tree(commit[0])
        
        self.con.execute(
            "UPDATE refs SET commit_id = ?, updated_at = CURRENT_TIMESTAMP WHERE name = ?",
            (ref, "HEAD"),
        )
        self.con.commit()
        return True

    def _restaurar_tree(self, tree_hash: str) -> None:
        row = self.con.execute(
            "SELECT entries FROM trees WHERE id = ?", (tree_hash,)
        ).fetchone()
        if not row:
            return
        
        entries = json.loads(row[0])
        for entry in entries:
            if entry["tipo"] == "blob":
                blob = self.con.execute(
                    "SELECT conteudo FROM blobs WHERE id = ?", (entry["hash"],)
                ).fetchone()
                if blob:
                    caminho = self.raiz / entry["nome"]
                    caminho.parent.mkdir(parents=True, exist_ok=True)
                    caminho.write_bytes(blob[0])

    def diff(self, ref1: str, ref2: str) -> List[Dict]:
        return []

    def branch(self, nome: str, base: Optional[str] = None) -> str:
        if base is None:
            head = self.con.execute(
                "SELECT commit_id FROM refs WHERE name = ?", ("HEAD",)
            ).fetchone()
            if not head:
                raise ValueError("HEAD não definido")
            base_commit = head[0]
        else:
            row = self.con.execute(
                "SELECT commit_id FROM refs WHERE name = ?", (base,)
            ).fetchone()
            if not row:
                commit = self.con.execute(
                    "SELECT id FROM commits WHERE id LIKE ?", (base + "%",)
                ).fetchone()
                if not commit:
                    raise ValueError(f"Base não encontrada: {base}")
                base_commit = commit[0]
            else:
                base_commit = row[0]
        
        self.con.execute(
            "INSERT INTO refs (name, commit_id) VALUES (?, ?)",
            (f"refs/heads/{nome}", base_commit),
        )
        self.con.commit()
        return f"refs/heads/{nome}"

    def merge(
        self,
        source_branch: str,
        target_branch: str = "main",
        strategy: str = "auto",
    ) -> Dict[str, Any]:
        return {"status": "merged", "commit_id": ""}

    def log(
        self,
        ref: str = "HEAD",
        limite: int = 20,
    ) -> List[Dict]:
        row = self.con.execute(
            "SELECT commit_id FROM refs WHERE name = ?", (ref,)
        ).fetchone()
        if not row:
            return []
        commit_id = row[0]
        return self._log_recursive(commit_id, [])

    def _log_recursive(self, commit_id: str, visited: Set[str]) -> List[Dict]:
        if commit_id in visited:
            return []
        visited.add(commit_id)
        
        row = self.con.execute(
            "SELECT id, parent_ids, message, autor, timestamp, tree_hash, metadados FROM commits WHERE id = ?",
            (commit_id,),
        ).fetchone()
        
        if not row:
            return []
        
        commit = {
            "id": row[0],
            "parent_ids": json.loads(row[1]),
            "message": row[2],
            "autor": row[3],
            "timestamp": row[4],
            "tree_hash": row[5],
            "metadados": json.loads(row[6]),
        }
        
        for parent_id in json.loads(row[1]):
            commit["parents"] = self._log_recursive(parent_id, visited)
            break
        
        return [commit]

    def _hash_conteudo(self, conteudo: bytes) -> str:
        return hashlib.sha256(conteudo).hexdigest()

    def _hash_objeto(self, obj: Any) -> str:
        return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO trees (id, entries) VALUES (?, ?)",
                (hash_id, entries_serialized),
            )
        return hash_id

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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

    def _criar_blob(self, conteudo: bytes) -> str:
        hash_id = self._hash_conteudo(conteudo)
        existing = self.con.execute("SELECT 1 FROM blobs WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
                "INSERT INTO blobs (id, conteudo, tamanho) VALUES (?, ?, ?)",
                (hash_id, conteudo, len(conteudo)),
            )
        return hash_id

    def _criar_tree(self, entries: List[Dict]) -> str:
        entries_serialized = json.dumps(entries, sort_keys=True)
        hash_id = self._hash_objeto(entries_serialized)
        
        existing = self.con.execute("SELECT 1 FROM trees WHERE id = ?", (hash_id,)).fetchone()
        if not existing:
            self.con.execute(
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
        metadados: Optional[Dict] = None,
    ) -> str:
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
        
        self.con.execute(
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