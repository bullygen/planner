'use strict';
const fs=require('fs'),assert=require('assert');
const install=new Function(fs.readFileSync(process.argv[2],'utf8').replace('export function install','function install')+';return install;')();
function node(tag,text){return {tag,text,children:[],dataset:{},value:'',hidden:false,disabled:false,
 append(...items){this.children.push(...items);},replaceChildren(...items){this.children=items;}};}
const nodes={},$=id=>nodes[id]??=node('div'),state={projectId:'one'};
const requests=[];let writable=true;
const button=(text,action)=>({...node('button',text),action});
const view=install({$,state,node,button,bind:(id,action)=>$(id).action=action,canWrite:()=>writable,
 formatMetric:String,runOperation:async(...args)=>requests.push(args)});
const row={values:{time:0},objectives:{exposure:0},objective_units:{exposure:'s'}};
const result={type:'OptimizationResult',name:'saved',mode:'extrema',results:{'system_design':{
 front:[row],evaluation_count:2,feasible_count:1,objective_units:{exposure:'s'}}},provenance:{system_design:{
 variables:[{name:'time'}],descriptions:{time:{unit:'s'}},objectives:[{name:'exposure',direction:'max'}]}}};
const choice=()=>$('optimization-rows').children[0].children.at(-1).children[0].children[0];
async function run(){
 view.renderScience(result);assert(!$('optimization-results').hidden);
 assert($('optimization-head').children.some(item=>item.text==='time, s'));
 assert.strictEqual($('optimization-rows').children[0].children[1].text,'0');
 await choice().action();assert.deepStrictEqual(requests[0],['select_experiment_design','saved',{index:0,objective:'system_design'}]);
 const old=choice();view.renderSelection({type:'DataProduct'});await old.action();assert.strictEqual(requests.length,1);
 view.renderScience(result);const fromOtherProject=choice();state.projectId='two';await fromOtherProject.action();assert.strictEqual(requests.length,1);
 writable=false;view.renderScience(result);assert(choice().disabled);
 view.renderScience({...result,results:{},mode:'pareto'});assert($('optimization-summary').textContent.includes('не загружена'));
 assert(!$('optimization-summary').textContent.includes('Допустимых точек для выбора нет'));
 assert.strictEqual(view.operationAllowed('select_experiment_design',result),false);
 const system={type:'DataProduct',format_id:'experiment-system-1.0',data:{optimization:{variables:[]}}};
 assert.deepStrictEqual(view.operationAttributes('optimize_experiment_system',system),{});
 console.log('Optimization results and exact selection: passed');
}
run().catch(error=>{console.error(error);process.exitCode=1;});
