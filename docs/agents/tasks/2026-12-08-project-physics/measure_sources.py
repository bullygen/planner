"""Measure the Python files opened by the IDE, auxiliary scientific inputs, and preceding tutorials."""

import argparse
import ast
import json
from pathlib import Path
import subprocess

from aps_app.projects.code.physical_sources import canonical_program
from aps_app.projects.inputs.scenarios import SCENARIOS, load


def count(text):
    lines = text.splitlines()
    blanks = sum(not line.strip() for line in lines)
    comments = sum(line.lstrip().startswith("#") for line in lines)
    # Also count the lines required to start each argument or mapping entry separately.
    # Coordinate vectors and table columns remain single scientific values.
    breaks = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call):
            fields = sorted([*node.args, *node.keywords], key=lambda field: (field.lineno, field.col_offset))
            pairs = zip(fields, fields[1:])
        elif isinstance(node, ast.Dict):
            keys = [key if key is not None else val for key, val in zip(node.keys, node.values)]
            pairs = zip(node.values, keys[1:])
        else:
            continue
        for previous, following in pairs:
            if previous.end_lineno == following.lineno:
                breaks.add((following.lineno, following.col_offset))
    return {"lines": len(lines), "code": len(lines) - blanks - comments, "comments": comments,
            "blanks": blanks, "one_field_per_line": len(lines) + len(breaks)}


def measure(scenario):
    _, snapshot, source = load(scenario)
    original = Path("tutorials/scenarios", SCENARIOS[scenario][1])
    program = canonical_program(source, snapshot["project"]["items"].get)
    files = program["files"]
    recorded = {p: count(text) for p, text in files.items() if p.endswith(".py")}
    previous = {}
    for revision in ("c468408", "af9b89ca"):
        text = subprocess.check_output(["git", "show", f"{revision}:{original}"]).decode()
        previous[revision] = count(text)
    tables, metadata = [], []
    for path, text in files.items():
        if not path.endswith("_inputs.json"):
            continue
        data = json.loads(text)
        inputs = data.pop("project_inputs", {})
        if inputs:
            tables.append(json.dumps(inputs, ensure_ascii=False, indent=2))
        metadata.append(json.dumps(data, ensure_ascii=False, indent=2))
    external = snapshot["files"]
    return {
        "scenario": scenario,
        "authors": recorded,
        "previous": previous,
        "input_metadata_lines": sum(len(text.splitlines()) for text in metadata),
        "other_scientific_input_lines": sum(len(text.splitlines()) for text in tables),
        "other_scientific_input_bytes": sum(len(text.encode()) for text in tables),
        "external_files": len(external),
        "external_bytes": sum(item["size_bytes"] for item in external.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", nargs="*", default=list(SCENARIOS))
    for scenario in parser.parse_args().scenarios:
        print(json.dumps(measure(scenario), ensure_ascii=False), flush=True)
