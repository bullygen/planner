"""Нет L3 — не нулевое исполнение; данные берутся из сохранённых подтверждений."""
import subprocess
from pathlib import Path


def test_summary_preserves_unknown_execution_and_counts_only_confirmed_program_goals():
    source=Path('src/app/backend/aps_app/ui/execution_summary.js').resolve()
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
const omitted=JSON.parse(JSON.stringify(full));
omitted.schedule.goals={items:{g1:{optional:false},g2:{optional:true},support2:{optional:true}}};
omitted.schedule.actions=[{goal_id:'g1'}];omitted.twin.executed_actions=[{goal_id:'g1'}];
assert.strictEqual(describe(omitted).omitted,1);assert.strictEqual(describe(omitted).completed,1);
omitted.schedule.goals.items.g2.optional=false;assert.strictEqual(describe(omitted).omitted,0);
delete omitted.schedule.goals;assert.strictEqual(describe(omitted).omitted,null);
'''
    subprocess.run(['node','-e',code,str(source)],check=True)


def test_delivery_summary_requires_complete_product_execution_and_explicit_time():
    source = Path('src/app/backend/aps_app/ui/execution_summary.js').resolve()
    code = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const context={};vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context);
const describe=context.ExecutionSummary.describe;
const input={type:'PlanEvaluation',feasible:true,schedule:{scenario:{
  provenance:{system_program:{transfer_goals:{delivery:['contact']}}},
  config:{system_transfers:{delivery:{sender:'spacecraft',transmitter_component_id:'radio',receiver_component_id:'station',delivery_receiver_id:'center',request:{deadline_s:10}}}}}},
  twin:{success:true,executed_actions:[{goal_id:'contact'}],final_state:{transfers:{delivery:{
    status:'DELIVERED',receiver_id:'center',deadline_s:10,sent_bytes:250,
    products:[{status:'DELIVERED',received_at_s:10}]}}}}};
let row=describe(input).transfers[0];
assert.strictEqual(row.confirmed,true);assert.strictEqual(row.receiver,'center');assert.strictEqual(row.station,'station');
assert.strictEqual(row.sent,250);assert.strictEqual(row.arrival,10);
assert.strictEqual(row.sender,'radio');
const copy=()=>JSON.parse(JSON.stringify(input));
let changed=copy();changed.twin.executed_actions=[];
assert.strictEqual(describe(changed).transfers[0].confirmed,false);
changed=copy();changed.twin.payload_refs={executed_actions:'unloaded'};
assert.strictEqual(describe(changed).transfers[0].confirmed,false);
changed=copy();changed.twin.final_state.transfers.delivery.products.push({status:'UNKNOWN',received_at_s:null});
assert.strictEqual(describe(changed).transfers[0].arrival,null);assert.strictEqual(describe(changed).transfers[0].confirmed,false);
changed=copy();let report=changed.twin.final_state.transfers.delivery;
report.status='UNKNOWN';report.sent_bytes=null;report.products=[{status:'UNKNOWN',known_arrival_bound_s:12,time_is_upper_bound:true}];
row=describe(changed).transfers[0];assert.strictEqual(row.sent,null);assert.strictEqual(row.arrival,12);assert(row.upperBound);assert(!row.confirmed);
report.status='LATE';report.products=[{status:'LATE',received_at_s:12}];report.sent_bytes=0;
row=describe(changed).transfers[0];assert.strictEqual(row.sent,0);assert.strictEqual(row.label,'Доставлено с опозданием');assert(!row.confirmed);
changed=copy();changed.twin.final_state={};changed.twin.payload_refs={final_state:'unloaded'};
assert.strictEqual(describe(changed).transfers[0].status,'NOT_LOADED');
delete changed.twin;row=describe(changed).transfers[0];assert.strictEqual(row.status,'NOT_EVALUATED');assert.strictEqual(row.sent,null);
'''
    subprocess.run(['node', '-e', code, str(source)], check=True)
