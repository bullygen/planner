"""Read the observing recipe as an independent browser-test oracle; never create a project."""
import ast
import gzip
import json
from pathlib import Path
import sys

sources={'S01':'11','S02':'13','S03':'14','S04':'16','S05':'09','S06':'18','S07':'19','S08':'17','S09':'15'}
collection=sys.argv[1]
case=collection.split('-',1)[0]
text=next(Path('tutorials/scenarios').glob(sources[case]+'_*.py')).read_text()
fn=next(node for node in ast.parse(text).body if getattr(node,'name',None)=='run_experiment')
lines=text.splitlines(); nodes={}; ports={}; steps=[]
for statement in fn.body:
    if not isinstance(statement,ast.Assign) or not isinstance(statement.value,ast.Call):continue
    dest=statement.targets[0].id
    obj=statement.value
    if not isinstance(obj.func,ast.Attribute) or not isinstance(obj.func.value,ast.Name):continue
    if obj.func.value.id=='project' and obj.func.attr=='get_item':
        ports[dest]=ast.literal_eval(obj.args[0]);nodes[dest]=dest;continue
    if obj.func.value.id!='planner':continue
    marker=lines[statement.lineno-2].strip()
    if not marker.startswith('# aps:node '):continue
    key=marker.split()[-1]; params={}; links={}
    for arg in obj.keywords:
        if isinstance(arg.value,ast.Name) and arg.value.id in nodes:links[arg.arg]=nodes[arg.value.id]
        else:params[arg.arg]=ast.literal_eval(arg.value)
    steps.append({'id':key,'op':obj.func.attr,'task':params.pop('task',None),'obj':nodes[obj.args[0].id],'params':params,'links':links})
    nodes[dest]=key
bundle=json.loads(gzip.decompress(Path('src/app/backend/projects/scenario_inputs',case+'.json.gz').read_bytes()))
project=bundle['project'] if case==collection else bundle['variants'][collection]
items=project['items']
print(json.dumps({'ports':ports,'steps':steps,'worlds':{name:item['data'] for name,item in items.items() if item.get('format_id')=='experiment-system-1.0'},
                  'inputs':[name for name,item in items.items() if item.get('format_id')!='experiment-system-1.0']},ensure_ascii=False))
