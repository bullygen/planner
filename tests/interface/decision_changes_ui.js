/* Общие изменения решений: null != отсутствие, постраничный DOM и любой прибор. */
'use strict';
const G=imports.gi.GLib,B=imports.byteArray;
const source=B.toString(G.file_get_contents('src/app/backend/aps_app/ui/app.js')[1]);new Function(source);
function check(x,message){if(!x)throw new Error(message);}
const node=(tag,text)=>({tag,text,children:[],handlers:{},append(...items){this.children.push(...items);},replaceChildren(){this.children=[];},addEventListener(name,fn){this.handlers[name]=fn;}});
const panel=node('div');
const section=source.slice(source.indexOf('function renderDecisionChanges('),source.indexOf('function renderScience('));
const render=new Function('$','node',section+';return renderDecisionChanges;')(()=>panel,node);
const entries=Array.from({length:101},(_,i)=>({path:['value',i],before_present:true,before:null,after_present:false,after:null,unit:null}));
render({type:'PlanEvaluation',provenance:{decision_changes:{entries,compared_fields:101}}});
check(!panel.hidden&&panel.children[1].children.length===101,'Only 100 rows and header');
check(panel.children[1].children[1].children[1].text==='null','Explicit null');
check(panel.children[1].children[1].children[2].text==='Отсутствует','Missing differs from null');
panel.children[2].children[0].handlers.click();
check(panel.children[1].children.length===2,'Second page');
render({type:'PlanEvaluation'});check(panel.children[0].text.includes('не сохранено'),'Missing audit never becomes zero');
print('Decision changes GUI: PASS');
