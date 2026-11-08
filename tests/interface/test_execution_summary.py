"""Нет L3 — не нулевое исполнение; данные берутся из сохранённых подтверждений."""
import subprocess
from pathlib import Path


def test_summary_preserves_unknown_execution_and_counts_only_confirmed_program_goals():
    source=Path('src/mission_planner/ui/execution_summary.js').resolve()
    code=r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={};vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const describe=context.ExecutionSummary.describe;
const input={type:'PlanEvaluation',feasible:false,schedule:{scenario:{profile:{observation:'',science:''},
  provenance:{system_program:{observation_goals:{first:['g1'],second:['g2','support2']}}}}}};
assert.strictEqual(describe(input).completed,null);assert.strictEqual(describe(input).requested,2);
assert(describe(input).science.includes('выключен'));
const partial={...input,twin:{success:false,executed_actions:[{goal_id:'g1'},{goal_id:'g2'}]}};
assert.strictEqual(describe(partial).completed,1);
const full={...input,feasible:true,twin:{success:true,executed_actions:[{goal_id:'g1'},{goal_id:'g2'},{goal_id:'support2'}]}};
assert.strictEqual(describe(full).completed,2);assert.strictEqual(describe(full).feasible,true);
assert(describe({...full,science:{metrics:{data_identifiable:false,posterior_identifiable:true}}}).science.includes('одних данных недостаточно'));
assert.strictEqual(describe({type:'DataProduct'}),null);
'''
    subprocess.run(['node','-e',code,str(source)],check=True)
