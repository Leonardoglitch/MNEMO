import ast
import sys

with open(r'C:\Users\leona\Documents\Projeto\MNEMO\mnemo\temporal\branching.py', 'r', encoding='utf-8') as f:
    source = f.read()

tree = ast.parse(source)
for node in ast.walk(source):
    if isinstance(node, ast.ClassDef) and node.name == 'MergeStrategy':
        print('Bases:', [ast.unparse(b) for b in node.bases])
        break