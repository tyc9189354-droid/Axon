#!/usr/bin/env python3
"""Deterministic, offline source relationship map and bounded context lookup."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import json
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parents[1]
JSON_PATH = "docs/code-map.json"
DOC_PATH = "docs/FILE_RELATIONSHIPS.md"
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".rs", ".css", ".yml", ".yaml"}
EXCLUDED = {".git", ".venv", "__pycache__", "node_modules", "dist", "target", "workspace", ".pytest_cache", "installer-runtime"}
ROOTS = ("backend/app", "backend/tests", "backend/github_tests", "backend/github_e2e",
         "backend/ssh_tests", "backend/ssh_e2e", "backend/e2e", "backend/media_tests", "backend/media_e2e",
         "src", "src-tauri/src", "src-tauri/tests", "scripts", ".github/workflows")
CONFIGS = ("backend/pyproject.toml", "package.json", "tsconfig.json", "vite.config.ts",
           "src-tauri/Cargo.toml", "src-tauri/build.rs", "src-tauri/tauri.conf.json",
           "src-tauri/tauri.installer.conf.json", "release/preview.json")
# Explicit cross-process and dynamic relationships not visible to language imports.
DECLARED = (
    ("src/api/client.ts", "backend/app/api/transport.py", "HTTP/WS"),
    ("src/api/nativeRequests.ts", "backend/app/api/ssh_setup.py", "HTTP"),
    ("src/api/nativeRequests.ts", "backend/app/api/github_sync.py", "HTTP"),
    ("src/api/nativeRequests.ts", "backend/app/api/transport.py", "HTTP"),
    ("src/api/modelSettings.ts", "backend/app/api/model_settings.py", "HTTP"),
    ("src/components/setup/UpdateControl.tsx", "src-tauri/src/updater.rs", "desktop IPC contract"),
    (".github/workflows/desktop-installers.yml", "scripts/smoke_installer_runtime.py", "CI"),
    (".github/workflows/signed-desktop.yml", "scripts/smoke_installer_runtime.py", "CI"),
    (".github/workflows/signed-desktop.yml", "scripts/fetch_upgrade_baseline.py", "CI"),
    (".github/workflows/signed-bootstrap-baseline.yml", "scripts/bootstrap_signed_baseline.py", "CI"),
    (".github/workflows/signed-bootstrap-baseline.yml", "scripts/fetch_upgrade_baseline.py", "CI"),
    (".github/workflows/signed-bootstrap-baseline.yml", "scripts/smoke_installer_runtime.py", "CI"),
    (".github/workflows/signed-desktop.yml", "scripts/verify_native_upgrade.py", "CI"),
    (".github/workflows/signed-desktop.yml", "scripts/stable_release.py", "CI"),
    (".github/workflows/phase14-native-upgrade.yml", "scripts/build_upgrade_fixture.py", "CI"),
    (".github/workflows/phase14-native-upgrade.yml", "scripts/verify_native_upgrade.py", "CI"),
    ("scripts/build_upgrade_fixture.py", "scripts/verify_native_upgrade.py", "subprocess"),
    ("scripts/release_version.py", "src-tauri/tauri.conf.json", "version metadata"),
    ("scripts/test_phase13_persistence.py", "scripts/smoke_installer_runtime.py", "test"),
    ("src-tauri/src/main.rs", "src/api/client.ts", "desktop IPC contract"),
    ("src-tauri/src/sidecar/runtime.rs", "backend/app/sidecar.py", "launch"),
    ("src-tauri/src/sidecar/runtime.rs", "scripts/installer_bootstrap.py", "packaged launch"),
    ("backend/app/skills/registry.py", "backend/app/skills/media/agent.py", "lazy activation"),
    ("backend/app/skills/registry.py", "backend/app/skills/github/agent.py", "lazy activation"),
    ("backend/app/skills/registry.py", "backend/app/skills/media/manifest.json", "metadata"),
    ("backend/app/skills/registry.py", "backend/app/skills/github/manifest.json", "metadata"),
    (".github/workflows/desktop-installers.yml", "scripts/desktop_release.py", "CI"),
    (".github/workflows/desktop-installers.yml", "scripts/macos_signing.py", "CI"),
    (".github/workflows/signed-desktop.yml", "scripts/macos_signing.py", "CI"),
    ("src-tauri/tests/test_macos_signing.py", "scripts/macos_signing.py", "test"),
    ("scripts/desktop_release.py", "release/preview.json", "configuration"),
    ("scripts/desktop_release.py", "src-tauri/tauri.conf.json", "configuration"),
    ("src-tauri/tests/test_desktop_release.py", "scripts/desktop_release.py", "test"),
    (".github/workflows/governance.yml", "scripts/code_map.py", "CI"),
    (".github/workflows/governance.yml", "scripts/check_governance.py", "CI"),
    ("src-tauri/src/main.rs", "src-tauri/tauri.conf.json", "configuration"),
    ("scripts/test_code_map.py", "scripts/code_map.py", "test"),
)

def files(root: Path) -> list[str]:
    found = set()
    for directory in ROOTS:
        for path in (root / directory).rglob("*"):
            parts = path.relative_to(root).parts
            if any(p in EXCLUDED for p in parts) or path.is_symlink() or not path.is_file():
                continue
            if path.suffix in CODE_SUFFIXES or path.name in {"manifest.json", "SKILL.md"}:
                found.add(path.relative_to(root).as_posix())
    for name in CONFIGS:
        if (root/name).is_file():
            found.add(name)
    return sorted(found)


def scope(path):
    parts = path.split("/")
    if path.startswith("backend/app/skills/") and len(parts)>4:
        return "backend/skills/"+parts[3]
    if path.startswith("backend/app/"):
        return "backend/" + (parts[2] if len(parts)>3 else "entry")
    if path.startswith("backend/") and len(parts)>2:
        return "qa/"+parts[1]
    if path.startswith("src-tauri/src/"):
        return "desktop/runtime"
    if path.startswith("src-tauri/tests/"):
        return "qa/desktop"
    if path.startswith("src/tests/"):
        return "qa/frontend"
    if path.startswith("src/components/") and len(parts)>3:
        return "frontend/components/"+parts[2]
    if path.startswith("src/"):
        return "frontend/"+(parts[1] if len(parts)>2 else "entry")
    if path.startswith("scripts/"):
        return "tooling"
    if path.startswith(".github/"):
        return "ci"
    return "configuration"


def py_module(path):
    rel = PurePosixPath(path)
    if path.startswith("backend/"):
        rel = PurePosixPath(*rel.parts[1:])
    if rel.name == "__init__.py":
        return ".".join(rel.parts[:-1])
    return ".".join(rel.with_suffix("").parts)


def py_dependencies(path, source, modules):
    tree = ast.parse(source, filename=path)
    module = py_module(path)
    package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
    result=set()
    def add(name):
        if name in modules:
            result.add(modules[name])
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                add(item.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts=package.split(".") if package else []
                if node.level > len(parts):
                    continue
                base=parts[:len(parts)-node.level+1]
                if node.module: base.append(node.module)
                name=".".join(base)
            else:
                name=node.module or ""
            add(name)
            for item in node.names:
                add(name+"."+item.name if name else item.name)
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            fn=node.func
            if (isinstance(fn,ast.Attribute) and fn.attr=="import_module") or (isinstance(fn,ast.Name) and fn.id=="__import__"):
                if isinstance(node.args[0].value,str):
                    add(node.args[0].value)
    return result, (ast.get_docstring(tree) or "").split("\n")[0]


TS_IMPORT = re.compile(r"""\b(?:from\s*|import\s*(?:\(\s*)?)['"]([^'"\n]+)['"]""")
def ts_dependencies(path, source, names):
    import posixpath
    result=set()
    for spec in TS_IMPORT.findall(source):
        if not spec.startswith("."):
            continue
        target=posixpath.normpath(posixpath.join(posixpath.dirname(path),spec))
        for candidate in (target,target+".ts",target+".tsx",target+".css",target+"/index.ts",target+"/index.tsx"):
            if candidate in names:
                result.add(candidate)
                break
    return result


def rust_dependencies(path, source, names):
    rel=PurePosixPath(path)
    parent=rel.parent if rel.name in {"main.rs","lib.rs","mod.rs"} else rel.parent/rel.stem
    result=set()
    for module in re.findall(r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)\s*;",source):
        for target in (parent/(module+".rs"),parent/module/"mod.rs"):
            if str(target) in names:
                result.add(str(target))
                break
    for mod in re.findall(r"\buse\s+(crate|super|self)::([\w:]+)",source):
        kind,ref=mod
        base=PurePosixPath("src-tauri/src") if kind=="crate" else rel.parent if kind=="super" else parent
        pieces=ref.rstrip(":").split("::")
        for length in range(len(pieces),0,-1):
            stem=base.joinpath(*pieces[:length])
            for candidate in (stem.with_suffix(".rs"),stem/"mod.rs"):
                if str(candidate) in names:
                    result.add(str(candidate))
    return result


def source_symbols(path, source):
    """Retain names and line locations only, never function bodies."""
    result=[]
    if path.endswith(".py"):
        tree=ast.parse(source,filename=path)
        kinds=(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)
        def record(node,name):
            result.append({"name":name,"line":node.lineno,"end":node.end_lineno})
        for node in tree.body:
            if isinstance(node,kinds):
                record(node,node.name)
                if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
                    for child in node.body:
                        if isinstance(child,kinds):
                            record(child,node.name+"."+child.name)
    elif path.endswith((".ts",".tsx",".rs")):
        pattern=(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|interface|type|const)\s+(\w+)"
                 if not path.endswith(".rs") else r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|mod)\s+(\w+)")
        for i,line in enumerate(source.splitlines(),1):
            match=re.match(pattern,line)
            if match: result.append({"name":match.group(1),"line":i})
    return result


def build(root: Path):
    paths=files(root)
    names=set(paths)
    modules={py_module(p):p for p in paths if p.endswith(".py")}
    nodes={}
    edges=set()
    for path in paths:
        source=(root/path).read_text(encoding="utf-8")
        description=""
        deps=set()
        if path.endswith(".py"):
            deps,description=py_dependencies(path,source,modules)
        elif path.endswith((".ts",".tsx",".css")):
            deps=ts_dependencies(path,source,names)
        elif path.endswith(".rs"):
            deps=rust_dependencies(path,source,names)
        nodes[path]={"scope":scope(path),"lines":len(source.splitlines()),"description":description[:160],
                     "symbols":source_symbols(path,source)}
        edges.update((path,target,"import") for target in deps if target!=path)
    edges.update((a,b,kind) for a,b,kind in DECLARED if a in names and b in names)
    return {"version":1,"nodes":nodes,"edges":[{"from":a,"to":b,"kind":kind} for a,b,kind in sorted(edges)]}


def render(data):
    scopes=Counter(n["scope"] for n in data["nodes"].values())
    lines=[
        "# Axon file relationship index", "",
        "Generated by `python scripts/code_map.py`. Start here, not with the full source tree.",
        "This is a static relationship inventory, not a runtime call graph. Import edges point from caller/importer to dependency.",
        "Dynamic wiring is explicitly labelled; computed imports, framework registration, test fixtures and shell commands may have additional dependencies.", "",
        "## Architecture overview", "", "```mermaid", "flowchart LR",
        '  ui["React UI / stores"] --> client["LocalClient / nativeRequests"]',
        '  desktop["Tauri sidecar / runtime"] --> backend["FastAPI lifespan"]',
        '  client --> backend',
        '  backend --> transport["Transport / access / socket peer"]',
        '  backend --> graph["Graph / GraphService"]',
        '  transport --> graph',
        '  graph --> model["Model router / providers"]',
        '  graph --> coder["Coder / trusted process"]',
        '  graph --> reader["Reader / document tools"]',
        '  graph --> registry["Skill registry"]',
        '  registry -. "explicit activation" .-> media["Media skill"]',
        '  registry -. "explicit activation" .-> github["GitHub skill"]',
        '  github --> git["GitHub session / worktree"]',
        '  backend --> ssh["SSH setup / profile / storage"]',
        '  graph --> audit["SQLite / audit"]',
        "```", "",
        "## Open only the relevant scope", "",
        f"Indexed **{len(data['nodes'])} files**, **{len(data['edges'])} direct/declared relationships**. Full machine-readable [graph](code-map.json).", "",
        "| Scope | Files |", "| --- | ---: |",
    ]
    lines.extend(f"| `{group}` | {count} |" for group,count in sorted(scopes.items()))
    lines += ["", "## Bounded lookup (no model or network calls)", "",
              "- `python scripts/code_map.py --scope backend/agents` — list a compact scope.",
              "- `python scripts/code_map.py --path backend/app/agents/graph.py` — symbol line ranges, direct dependencies and consumers.",
              "- `python scripts/code_map.py --path backend/app/agents/graph.py --mermaid` — focused file relationship diagram.",
              "- `python scripts/code_map.py --path src/api/client.ts --limit 20` — widen only when needed.",
              "- `python scripts/code_map.py --check` — fail CI if the checked-in index is stale.",
              "", "Scope and path queries read the generated index only. They never dump source contents; Python symbol ranges and TypeScript/Rust declaration starts help open only relevant lines. Default output is capped at 12 symbol locations and 12 rows per direction; use a precise path before opening source files.",
              "", "## Coverage and limits", "",
              "Includes Python sources, TypeScript/TSX/CSS, Rust modules, CI workflows, tests, scripts and selected manifests/configuration. Excludes dependencies, lockfiles, generated builds, runtime workspaces, private keys and local databases. Python uses AST; TypeScript and Rust use conservative static import/module matching. Declared boundary edges are curated. Test coverage is not inferred merely from a matching filename.", ""]
    return "\n".join(lines)


def serialized(data):
    # One record per line makes diffs local to changed paths and avoids bloated
    # indentation around symbol lists. Consumers still use ordinary JSON.
    def compact(value):
        return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    nodes=",\n".join("    "+compact(path)+": "+compact(node) for path,node in sorted(data["nodes"].items()))
    edges=",\n".join("    "+compact(edge) for edge in data["edges"])
    return '{\n  "version": 1,\n  "nodes": {\n'+nodes+'\n  },\n  "edges": [\n'+edges+'\n  ]\n}\n'


def read_index(root):
    return json.loads((root/JSON_PATH).read_text(encoding="utf-8"))


def neighbors(data,path):
    if path not in data["nodes"]:
        raise ValueError("Unknown indexed path; use --scope or regenerate.")
    return ([e for e in data["edges"] if e["from"]==path],
            [e for e in data["edges"] if e["to"]==path])


def query(data,path,group,limit,mermaid=False):
    if group:
        rows=[(p,n) for p,n in data["nodes"].items() if n["scope"]==group]
        if not rows:
            raise ValueError("Unknown scope; see docs/FILE_RELATIONSHIPS.md.")
        return "\n".join([f"{group}: {len(rows)} files (showing {min(limit,len(rows))})"]+
                         [f"{p} ({n['lines']} lines)" for p,n in rows[:limit]])
    outgoing,incoming=neighbors(data,path)
    n=data["nodes"][path]
    if mermaid:
        nodes={path:"n0"}
        selected=outgoing[:limit]+incoming[:limit]
        for e in selected:
            for p in (e["from"],e["to"]):
                if p not in nodes: nodes[p]=f"n{len(nodes)}"
        lines=["flowchart LR"]+[f'  {identifier}["{p}"]' for p,identifier in nodes.items()]
        lines += [f"  {nodes[e['from']]} -->|{e['kind']}| {nodes[e['to']]}" for e in selected]
        return "\n".join(lines)
    lines=[f"{path} ({n['lines']} lines) | {n['scope']}", n["description"]]
    symbols=n.get("symbols",[])
    if symbols:
        lines.append(f"Symbols: {len(symbols)} (showing {min(limit,len(symbols))})")
        for sym in symbols[:limit]:
            end=sym.get("end")
            lines.append(f"  {sym['name']} : {sym['line']}"+(f"–{end}" if end else ""))
    for title,rows,key in (("Depends on",outgoing,"to"),("Used by",incoming,"from")):
        lines.append(f"{title}: {len(rows)} (showing {min(limit,len(rows))})")
        lines.extend(f"  {e[key]} [{e['kind']}]" for e in rows[:limit])
    return "\n".join(lines)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--path")
    mode.add_argument("--scope")
    parser.add_argument("--limit",type=int,default=12)
    parser.add_argument("--mermaid",action="store_true")
    args=parser.parse_args(argv)
    if not 1<=args.limit<=50: parser.error("--limit must be 1–50")
    if args.mermaid and not args.path: parser.error("--mermaid requires --path")
    if args.path or args.scope:
        try: print(query(read_index(ROOT),args.path,args.scope,args.limit,args.mermaid))
        except (OSError,ValueError) as exc: parser.error(str(exc))
        return 0
    data=build(ROOT)
    outputs={JSON_PATH:serialized(data),DOC_PATH:render(data)}
    stale=[]
    for name,value in outputs.items():
        target=ROOT/name
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8")!=value: stale.append(name)
        else:
            target.write_text(value,encoding="utf-8",newline="\n")
    if stale:
        print("Stale code map: "+", ".join(stale)+"; run python scripts/code_map.py")
        return 1
    print(f"Code map {'verified' if args.check else 'generated'}: {len(data['nodes'])} files, {len(data['edges'])} relationships.")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
