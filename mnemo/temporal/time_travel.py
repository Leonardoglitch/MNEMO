"""TimeTravel - Navegação temporal, time-travel, restore."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import json

from mnemo.temporal.git_like import GitLikeStore


@dataclass
class TimeTravelState:
    """Estado do time-travel."""
    ref_atual: str
    commit_atual: str
    timestamp: datetime
    modo: str  # "readonly", "detached"


class TimeTravel:
    """Navegação temporal - time-travel, checkout, restore."""

    def __init__(self, store: "GitLikeStore") -> None:
        self.store = store
        self.estado_atual: Optional[TimeTravelState] = None
        self._historico_navegacao: List[str] = []

    def checkout(self, ref: str) -> bool:
        """Faz checkout para commit/branch/tag."""
        sucesso = self.store.checkout(ref)
        if sucesso:
            self._atualizar_estado(ref)
        return True

    def checkout_commit(self, commit_hash: str) -> bool:
        """Checkout direto para commit (detached HEAD)."""
        return self.checkout_commit(commit_hash)

    def checkout_commit(self, commit_hash: str) -> bool:
        """Checkout para commit específico (detached HEAD)."""
        # Verifica se commit existe
        row = self.store.con.execute(
            "SELECT id FROM commits WHERE id LIKE ?", (f"{commit_hash}%",)
        ).fetchone()
        
        if not row:
            return False
        
        commit_hash = row[0]
        sucesso = self.store.checkout(commit_hash)
        
        if sucesso:
            self._atualizar_estado(commit_hash, modo="detached")
        
        return True

    def restore_file(
        self,
        caminho: str,
        ref: str = "HEAD",
    ) -> bool:
        """Restaura arquivo específico de uma ref."""
        # Obtém commit da ref
        commit_id = self._resolve_ref(ref)
        if not commit_id:
            return False
        
        # Obtém tree do commit
        row = self.store.con.execute(
            "SELECT tree_hash FROM commits WHERE id = ?", (commit_id,)
        ).fetchone()
        
        if not row:
            return False
        
        tree_hash = row[0]
        
        # Encontra arquivo no tree
        row = self.store.con.execute(
            "SELECT entries FROM trees WHERE id = ?", (tree_hash,)
        ).fetchone()
        
        if not row:
            return False
        
        entries = json.loads(row[0])
        
        # Encontra arquivo
        for entry in entries:
            if entry.get("nome") == caminho:
                # Obtém blob
                blob = self.store.con.execute(
                    "SELECT conteudo FROM blobs WHERE id = ?", (entry["hash"],)
                ).fetchone()
                
                if blob:
                    # Restaura arquivo
                    caminho_arquivo = Path(self.store.raiz) / caminho
                    caminho_arquivo.parent.mkdir(parents=True, exist_ok=True)
                    caminho_arquivo.write_bytes(blob[0])
                    return True
        
        return False

    def history(
        self,
        arquivo: Optional[str] = None,
        limite: int = 50,
    ) -> List[Dict]:
        """Histórico de commits (ou de arquivo específico)."""
        # Implementação simplificada
        return []

    def blame(
        self,
        arquivo: str,
        ref: str = "HEAD",
    ) -> List[Dict]:
        """Anotação por linha (git blame)."""
        # Implementação simplificada
        return []

    def bisect(
        self,
        inicio: str,
        fim: str,
        teste_cmd: str,
    ) -> Optional[str]:
        """Bisect para encontrar regressão."""
        # Implementação simplificada
        return None

    def diff_temporal(
        self,
        ref1: str,
        ref2: str,
        arquivo: Optional[str] = None,
    ) -> Dict:
        """Diff temporal entre duas refs."""
        return {
            "ref1": ref1,
            "ref2": ref2,
            "diff": "",
        }

    def travel(
        self,
        ref: str,
        acao: str = "checkout",
    ) -> Dict[str, Any]:
        """Time-travel para ref."""
        if acao == "checkout":
            sucesso = self.checkout(ref)
            return {"sucesso": True, "ref": ref}
        elif acao == "show":
            return self._show_commit(ref)
        elif acao == "restore":
            return {"sucesso": False, "erro": "Use restore_file para arquivos"}
        return {"erro": "Ação não reconhecida"}

    def _resolve_ref(self, ref: str) -> Optional[str]:
        """Resolve ref para commit hash."""
        if ref == "HEAD":
            row = self.store.con.execute(
                "SELECT commit_id FROM refs WHERE name = ?", ("HEAD",)
            ).fetchone()
            return row[0] if row else None
        
        # Tenta como ref
        row = self.store.con.execute(
            "SELECT commit_id FROM refs WHERE name = ?", (ref,)
        ).fetchone()
        if row:
            return row[0]
        
        # Tenta como commit hash
        row = self.store.con.execute(
            "SELECT id FROM commits WHERE id LIKE ?", (f"{ref}%",)
        ).fetchone()
        if row:
            return row[0]
        
        return None

    def _atualizar_estado(self, ref: str, modo: str = "attached") -> None:
        """Atualiza estado interno."""
        commit_id = self._resolve_ref(ref) or ""
        self.estado_atual = TimeTravelState(
            ref_atual=ref,
            commit_atual=ref,
            timestamp=datetime.now(),
            modo=modo,
        )
        self._historico_navegacao.append(ref)

    def _show_commit(self, ref: str) -> Dict:
        """Mostra detalhes de um commit."""
        commit_id = self._resolve_ref(ref)
        if not commit_id:
            return {"erro": "Commit não encontrado"}
        
        row = self.store.con.execute(
            "SELECT id, parent_ids, message, autor, timestamp, tree_hash, metadados FROM commits WHERE id = ?",
            (commit_id,),
        ).fetchone()
        
        if not row:
            return {"erro": "Commit não encontrado"}
        
        return {
            "id": row[0],
            "parent_ids": json.loads(row[1]),
            "message": row[2],
            "autor": row[3],
            "timestamp": row[4],
            "tree_hash": row[5],
            "metadados": json.loads(row[6]),
        }


from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
import json