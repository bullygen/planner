"""Создать обработку полями, выбрать её в составе и запустить обычную очередь."""

from copy import deepcopy
import subprocess

from fastapi.testclient import TestClient
from antenna.system_program_cases import observing_system

from mission_planner.adapters.web.api import create_app
from mission_planner.app.job_manager import JobManager
from mission_planner.app.run_controller import execute_job
from mission_planner.plugins.science_channels import read_channel_result


def test_forms_create_and_bind_workflow_then_execute_it_through_http(tmp_path):
    planner, _, system = observing_system()
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name, planner.project)
    app.state.auth.create_user('operator', 'workflow-form-password', 'planner', bootstrap=True)
    with TestClient(app, base_url='https://testserver') as client:
        login = client.post('/api/session/login', json={'username':'operator','password':'workflow-form-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        view = next(item for item in catalogue['web_extensions'] if item['name'] == 'processing')
        assert client.get(view['module']).status_code == 200
        form = catalogue['input_forms']['analysis_workflow']
        value = deepcopy(form['draft']); value['name'] = 'saved-processing'
        root = '/api/projects/' + planner.project.name
        def configure(entity, form_name):
            return client.post(root + '/operations/configure', json={
                'fingerprint':client.get(root).json()['fingerprint'],
                'attributes':{'entity':entity,'input_form':form_name}})
        saved = configure(value, 'analysis_workflow')
        assert saved.status_code == 200, saved.text
        draft = system.to_dict(); draft['name'] = 'composition-before-program'
        draft['data']['observations'] = []
        draft['data']['workflow_ref'] = value['name']
        saved_draft = configure(draft, 'experiment_system')
        assert saved_draft.status_code == 200, saved_draft.text
        experiment = system.to_dict(); experiment['name'] = 'with-processing'
        experiment['data']['workflow_ref'] = 'missing'
        before = client.get(root).json()['fingerprint']
        rejected = configure(experiment, 'experiment_system')
        assert rejected.status_code == 400 and rejected.json()['code'] == 'SYSTEM_WORKFLOW_MISSING'
        assert client.get(root).json()['fingerprint'] == before
        experiment['data']['workflow_ref'] = value['name']
        saved = configure(experiment, 'experiment_system')
        assert saved.status_code == 200, saved.text
        response = client.post(root + '/operations/run_task', json={
            'object_name':experiment['name'],'fingerprint':client.get(root).json()['fingerprint'],
            'attributes':{'task':'evaluate_experiment_system','repair_limit':0}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
    jobs = JobManager(app.state.store)
    claim = jobs.claim(kind='worker',job_id=job['id'])
    execute_job(app.state.store.root,job['id'],claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final['error']
    project = app.state.store.open(planner.project.name)
    evaluation = project.get_item(final['result_name'])
    workflow = evaluation.provenance['system_workflow']
    assert evaluation.feasible and workflow['status'] == 'COMPLETE'
    output = workflow['outputs']['analysis']
    assert output['placeholder'] is True
    assert read_channel_result(project.get_item(output['name']))['workflow_status'] == 'COMPLETE'
    assert project.get_item('saved-processing').steps == value['steps']


def test_channel_view_reads_saved_data_and_discards_late_response():
    code = r'''
import fs from 'node:fs';import assert from 'node:assert/strict';
const {install}=await import('data:text/javascript;base64,'+Buffer.from(fs.readFileSync('src/mission_planner/plugins/science/ui/processing.js','utf8')).toString('base64'));
class Node {constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];}append(...v){this.children.push(...v);}replaceChildren(...v){this.children=v;}}
const elements=Object.fromEntries(['processing-result','processing-result-status','processing-result-rows'].map(x=>[x,new Node('div')]));
const value={type:'DataProduct',format_id:'science-channel-result-1.0',name:'report'};
const state={selected:value,projectId:'project',project:{items:{data:{},science:{}}},catalogue:{engines:[]}};
const calls=[],selected=[];
const report={channels:[{channel_id:'Основной',observation:'ariadna_nominal',science:'workflow_science',workflow_placeholder:true,status:'NOT_AVAILABLE',dataset_name:'data',science_name:'science'}]};
let resolve;
const host={$:id=>elements[id],state,node:(tag,text)=>new Node(tag,text),button:(text,action)=>Object.assign(new Node('button',text),{action}),
 api:async path=>{calls.push(path);return report;},projectURL:path=>'/project'+path,selectObject:name=>selected.push(name)};
const extension=install(host);assert.equal(extension.defaultTab(value),'science');
await extension.renderScience(value);
assert.equal(calls.length,1);assert(calls[0].endsWith('/tasks/science_channels_view'));
assert(elements['processing-result-status'].textContent.includes('номинальные'));
const row=elements['processing-result-rows'].children[0];
row.children[3].children[0].children[0].action();assert.deepEqual(selected,['data']);
const slow=install({...host,api:()=>new Promise(done=>resolve=done)});
const pending=slow.renderScience(value);state.selected={type:'ExperimentIntent'};
await slow.renderScience(state.selected);resolve(report);await pending;
assert.equal(elements['processing-result'].hidden,true);assert.equal(elements['processing-result-rows'].children.length,0);
assert.equal(extension.metricLabel({fidelity:'workflow_placeholder'},'processed_records'),'Обработано записей');
'''
    subprocess.run(['node','--input-type=module','-e',code],check=True)


def test_reference_choices_and_result_links_are_generic_and_distinguish_placeholder():
    code = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert');
class Node {constructor(tag){this.tagName=tag;this.children=[];this.events={};}append(...items){this.children.push(...items);}replaceChildren(...items){this.children=items;}addEventListener(k,f){this.events[k]=f;}}
const context={structuredClone,document:{createElement:tag=>new Node(tag)}};vm.createContext(context);
for(const file of ['input_form','execution_summary'])vm.runInContext(fs.readFileSync('src/mission_planner/ui/'+file+'.js','utf8'),context);
const form=context.InputFormEditor;
const choices=form.projectEntities({items:{a:{name:'a',type:'PipelineDefinition'},b:{name:'b',type:'ExperimentIntent'}}},['PipelineDefinition']);
assert.deepStrictEqual(Array.from(choices,x=>x.value),['a']);
assert.deepStrictEqual(Array.from(form.engineChoices({engines:[{kind:'science',plugin_id:'x'},{kind:'twin',plugin_id:'y'}]},'science'),x=>x.value),['x']);
const value={type:'PlanEvaluation',feasible:true,schedule:{scenario:{profile:{}}},twin:{success:true,executed_actions:[]},
 provenance:{system_workflow:{status:'COMPLETE',outputs:{analysis:{name:'saved-output',type:'DataProduct',placeholder:true}}}}};
const host=new Node('div'),selected=[];let visible=true;
context.ExecutionSummary.render(host,value,{select:name=>selected.push(name),available:()=>visible});
const all=n=>[n,...n.children.flatMap(all)];
const button=all(host).find(n=>n.tagName==='button');assert(button&&!button.disabled);
button.events.click();assert.deepStrictEqual(selected,['saved-output']);
visible=false;button.events.click();assert.strictEqual(selected.length,1);
assert(all(host).some(n=>n.textContent?.includes('номинальный научный этап')));
const text=context.ExecutionSummary.describe({...value,science:{fidelity:'workflow_placeholder',metrics:{processed_records:1}}}).science;
assert(text.includes('заглушка')&&!text.includes('оценка получена'));
'''
    subprocess.run(['node','-e',code],check=True)
