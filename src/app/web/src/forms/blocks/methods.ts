import {editParameters,type Step} from '../../workflow/graph.ts';
import type {RJSFSchema} from '@rjsf/utils';

type Model=Record<string,any>;

// A joint program is not owned by an arbitrary one of its physical inputs.
export function methodInput(source:string|undefined,bindings:Record<string,string>,steps:Record<string,Step>,items:Record<string,Model>={}){
  if(!source)return;
  const step=steps[source];
  const alias=step?.operation==='prepare'?step.obj?.slice(1):source;
  if(!alias)return;
  const item=items[bindings[alias]];
  if(item?.type==='ExperimentIntent')return item;
  if(step?.operation!=='prepare'||item?.format_id!=='experiment-system-1.0')return;
  const names=new Set<string>(item.data.model_bindings?.map((row:Model)=>row.input_ref));
  if(names.size===1){
    const model=items[Array.from(names)[0]];
    if(model?.type==='ExperimentIntent')return model;
  }
}

export function updateParameters(model:Model,id:string,parameters:Model){
  const scene=model.snapshot,config=scene.config;
  return {...model,snapshot:{...scene,config:{...config,module_parameters:{...config.module_parameters,[id]:parameters}}}};
}

export function trainingMethod(args:Model,model?:Model):string{
  return args.module || model?.snapshot?.config?.training_module || '';
}

export function trainingChange(step:Step,chosen:string,model?:Model){
  const previous=trainingMethod({...step.attributes,...step},model);
  const next=trainingMethod({module:chosen},model);
  return editParameters(step,{module:chosen||undefined,...(previous!==next?{parameters:undefined}:{})});
}

export function rowsOf(rule:RJSFSchema){
  const item=rule.type==='array'?rule.items:rule.type==='object' && !rule.properties?rule.additionalProperties:null;
  if(!item||typeof item!=='object'||Array.isArray(item))return;
  if(['number','integer','string'].includes(String(item.type)))return rule.type==='array'?'array':'map';
}
