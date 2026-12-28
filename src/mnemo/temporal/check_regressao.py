"""Critério de teste para bisect: falha se notas/h.md contiver 'linha3'.

Executado com cwd = vault temporário do commit sob teste.
"""
import pathlib
import sys

alvo = pathlib.Path("notas/h.md")
if alvo.exists() and "linha3" in alvo.read_text(encoding="utf-8"):
    sys.exit(1)
sys.exit(0)