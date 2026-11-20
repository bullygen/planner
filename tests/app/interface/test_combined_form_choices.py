"""Общее меню условий показывает наблюдения и передачи и убирает удалённые ID."""

import subprocess
from pathlib import Path


def test_combined_choices_refresh_from_both_collections():
    script = Path("src/app/web/src/input-model.js").resolve()
    program = r"""
import assert from 'node:assert';
import {pathToFileURL} from 'node:url';
const {inputModel:InputFormEditor}=await import(pathToFileURL(process.argv[1]).href);
const context={InputFormEditor};
const rule={'x-options-from':{paths:[['data','observations'],['data','transfers']],value:'id'}};
const input={data:{observations:[{id:'observe'}],transfers:[{id:'send'}]}};
assert.strictEqual(JSON.stringify(context.InputFormEditor.choices(input,rule).map(row=>row.value)),JSON.stringify(['observe','send']));
input.data.observations=[];
assert.strictEqual(JSON.stringify(context.InputFormEditor.choices(input,rule).map(row=>row.value)),JSON.stringify(['send']));
delete input.data.transfers;assert.strictEqual(context.InputFormEditor.choices(input,rule).length,0);
"""
    subprocess.run(["node", "--input-type=module", "-e", program, str(script)], check=True)
