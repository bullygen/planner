import assert from 'node:assert/strict';
import test from 'node:test';
import {EditorState} from '../../../src/app/web/node_modules/@codemirror/state/dist/index.js';
import {foldable} from '../../../src/app/web/node_modules/@codemirror/language/dist/index.js';
import {fileLanguage,sameIndent} from '../../../src/app/web/src/workspace/editor/folding.ts';

function open(path:string, doc:string) {
  return EditorState.create({doc, extensions:[fileLanguage(path), EditorState.lineSeparator.of(doc.includes('\r\n')?'\r\n':'\n')]});
}

function range(state:EditorState, number:number) {
  const {from,to} = state.doc.line(number);
  return foldable(state, from, to);
}

test('multiline world calls fold independently of the following source',()=>{
  const state=open('world.py', "world.component(\n\tname='receiver',\n\tdata={\n\t\t'gain': 12,\n\t},\n)\nworld.source(name='N1')");
  assert.deepEqual(range(state,1),{from:state.doc.line(1).to,to:state.doc.line(6).from});
  assert.deepEqual(range(state,3),{from:state.doc.line(3).to,to:state.doc.line(5).from+1});
  assert.equal(range(state,7),null);
});

test('JSON arrays and objects fold independently even with no indentation',()=>{
  const state=open('world_inputs.json','{\n"sources": [\n{"name":"K1"}\n]\n}');
  assert.deepEqual(range(state,1),{from:state.doc.line(1).to,to:state.doc.line(5).from});
  assert.deepEqual(range(state,2),{from:state.doc.line(2).to,to:state.doc.line(4).from});
});

test('one visible level groups tab and space indents, leaves siblings and line endings intact',()=>{
  const text="def model():\r\n\tworld.first(\r\n\t\tvalue=1,\r\n\t)\r\n\r\n    world.second(\r\n        value=2,\r\n    )\r\n    return world";
  const state=open('world.py',text);
  const cursor=state.update({selection:{anchor:state.doc.line(2).from}}).state;
  assert.deepEqual(sameIndent(cursor),[range(state,2),range(state,6)]);
  assert.equal(cursor.sliceDoc(), text);
  assert.equal(range(state,5),null);
  const changed=state.update({changes:{from:state.doc.line(3).from,insert:'\r\n'}}).state;
  assert.equal(range(changed,2)?.to,changed.doc.line(5).from+1);
});

test('fold regions end before adjacent blocks and survive large unparsed files',()=>{
  const state=open('world.py', "def world():\n"+"    model(\n        gain=2,\n    )\n".repeat(1500)+"\nmain()");
  assert.equal(range(state,1)?.to,state.doc.line(4501).to);
  assert.deepEqual(range(state,4499),{from:state.doc.line(4499).to,to:state.doc.line(4501).from+4});
  assert.equal(range(open('notes.txt','Title\n    content'),1),null);
});

test('the long opening comment in world.py has one fold marker and keeps the first statement visible',()=>{
  const state=open('world.py','# Ознакомьтесь с опытом\n# Время UTC\n# Расстояние, км\n\nworld.component(\n    gain=1,\n)');
  assert.deepEqual(range(state,1),{from:state.doc.line(1).to,to:state.doc.line(3).to});
  assert.equal(range(state,2),null);
  assert.equal(range(state,3),null);
});
