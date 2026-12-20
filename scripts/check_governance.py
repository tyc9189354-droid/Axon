"""Offline governance sanity check; no application dependencies."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
DOCS = (
    "README.md", "AGENTS.md", "docs/ARCHITECTURE.md", "docs/TASKS.md",
    "docs/DECISIONS.md", "docs/CHANGELOG.md", "docs/CI.md",
)
REQUIRED = (*DOCS, "docs/spec.md", ".gitignore",
            ".github/workflows/governance.yml",
            ".github/pull_request_template.md", "scripts/check_governance.py")
STATUSES = {"READY", "TODO", "ACTIVE", "REVIEW", "BLOCKED", "DONE"}


def validate(root: Path) -> list[str]:
    errors = []
    for name in REQUIRED:
        path = root / name
        if not path.is_file() or not path.stat().st_size:
            errors.append(f"Missing or empty: {name}")
    for name in DOCS:
        path = root / name
        if not path.is_file():
            continue
        for target in re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith(("mailto:", "#")):
                continue
            relative = target.split("#", 1)[0]
            resolved = (path.parent / relative).resolve()
            if not resolved.is_relative_to(root.resolve()) or not resolved.exists():
                errors.append(f"{name}: invalid local link {target}")

    tasks = {}
    board = root / "docs/TASKS.md"
    if board.is_file():
        for line in board.read_text(encoding="utf-8").splitlines():
            if not re.match(r"^\|\s*AX-", line):
                continue
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) != 6:
                errors.append(f"Malformed task row: {line}")
                continue
            task, phase, status, owner, depends, acceptance = cells
            if not re.fullmatch(r"AX-\d{3}", task) or task in tasks:
                errors.append(f"Invalid or duplicate task ID: {task}")
                continue
            if status not in STATUSES or not phase.isdigit() or not owner or not acceptance:
                errors.append(f"Invalid task fields: {task}")
            dependencies = [] if depends == "-" else [item.strip() for item in depends.split(",")]
            tasks[task] = (status, dependencies)
        if not tasks:
            errors.append("Task board contains no task rows")

    for task, (status, dependencies) in tasks.items():
        for dependency in dependencies:
            if dependency not in tasks:
                errors.append(f"{task}: unknown dependency {dependency}")
            elif status in {"READY", "ACTIVE", "REVIEW", "DONE"} and tasks[dependency][0] != "DONE":
                errors.append(f"{task}: dependency {dependency} is not DONE")

    visiting, visited = set(), set()

    def visit(task):
        if task in visiting:
            errors.append(f"Dependency cycle at {task}")
            return
        if task in visited or task not in tasks:
            return
        visiting.add(task)
        for dependency in tasks[task][1]:
            visit(dependency)
        visiting.remove(task)
        visited.add(task)

    for task in tasks:
        visit(task)
    return errors


if __name__ == "__main__":
    issues = validate(ROOT)
    if issues:
        print("\n".join(issues), file=sys.stderr)
        sys.exit(1)
    print("Governance validation passed (documents and task dependencies only).")
