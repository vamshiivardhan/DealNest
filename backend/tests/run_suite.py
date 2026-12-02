"""Run all repository backend tests without an optional pytest dependency."""
import importlib.util
import inspect
from pathlib import Path
import sys
import unittest

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
failures=[]
functions=0
suite=unittest.TestSuite()
paths=sorted((root/'tests').glob('test_*.py'))+sorted(root.glob('*/verification/test_*.py'))
for index,path in enumerate(paths):
    spec=importlib.util.spec_from_file_location(f'dealnest_test_{index}',path)
    module=importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
        for name,fn in inspect.getmembers(module,inspect.isfunction):
            if name.startswith('test_') and fn.__module__==module.__name__:
                functions+=1
                try:
                    fn(); print(f'PASS {path.name}::{name}')
                except Exception as exc:
                    failures.append(f'{path.name}::{name}: {exc!r}')
    except Exception as exc:
        failures.append(f'{path}: {exc!r}')
result=unittest.TextTestRunner(verbosity=2).run(suite)
print(f'Function tests: {functions}; unittest cases: {result.testsRun}; function/import failures: {len(failures)}')
for failure in failures:print(failure)
sys.exit(0 if result.wasSuccessful() and not failures else 1)
