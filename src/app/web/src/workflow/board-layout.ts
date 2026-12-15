import type {Node} from '@xyflow/react';
import type {Positions} from './graph.ts';

export function arrange(cards:Pick<Node,'id'|'position'|'measured'>[],axis:'x'|'y',distribute:boolean):Positions {
  if(!cards.length)return {};
  const ordered=[...cards].sort((a,b)=>a.position[axis]-b.position[axis]);
  const size=(card:typeof cards[number])=>axis==='x' ? card.measured?.width??0 : card.measured?.height??0;
  let start=ordered[0].position[axis];
  if(!distribute){
    const across=axis==='x'?'y':'x';
    let free=-Infinity;
    ordered.sort((a,b)=>a.position[across]-b.position[across]);
    return Object.fromEntries(ordered.map(card=>{
      const offset=Math.max(free,card.position[across]);
      free=offset+(card.measured?.[axis==='x'?'height':'width']??0)+16;
      return [card.id,axis==='x'?{x:start,y:offset}:{x:offset,y:start}];
    }));
  }
  // Preserve the outer cards, unless their span is too short to fit the group.
  const occupied=ordered.slice(0,-1).reduce((sum,card)=>sum+size(card),0);
  const gap=Math.max(0,(ordered.at(-1)!.position[axis]-start-occupied)/Math.max(1,ordered.length-1));
  return Object.fromEntries(ordered.map(card=>{
    const point={...card.position,[axis]:start};
    start+=size(card)+gap;
    return [card.id,point];
  }));
}
