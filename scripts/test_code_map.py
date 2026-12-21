"""Offline regression tests for source index coverage, direction and query bounds."""
import tempfile
import unittest
from pathlib import Path

from code_map import build, query, serialized, py_dependencies, ts_dependencies, rust_dependencies, source_symbols


class CodeMapTests(unittest.TestCase):
    def test_python_absolute_relative_and_literal_dynamic_imports(self):
        modules = {"app": "backend/app/__init__.py",
                   "app.foo": "backend/app/foo.py",
                   "app.nested.bar": "backend/app/nested/bar.py",
                   "app.nested": "backend/app/nested/__init__.py"}
        deps,desc = py_dependencies("backend/app/nested/example.py",
            '"""Example description."""\nfrom .. import foo\nfrom . import bar\nimport importlib\nimportlib.import_module("app.foo")\n',modules)
        self.assertEqual(deps, set(modules.values()))
        self.assertEqual(desc,"Example description.")

    def test_symbol_ranges(self):
        self.assertEqual(source_symbols("sample.py","def f():\n    return 1\n"),[{"name":"f","line":1,"end":2}])

    def test_typescript_and_rust_resolution(self):
        self.assertEqual(ts_dependencies("src/main.tsx",
            'import {A} from "./api";\nconst B=import("./view.tsx")\nimport "react";',
            {"src/api/index.ts","src/view.tsx"}),{"src/api/index.ts","src/view.tsx"})
        self.assertEqual(rust_dependencies("src-tauri/src/sidecar.rs","mod runtime;",
            {"src-tauri/src/sidecar/runtime.rs"}),{"src-tauri/src/sidecar/runtime.rs"})

    def test_deterministic_scoped_queries_and_workspace_exclusion(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for path,content in {
                "backend/app/main.py":"from app import helper\n",
                "backend/app/helper.py":"value=1\n",
                "backend/app/workspace/private.py":"raise RuntimeError('private')\n",
                "src/app.tsx":"import './other'\n",
                "src/other.ts":"export const n=1\n",
            }.items():
                target=root/path; target.parent.mkdir(parents=True,exist_ok=True); target.write_text(content)
            graph=build(root)
            self.assertEqual(serialized(graph),serialized(build(root)))
            self.assertNotIn("backend/app/workspace/private.py",graph["nodes"])
            self.assertIn({"from":"backend/app/main.py","to":"backend/app/helper.py","kind":"import"},graph["edges"])
            self.assertIn("Used by: 1",query(graph,"backend/app/helper.py",None,1))
            self.assertIn("flowchart LR",query(graph,"src/app.tsx",None,1,True))
            self.assertIn("showing 1",query(graph,None,"backend/entry",1))
            with self.assertRaises(ValueError): query(graph,"missing.py",None,1)


if __name__ == "__main__":
    unittest.main()
