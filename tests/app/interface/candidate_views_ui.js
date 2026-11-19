/* Другой прибор использует таблицу кандидатов без полей орбиты или SOAP. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const source=B.toString(G.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);new Function(source);
function check(x,message){if(!x)throw new Error(message);}
const node=(tag,text)=>({tag,text,children:[],append(...items){this.children.push(...items);},replaceChildren(){this.children=[];},closest(){return {};},focus(){}});
const nodes={},$=key=>nodes[key]||(nodes[key]=node('div'));
const button=(label,click)=>Object.assign(node('button',label),{click});
const state={selected:{type:'CandidateSearchResult',format_id:'laboratory-positions-1.0',parameters:{step:2},candidates:Array.from({length:101},(_,i)=>({id:i,position_mm:i/10}))},catalogue:{data_views:{'laboratory-positions-1.0':{title:'Положения',columns:[{label:'Позиция, мм',path:'position_mm'}],selection:{task:'choose_position',attributes:{index:{row:'id'},step:{object:'parameters.step'}}}}}}};
const section=source.slice(source.indexOf('function renderCandidates('),source.indexOf('function renderOperations('));
const render=new Function('$','node','button','state','formatMetric','canWrite','operationInputAllowed','json','refreshConfigurationHelp',section+';return renderCandidates;')($,node,button,state,String,()=>true,()=>true,JSON.stringify,()=>{});
render();check(!$('candidates-panel').hidden,'Generic format view');check($('candidates-title').textContent==='Положения','Title from plugin');check($('candidates-rows').children.length===100,'At most 100 DOM rows');
$('candidates-rows').children[3].children[1].children[0].click();
const args=JSON.parse($('operation-attributes').value);check(args.task==='choose_position'&&args.index===3&&args.step===2,'Declarative selection from row and input');
$('candidates-pages').children[0].click();check($('candidates-rows').children.length===1,'Page continuation');
state.selected.format_id='unknown';render();check($('candidates-panel').hidden,'Unknown format has no guessed physical view');
print('Candidate views GUI: PASS');
