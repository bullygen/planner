import {reportLine,template,type Input} from './analysis.ts';

export const linkFile='.aps-editor/inputs.json';
export type Links=Record<string,{chosen:Record<string,Input>;bytes:number}>;
export function setLinks(links:Links,path:string,chosen:Record<string,Input>,bytes:number) {
  const next={...links};
  if(Object.keys(chosen).length)next[path]={chosen,bytes};
  else delete next[path];
  return serialize(next);
}

export function serialize(links:Links){
  return Object.keys(links).length ? JSON.stringify(links,null,2)+'\n' : null;
}

export function insertion(text:string, alias:string, call:string, from:number,to:number){
  const name=call.split('(')[0];
  const marker="output_path('report').write_text(";
  const report=text.lastIndexOf(marker);
  if(report>=0 && text.includes('def summary(value):') && text.includes('report = {}')){
    return {from:report,to:report,insert:reportLine(alias,call)+'\n'};
  }
  const hasImport=text.split('\n').some(row=>row.startsWith('from planner.client.script import ') &&
    row.slice('from planner.client.script import '.length).split(',').some(key=>key.trim()===name));
  if(!text.trim())return {from:0,to:text.length,insert:template([reportLine(alias,call)])};
  // Leave the shebang, coding declaration, module docstring and future imports first.
  const comments=/^(?:[ \t]*(?:#.*)?\n)*/;
  const docstring=/^[rRuU]?(?:"{3}[\s\S]*?"{3}|'{3}[\s\S]*?'{3}|"[^"\n]*"|'[^'\n]*')[ \t]*\n/;
  const future=/^(?:[ \t]*(?:#.*|from __future__ import .*)?\n)*/;
  let position=0;
  for(const pattern of [comments,docstring,future])
    position+=pattern.exec(text.slice(position))?.[0].length??0;
  const imports=hasImport?'':'from planner.client.script import '+name+'\n';
  return {from,to,insert:call,imports,position:Math.min(position,from)};
}
