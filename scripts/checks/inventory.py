"""Record the checkout, installed entry points and static imports.

Run through scripts/local_check.py. This reads Python syntax, never imports
project modules or executes user programs. Evidence belongs in build/verification.
"""

import argparse
import ast
import hashlib
import importlib.metadata
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.tutorials import entries


def command(*args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=10, check=False)
    return {"command": list(args), "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr}


def imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    relative = path.relative_to(ROOT)
    parts = relative.with_suffix('').parts
    if parts[:3] == ('src', 'app', 'backend'):
        parts = ('src', 'aps_app', *parts[3:])
    module = '.'.join(parts[1:]).removesuffix('.__init__') if parts[0] == 'src' else None
    package = module if path.name == "__init__.py" else (module or "").rpartition(".")[0]
    rows = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            rows.extend({"line": node.lineno, "module": item.name, "names": []} for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            resolved = importlib.util.resolve_name(name, package) if node.level and package else name
            rows.append({"line": node.lineno, "module": resolved, "names": [item.name for item in node.names]})
        elif isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            function = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            if function in {"import_module", "__import__"}:
                rows.append({"line": node.lineno, "dynamic": ast.unparse(node)})
    return {"path": str(relative), "module": module, "imports": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    destination = args.output.resolve()
    if destination.exists():
        raise SystemExit(f"2496_CHECK_RECEIPT_OCCUPIED: Refusing to replace inventory: {destination}")
    destination.mkdir(parents=True)
    tracked = command("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z")["stdout"].split("\0")
    files = [ROOT / name for name in tracked if name and (ROOT / name).is_file()]
    dirty = command("git", "status", "--porcelain=v1", "-uall")
    (destination / "initial-status.txt").write_text(dirty["stdout"])
    (destination / "initial-working.patch").write_text(command("git", "diff", "--binary", "HEAD")["stdout"])
    selected = [path for path in files if path.suffix == ".py" and path.relative_to(ROOT).parts[0]
                in {"src", "tests", "tutorials", "scripts"}]
    graph = [imports(path) for path in selected]
    (destination / "imports.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n")
    versions = {dist.metadata["Name"]: dist.version for dist in importlib.metadata.distributions()}
    tools = {}
    for name in ("git", "node", "npm", "podman", "docker", "cc", "c++"):
        executable = shutil.which(name)
        tools[name] = command(executable, "--version") if executable else {"available": False}
    snapshot = {
        "created_at": datetime.now(UTC).isoformat(), "root": str(ROOT),
        "head": command("git", "rev-parse", "HEAD")["stdout"].strip(),
        "branch": command("git", "branch", "--show-current")["stdout"].strip(),
        "python": sys.version, "executable": sys.executable, "platform": platform.platform(),
        "tools": tools, "distributions": versions,
        "entry_points": [{"group": ep.group, "name": ep.name, "value": ep.value,
                          "distribution": dist.name, "version": dist.version}
                         for dist in importlib.metadata.distributions() for ep in dist.entry_points
                         if ep.value.startswith(("aps_app.", "planner."))
                         or "mission_planner" in ep.value or "planner" in ep.group],
        "files": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in files if path.relative_to(ROOT).parts[0] in {"src", "tests", "tutorials", "scripts"}
                  or path.name in {"pyproject.toml", "setup.py", "AGENTS.md"}},
        "tutorials": sorted(str(path.relative_to(ROOT)) for path in entries(ROOT)),
        "untracked_goal_files": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in (ROOT / "docs/agents/goal").glob("*.md")},
        "limits": {"memory_bytes": 1024**3, "swap_bytes": 0, "cpus": 1, "tasks": 128, "seconds": 60},
    }
    (destination / "checkout.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"head": snapshot["head"], "imports_files": len(graph),
                      "tutorials": len(snapshot["tutorials"]), "output": str(destination)}))


if __name__ == "__main__":
    main()
