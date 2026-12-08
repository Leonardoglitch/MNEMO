"""CRDT Manager - Integração com Yjs/Automerge para CRDT de texto."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
import json


class CRDTType(Enum):
    """Tipos de CRDT suportados."""
    YJS = "yjs"
    AUTOMERGE = "automerge"
    SIMPLE_LWW = "lww"  # Last-Write-Wins simples


@dataclass
class CRDTDoc:
    """Documento CRDT com estado."""
    doc_id: str
    tipo: CRDTType
    state: bytes  # Estado serializado do CRDT
    version: int = 0
    updated_at: float = 0.0


class CRDTManager:
    """Gerenciador de CRDTs para sincronização colaborativa."""

    def __init__(self, crdt_type: str = "yjs") -> None:
        self.crdt_type = CRDTType(crdt_type.lower())
        self._docs: Dict[str, Any] = {}  # Cache de documentos carregados
        self._yjs_available = False
        self._automerge_available = False
        self._check_availability()

    def _check_availability(self) -> None:
        """Verifica quais bibliotecas CRDT estão disponíveis."""
        try:
            import y_py as y
            self._yjs_available = True
            self._y = y
        except ImportError:
            pass

        try:
            import automerge as am
            self._automerge_available = True
            self._am = am
        except ImportError:
            pass

    def create_doc(self, doc_id: str, initial_content: str = "") -> bytes:
        """Cria novo documento CRDT."""
        if self.crdt_type == CRDTType.YJS and self._yjs_available:
            import y_py as y
            doc = y.Doc()
            text = doc.get_text("content")
            with doc.transaction():
                text.insert(0, initial_content)
            state = y.encode_state_as_update(doc)
            return state

        elif self.crdt_type == CRDTType.AUTOMERGE and self._automerge_available:
            import automerge as am
            doc = am.Doc()
            with doc.transaction() as tx:
                tx.put("content", initial_content)
            state = am.save(doc)
            return state

        else:
            # Fallback simples: LWW (Last-Write-Wins)
            import json
            state = json.dumps({
                "content": initial_content,
                "version": 1,
                "timestamp": 0,
            }).encode()
            return state

    def apply_update(self, doc_id: str, update: bytes) -> bytes:
        """Aplica update a um documento CRDT."""
        if self.crdt_type == CRDTType.YJS and self._yjs_available:
            import y_py as y
            doc = self._get_or_create_yjs_doc(doc_id)
            y.apply_update(doc, update)
            return y.encode_state_as_update(doc)

        elif self.crdt_type == CRDTType.AUTOMERGE and self._automerge_available:
            import automerge as am
            doc = self._get_or_create_automerge_doc(doc_id)
            doc = am.load(am.load(doc), update)
            return am.save(doc)

        else:
            # LWW fallback
            import json
            try:
                update_data = json.loads(update.decode())
                current = self._docs.get(doc_id, {"content": "", "version": 0})
                if update_data.get("version", 0) > current.get("version", 0):
                    current = update_data
                    self._docs[doc_id] = current
            except Exception:
                pass
            return json.dumps(current).encode()

    def get_text(self, doc_id: str) -> str:
        """Obtém texto atual do documento."""
        if self.crdt_type == CRDTType.YJS and self._yjs_available:
            import y_py as y
            doc = self._get_or_create_yjs_doc(doc_id)
            text = doc.get_text("content")
            return str(text)

        elif self.crdt_type == CRDTType.AUTOMERGE and self._automerge_available:
            import automerge as am
            doc = self._get_or_create_automerge_doc(doc_id)
            return str(doc.get("content", ""))

        else:
            import json
            state = self._docs.get(doc_id, {"content": "", "version": 0})
            return json.loads(state).get("content", "")

    def _get_or_create_yjs_doc(self, doc_id: str) -> Any:
        """Obtém ou cria documento Yjs."""
        if doc_id not in self._docs:
            import y_py as y
            doc = y.Doc()
            if doc_id in self._docs:
                import y_py as y
                y.apply_update(doc, self._docs[doc_id])
            self._docs[doc_id] = doc
        return self._docs[doc_id]

    def _get_or_create_automerge_doc(self, doc_id: str) -> Any:
        """Obtém ou cria documento Automerge."""
        if doc_id not in self._docs:
            import automerge as am
            doc = am.Doc()
            if doc_id in self._docs:
                doc = am.load(self._docs[doc_id])
            self._docs[doc_id] = doc
        return self._docs[doc_id]

    def get_state(self, doc_id: str) -> bytes:
        """Obtém estado serializado do documento."""
        if self.crdt_type == CRDTType.YJS and self._yjs_available:
            import y_py as y
            doc = self._get_or_create_yjs_doc(doc_id)
            return y.encode_state_as_update(doc)

        elif self.crdt_type == CRDTType.AUTOMERGE and self._automerge_available:
            import automerge as am
            doc = self._get_or_create_automerge_doc(doc_id)
            return am.save(doc)

        else:
            import json
            state = self._docs.get(doc_id, {"content": "", "version": 0})
            return json.dumps(state).encode()

    def merge_states(self, base: bytes, theirs: bytes, ours: bytes) -> bytes:
        """Merge de três estados (base, theirs, ours)."""
        if self.crdt_type == CRDTType.YJS and self._yjs_available:
            import y_py as y
            base_doc = y.Doc()
            y.apply_update(base_doc, base)
            theirs_doc = y.Doc()
            y.apply_update(theirs_doc, theirs)
            ours_doc = y.Doc()
            y.apply_update(ours_doc, ours)

            # Merge automático do Yjs
            y.merge(ours_doc, base_doc)
            y.merge(ours_doc, theirs_doc)

            return y.encode_state_as_update(ours_doc)

        elif self.crdt_type == CRDTType.AUTOMERGE and self._automerge_available:
            import automerge as am
            base_doc = am.load(base)
            theirs_doc = am.load(theirs)
            ours_doc = am.load(ours)

            merged = am.merge(ours_doc, theirs_doc)
            return am.save(merged)

        else:
            # LWW simples
            import json
            base_doc = json.loads(base.decode())
            theirs_doc = json.loads(theirs.decode())
            ours_doc = json.loads(ours.decode())

            # LWW: maior versão vence
            if theirs_doc.get("version", 0) > ours_doc.get("version", 0):
                merged = theirs_doc
            else:
                merged = ours_doc
            merged["version"] = max(
                base_doc.get("version", 0),
                theirs_doc.get("version", 0),
                ours_doc.get("version", 0)
            ) + 1
            return json.dumps(merged).encode()

    def get_available_types(self) -> List[str]:
        """Retorna tipos de CRDT disponíveis."""
        types = ["lww"]
        if self._yjs_available:
            types.append("yjs")
        if self._automerge_available:
            types.append("automerge")
        return types


from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from enum import Enum