"""TimeTravel - Navegação temporal, time-travel, restore."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import json
import tempfile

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
        return sucesso

    def checkout_commit(self, commit_hash: str) -> bool:
        """Checkout direto para commit (detached HEAD)."""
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
        
        return sucesso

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
        
        # Conteúdo real do blob (resolve ref -> commit -> tree -> blob).
        conteudo = self.store.read_file(commit_id, caminho)
        if conteudo is None:
            return False

        # Protege contra path traversal e symlinks fora do vault.
        raiz = self.store.raiz.resolve()
        destino = self.store.raiz / caminho
        alvo = (destino.parent.resolve() / destino.name)
        if raiz not in alvo.parents or alvo == raiz:
            return False
        if destino.exists() and destino.is_symlink():
            return False

        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(conteudo)
        return destino.read_bytes() == conteudo

    def history(
        self,
        arquivo: Optional[str] = None,
        limite: int = 50,
    ) -> List[Dict[str, Any]]:
        """Histórico real de commits, opcionalmente filtrado por ficheiro."""
        if arquivo is None:
            return self.store.log(limite=limite)

        # Obtém o log completo uma vez (evita N queries no loop).
        todos_commits = self.store.log(limite=10000)
        commit_por_id = {c["id"]: c for c in todos_commits}

        resultados: List[Dict[str, Any]] = []
        commit_atual = self._resolve_ref("HEAD")
        conteudo_anterior: Optional[bytes] = None
        vistos: Set[str] = set()
        while commit_atual and commit_atual not in vistos and len(resultados) < limite:
            vistos.add(commit_atual)
            entrada = commit_por_id.get(commit_atual)
            if entrada is None:
                break
            conteudo = self.store.read_file(commit_atual, arquivo)
            if conteudo is not None and conteudo != conteudo_anterior:
                resultados.append(entrada)
                conteudo_anterior = conteudo
            elif conteudo is None and conteudo_anterior is not None:
                # Ficheiro foi removido neste commit
                resultados.append(entrada)
                conteudo_anterior = None
            pais = self.store._commit_parents(commit_atual)
            commit_atual = pais[0] if pais else None
        return resultados

    def blame(
        self,
        arquivo: str,
        ref: str = "HEAD",
    ) -> List[Dict[str, Any]]:
        """Origem de cada linha: commit que a introduziu (mais recente primeiro).

        Usa diffs reais entre cada commit e o seu pai para transportar
        a origem das linhas através de inserções/eliminações.
        """
        import difflib

        commit_atual = self._resolve_ref(ref)
        if commit_atual is None:
            return []
        conteudo_atual = self.store.read_file(commit_atual, arquivo)
        if conteudo_atual is None:
            return []
        linhas_atuais = conteudo_atual.decode("utf-8", errors="replace").splitlines()

        # Da ponta para a origem: percorre commits e atribui linhas ainda não atribuídas.
        atribuicoes: List[Optional[str]] = [None] * len(linhas_atuais)
        commit: Optional[str] = commit_atual
        vistos: Set[str] = set()
        
        # Mapeia linhas atuais para o seu índice
        linha_para_indices: Dict[str, List[int]] = {}
        for i, linha in enumerate(linhas_atuais):
            linha_para_indices.setdefault(linha, []).append(i)

        while commit and commit not in vistos and any(a is None for a in atribuicoes):
            vistos.add(commit)
            conteudo = self.store.read_file(commit, arquivo)
            if conteudo is None:
                pais = self.store._commit_parents(commit)
                commit = pais[0] if pais else None
                continue
            linhas = conteudo.decode("utf-8", errors="replace").splitlines()
            
            # Diff entre commit atual e seu pai
            pais = self.store._commit_parents(commit)
            if pais:
                conteudo_pai = self.store.read_file(pais[0], arquivo)
                if conteudo_pai is not None:
                    linhas_pai = conteudo_pai.decode("utf-8", errors="replace").splitlines()
                else:
                    linhas_pai = []
            else:
                linhas_pai = []
            
            # Diff entre commit e pai
            diff = difflib.SequenceMatcher(None, linhas_pai, linhas).get_opcodes()
            
            # Mapeia índices do commit atual para índices do pai
            idx_atual = 0
            for tag, i1, i2, j1, j2 in diff:
                if tag == 'equal':
                    # Linhas iguais: mantêm a atribuição do commit atual
                    for k in range(i1, i2):
                        if idx_atual < len(linhas_atuais) and atribuicoes[idx_atual] is None:
                            atribuicoes[idx_atual] = commit
                        idx_atual += 1
                elif tag == 'insert':
                    # Linhas novas neste commit: atribuem a este commit
                    for k in range(j1, j2):
                        if idx_atual < len(linhas_atuais) and atribuicoes[idx_atual] is None:
                            atribuicoes[idx_atual] = commit
                        idx_atual += 1
                elif tag == 'delete':
                    # Linhas eliminadas: saltar no commit atual
                    idx_atual += i2 - i1
                elif tag == 'replace':
                    # Linhas substituídas: atribui ao commit atual
                    for k in range(i1, i2):
                        if idx_atual < len(linhas_atuais) and atribuicoes[idx_atual] is None:
                            atribuicoes[idx_atual] = commit
                    idx_atual += i2 - i1

            # Avança para o pai
            pais = self.store._commit_parents(commit)
            commit = pais[0] if pais else None

        return [
            {"linha": i + 1, "texto": linha, "commit": autor or None}
            for i, (linha, autor) in enumerate(zip(linhas_atuais, atribuicoes))
        ]

    def bisect(
        self,
        inicio: str,
        fim: str,
        teste_id: str,
        timeout: float = 30.0,
    ) -> Optional[str]:
        """Busca binária do primeiro commit "mau" entre inicio (bom) e fim (mau).

        Segurança: `teste_id` identifica um perfil registado — nunca se aceita
        um comando shell arbitrário. Cada teste corre com `shell=False`, timeout,
        num diretório temporário com o snapshot do commit correspondente.
        """
        from mnemo.temporal.test_profiles import executar_perfil

        bom = self._resolve_ref(inicio)
        mau = self._resolve_ref(fim)
        if bom is None or mau is None:
            return None

        # Valida ancestralidade: bom tem de ser ancestral de mau.
        if self.store._ancestral_comum(bom, mau) != bom:
            raise ValueError("A referência 'inicio' não é ancestral de 'fim'")

        # Valida os extremos: inicio deve ser bom (0), fim deve ser mau (!=0).
        if self._executar_teste(teste_id, bom, timeout) != 0:
            return None  # inicio não é bom
        if self._executar_teste(teste_id, mau, timeout) == 0:
            return None  # fim não é mau

        cadeia = self._commits_lineares(bom, mau)
        if not cadeia:
            return mau

        esquerda, direita = 0, len(cadeia) - 1
        while esquerda < direita:
            meio = (esquerda + direita) // 2
            if self._executar_teste(teste_id, cadeia[meio], timeout) == 0:
                esquerda = meio + 1
            else:
                direita = meio
        return cadeia[esquerda]

    def _executar_teste(
        self, teste_id: str, commit: str, timeout: float = 30.0
    ) -> int:
        """Executa um perfil registado sobre o snapshot do commit (0 = bom)."""
        from mnemo.temporal.test_profiles import executar_perfil

        # Prepara um vault temporário com o snapshot do commit, sem tocar no original.
        with tempfile.TemporaryDirectory(prefix="mnemo-bisect-vault-") as tmp:
            raiz = Path(tmp)
            (raiz / "notas").mkdir(parents=True)
            (raiz / ".vault").mkdir()
            for nome, conteudo in self.store._snapshot_files(commit).items():
                destino = raiz / nome
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(conteudo)
            return executar_perfil(teste_id, commit, raiz, timeout)

    def _commits_lineares(self, bom: str, mau: str) -> List[str]:
        """Cadeia de commits de bom (exclusive) até mau (inclusive)."""
        cadeia: List[str] = []
        atual: Optional[str] = mau
        vistos: Set[str] = set()
        while atual and atual != bom and atual not in vistos:
            vistos.add(atual)
            cadeia.append(atual)
            pais = self.store._commit_parents(atual)
            atual = pais[0] if pais else None
        return list(reversed(cadeia))

    def diff_temporal(
        self,
        ref1: str,
        ref2: str,
        arquivo: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Diff temporal real via GitLikeStore.diff."""
        try:
            alteracoes = self.store.diff(ref1, ref2)
        except ValueError as exc:
            return {"ref1": ref1, "ref2": ref2, "files": [], "erro": str(exc)}
        if arquivo:
            alteracoes = [a for a in alteracoes if a["path"] == arquivo]
        return {"ref1": ref1, "ref2": ref2, "files": alteracoes}

    def travel(
        self,
        ref: str,
        acao: str = "checkout",
    ) -> Dict[str, Any]:
        """Time-travel para ref."""
        if acao == "checkout":
            sucesso = self.checkout(ref)
            return {"sucesso": sucesso, "ref": ref}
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
        
        # Tenta como ref (normalizando 'main' -> 'refs/heads/main')
        nomes = [ref] if ref.startswith("refs/") else [f"refs/heads/{ref}", ref]
        for nome in nomes:
            row = self.store.con.execute(
                "SELECT commit_id FROM refs WHERE name = ?", (nome,)
            ).fetchone()
            if row:
                return str(row[0])

        # Usa a resolução canónica do store (hash exato ou prefixo não ambíguo).
        return self.store.resolve_ref(ref)

    def _atualizar_estado(self, ref: str, modo: str = "attached") -> None:
        """Atualiza estado interno."""
        commit_id = self._resolve_ref(ref) or ""
        self.estado_atual = TimeTravelState(
            ref_atual=ref,
            commit_atual=commit_id,
            timestamp=datetime.now(),
            modo=modo,
        )
        self._historico_navegacao.append(ref)

    def _show_commit(self, ref: str) -> Dict[str, Any]:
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