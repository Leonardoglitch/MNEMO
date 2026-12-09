import sys
import inspect

sys.path.insert(0, r'C:\Users\leona\Documents\Projeto\MNEMO')

# Clear all mnemo modules
for mod in list(sys.modules.keys()):
    if 'mnemo' in mod:
        del sys.modules[mod]

import mnemo.temporal.branching as branching

print('Module file:', branching.__file__)

# Get the source of the MergeStrategy class
try:
    source = inspect.getsource(branching.MergeStrategy)
    print('Source:')
    print(source)
except Exception as e:
    print('Error getting source:', e)

# Check the class
print('Class:', branching.MergeStrategy)
print('Bases:', branching.MergeStrategy.__bases__)
print('MRO:', branching.MergeStrategy.__mro__)
print('Is Enum:', issubclass(branching.MergeStrategy, __import__('enum').Enum))
print('Members:', [m for m in dir(branching.MergeStrategy) if not m.startswith('_')])

# Check the source file directly
import ast
with open(r'C:\Users\leona\Documents\Projeto\MNEMO\mnemo\temporal\branching.py', 'r', encoding='utf-8') as f:
    source = f.read()

tree = ast.parse(source)
for node in ast.walk(source):
    if isinstance(node, ast.ClassDef) and node.name == 'MergeStrategy':
        print('AST Bases:', [ast.unparse(b) for b in node.bases])
        break