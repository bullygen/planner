import test from 'node:test';
import assert from 'node:assert/strict';
import {arrange} from '../../../src/app/web/src/workflow/board-layout.ts';

test('distribute measured cards with equal gaps and leave endpoints in place',()=>{
  const cards=[100,10,300].map((x,i)=>({id:String(i),position:{x,y:i},measured:{width:[80,30,20][i],height:20}}));
  assert.deepEqual(arrange(cards,'x',true),{'1':{x:10,y:1},'0':{x:130,y:0},'2':{x:300,y:2}});
  assert.equal(cards[0].position.x,100);
  assert.deepEqual(arrange(cards,'y',false)['2'],{x:300,y:0});
});

test('aligning cards on the same row leaves both visible',()=>{
  const cards=[100,330].map((x,i)=>({id:String(i),position:{x,y:50},measured:{width:180,height:100}}));
  const result=arrange(cards,'x',false);
  assert.equal(result['0'].x,result['1'].x);
  assert.ok(result['1'].y>=result['0'].y+100);
});
