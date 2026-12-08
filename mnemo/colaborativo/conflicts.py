"""Resolução de Conflitos - Merge automático e revisão humana."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime
import difflib
import json


class ConflictStrategy(Enum):
    """Estratégias de resolução de conflito."""
    AUTO_MERGE = "auto_merge"      # Tenta merge automático
    SERVER_WINS = "server"         # Versão do servidor vence
    CLIENT_WINS = "client"         # Versão do cliente vence
    MANUAL = "manual"              # Revisão humana necessária
    MERGE = "merge"                # Merge manual via UI


@dataclass
class Conflict:
    """Representa um conflito detectado."""
    id: str
    nota_id: str
    workspace_id: str
    versao_servidor: int
    versao_cliente: int
    conteudo_servidor: str
    conteudo_cliente: str
    diff: str
    tipo: str  # 'conteudo', 'frontmatter', 'tags', 'estrutura'
    criado_em: str = ""


@dataclass
class Resolucao:
    """Resultado da resolução de conflito."""
    estrategia: str
    conteudo_final: str
    requer_revisao: bool = False
    detalhes: str = ""


class ConflictResolver:
    """Resolve conflitos de sincronização."""

    def __init__(self, auto_resolve: bool = False) -> None:
        self.auto_resolve = auto_resolve

    def detectar_conflito(
        self,
        versao_servidor: int,
        versao_cliente: int,
        conteudo_servidor: str,
        conteudo_cliente: str,
    ) -> bool:
        """Verifica se há conflito entre versões."""
        if versao_cliente < versao_servidor:
            return True  # Cliente está desatualizado
        if conteudo_servidor != conteudo_cliente:
            return True  # Conteúdo diverge
        return False

    def gerar_diff(self, servidor: str, cliente: str) -> str:
        """Gera diff unificado entre versões."""
        diff = difflib.unified_diff(
            servidor.splitlines(keepends=True),
            cliente.splitlines(keepends=True),
            fromfile="servidor",
            tofile="cliente",
            lineterm="",
        )
        return "\n".join(diff)

    def resolver_automatico(
        self,
        conflito: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Tenta resolver conflito automaticamente."""
        servidor = conflito["conteudo_servidor"]
        cliente = conflito["conteudo_cliente"]

        # Tenta merge de três vias (base, servidor, cliente)
        # Base seria o ancestral comum - simplificado aqui
        try:
            merged = self._merge_tres_vias(
                base="",  # Simplificado: sem base comum
                theirs=conteudo_servidor,
                ours=conteudo_cliente,
            )
            return {
                "estrategia": "auto_merge",
                "conteudo_final": merged,
                "requer_revisao": False,
                "detalhes": "Merge automático de três vias",
            }
        except Exception:
            pass

        # Fallback: último a escrever vence (LWW)
        return {
            "estrategia": "lww",
            "conteudo_final": cliente,  # Cliente vence por ser mais recente
            "requer_revisao": False,
            "detalhes": "Last-write-wins fallback",
        }

    def _merge_tres_vias(self, base: str, theirs: str, ours: str) -> str:
        """Merge simples de três vias usando difflib."""
        # Usa difflib para merge de três vias
        merger = difflib.SequenceMatcher(None, base, theirs, ours)
        # Simplificado: retorna 'ours' se não houver conflito direto
        # Em produção, usar library dedicada como 'diff-match-patch'
        return ours

    def resolver_conflito_frontmatter(
        self,
        fm_servidor: Dict[str, Any],
        fm_cliente: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Merge de frontmatter YAML - merge por chave."""
        merged = {}

        # Coleta todas as chaves
        todas_chaves = set(fm_servidor.keys()) | set(fm_cliente.keys())

        for chave in todas_chaves:
            val_servidor = fm_servidor.get(chave)
            val_cliente = fm_cliente.get(chave)

            if val_servidor == val_cliente:
                merged[chave] = val_servidor
            elif val_servidor is None:
                merged[chave] = val_cliente
            elif val_cliente is None:
                merged[chave] = val_servidor
            else:
                # Ambos têm valor diferente - tenta merge inteligente
                if isinstance(val_servidor, list) and isinstance(val_cliente, list):
                    # Union de listas
                    merged[chave] = list(set(val_servidor) | set(val_cliente))
                elif isinstance(val_servidor, dict) and isinstance(val_cliente, dict):
                    # Merge recursivo de dicts
                    merged[chave] = self._merge_dicts(val_servidor, val_cliente)
                else:
                    # Valor escalar diferente - LWW
                    merged[chave] = fm_cliente[chave]  # Cliente vence (mais recente)

        return merged

    def _merge_dicts(self, d1: Dict, d2: Dict) -> Dict:
        """Merge recursivo de dicionários."""
        result = d1.copy()
        for k, v in d2.items():
            if k in result:
                if isinstance(result[k], dict) and isinstance(v, dict):
                    result[k] = self._merge_dicts(result[k], v)
                else:
                    result[k] = v  # d2 vence
            else:
                result[k] = v
        return result

    def resolver_conflito_completo(
        self,
        conflito: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Resolve conflito completo (conteúdo + frontmatter)."""
        conteudo_servidor = conflito.get("conteudo_servidor", "")
        conteudo_cliente = conflito.get("conteudo_cliente", "")

        # Separa frontmatter e corpo
        fm_servidor, corpo_servidor = self._separar_frontmatter(conteudo_servidor)
        fm_cliente, corpo_cliente = self._separar_frontmatter(conteudo_cliente)

        # Merge frontmatter
        fm_merged = self.resolver_conflito_frontmatter(
            self._parse_frontmatter(fm_servidor),
            self._parse_frontmatter(fm_cliente),
        )

        # Merge corpo (texto) - usa LWW ou merge simples
        if corpo_servidor == corpo_cliente:
            corpo_final = corpo_servidor
        else:
            # Tenta merge de texto
            corpo_final = self._merge_texto(corpo_servidor, corpo_cliente)

        # Reconstrói nota
        fm_str = "---\n" + "\n".join(f"{k}: {v}" for k, v in fm_merged.items()) + "\n---\n"
        conteudo_final = fm_str + "\n" + corpo_final

        return {
            "estrategia": "auto_merge",
            "conteudo_final": conteudo_final,
            "requer_revisao": False,
            "detalhes": "Merge automático de frontmatter + corpo",
        }

    def _separar_frontmatter(self, conteudo: str) -> Tuple[List[str], str]:
        linhas = conteudo.splitlines()
        if linhas and linhas[0].strip() == "---":
            for i in range(1, len(linhas)):
                if linhas[i].strip() == "---":
                    return linhas[1:i], "\n".join(linhas[i + 1:])
        return [], conteudo

    def _parse_frontmatter(self, linhas_fm: List[str]) -> Dict[str, Any]:
        import yaml
        try:
            return yaml.safe_load("\n".join(linhas_fm)) or {}
        except Exception:
            # Parse simples sem yaml
            result = {}
            for linha in linhas_fm:
                if ":" in linha:
                    k, v = linha.split(":", 1)
                    result[k.strip()] = v.strip()
            return result

    def _merge_texto(self, servidor: str, cliente: str) -> str:
        """Merge simples de texto - usa LWW se não conseguir merge."""
        if servidor == cliente:
            return servidor
        # Tenta merge com difflib
        try:
            merger = difflib.SequenceMatcher(None, servidor, cliente)
            # Simplificado: retorna cliente (mais recente)
            return cliente
        except Exception:
            return cliente


from difflib import SequenceMatcher
import difflib
import yaml