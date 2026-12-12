const assert = require('node:assert/strict');
const test = require('node:test');
const {WorkspaceClient} = require('../../../src/app/ide_extension/client.cjs');

test('an unchanged private preview returns no document or error', async () => {
  const calls = [];
  const client = new WorkspaceClient({origin:'http://localhost',project:'aps_'+'a'.repeat(32),
    workspace:'b'.repeat(32),token:'aps_private'}, async (url, options) => {
    calls.push([new URL(url), options.method]);
    return new Response(null, {status:204});
  });
  const base = {graph_name:'observation',base_revision:'a',head_commit:'b'};
  assert.equal(await client.readPreview(base, 4), null);
  const [url, method] = calls[0];
  assert.equal(method,'GET');
  assert.equal(url.searchParams.get('side'),'editor');
  assert.equal(url.searchParams.get('after'),'4');
  assert.equal(url.searchParams.get('graph_name'),'observation');
});

test('Monaco reflects a board edit and preserves independent typing and the saved file', async () => {
  const { installPreview, gitBlob } = require('../../../src/app/ide_extension/live-preview.cjs');
  const listeners = {}, subscriptions = [], sent = [], compared = [];
  const register = key => fn => { listeners[key] = fn; return { dispose() {} }; };
  const doc = { uri: {scheme:'file',path:'/workspace/workflow.py'}, text:'exposure = 1\n', version:1,
    isDirty:false, getText() { return this.text; }, positionAt(offset) { return offset; } };
  const original = doc.text;
  const editor = {document:doc, labels:[],setDecorations(type, ranges) {
    for (const range of ranges) if (range.renderOptions?.after) this.labels.push(range.renderOptions.after.contentText);
  }};
  const permission = {autoSave:'off'};
  const vscode = {
    WorkspaceEdit: class { replace(uri,range,text) { this.edit = {range,text}; } },
    ThemeColor: class {}, Range: class {constructor(start,end){this.start=start;this.end=end;}},
    window:{ visibleTextEditors:[editor], onDidChangeVisibleTextEditors:register('visible'),
      createTextEditorDecorationType:()=>({dispose(){}}),showInformationMessage:async()=> 'Сравнить' },
    workspace:{ textDocuments:[doc], onDidChangeTextDocument:register('change'),onDidSaveTextDocument:register('save'),
      onDidCloseTextDocument:register('close'),getConfiguration:()=>({get:()=>permission.autoSave}),
      async applyEdit({edit:{range,text}}) {
        doc.text=doc.text.slice(0,range.start)+text+doc.text.slice(range.end);
        doc.version++;doc.isDirty=true;listeners.change({document:doc,contentChanges:[{text}]});return true;
      } },
  };
  const state = {graph_name:'exposure',head_commit:'head',base_revision:'first',files:{'workflow.py':{git_blob:gitBlob(original)}}};
  const event = (cursor, text) => ({cursor,status:'ready',files:{'workflow.py':text}});
  let next = event(1,'exposure = 2\n'), online = true;
  const client = { base:'ws', async readPreview(){const value=next;next=null;return value;},
    async sendPreview(base,change){sent.push(change);} };
  const until = async predicate => {
    const end=Date.now()+3200;
    while (!predicate() && Date.now()<end) await new Promise(resolve=>setTimeout(resolve,25));
    assert.ok(predicate());
  };
  installPreview(vscode,{subscriptions},{session:()=>online ? {client,state} : undefined,current:value=>value===state,
    busy:()=>false, path:()=> 'workflow.py',document:async()=>doc,compare:async(name,uri,text)=>compared.push(text)});
  try {
    listeners.visible();
    await until(()=>doc.text==='exposure = 2\n');
    assert.equal(doc.isDirty,true);
    assert.deepEqual(sent,[]);
    next={cursor:2,status:'clear'};
    listeners.visible();
    await until(()=>doc.text===original);
    assert.deepEqual(sent,[]);
    next=event(3,'exposure = 2\n');
    listeners.visible();
    await until(()=>doc.text==='exposure = 2\n');
    // Disconnect while the normal Python buffer is open in a background tab.
    vscode.window.visibleTextEditors=[];
    online=false;
    listeners.visible();
    await until(()=>doc.text===original);
    vscode.window.visibleTextEditors=[editor];
    online=true;
    permission.autoSave='afterDelay';
    next=event(4,'exposure = 5\n');
    listeners.visible();
    await until(()=>editor.labels.some(label=>label.includes('exposure = 5')));
    assert.equal(doc.text,original);
    permission.autoSave='off';
    doc.text='exposure = 3\n# пользователь\n';doc.isDirty=true;doc.version++;
    listeners.change({document:doc,contentChanges:[{text:doc.text}]});
    await until(()=>sent.some(change=>change.files?.['workflow.py']===doc.text));
    next=event(5,'exposure = 4\n');listeners.visible();
    await until(()=>compared.includes('exposure = 4\n'));
    assert.equal(doc.text,'exposure = 3\n# пользователь\n');
    assert.equal(state.files['workflow.py'].git_blob,gitBlob(original));
  } finally {for(const item of subscriptions)item.dispose();}
});

test('editor ranges preserve Unicode and locate each change on its own source line', () => {
  const {replacement, proposalLines}=require('../../../src/app/ide_extension/live-preview.cjs');
  for(const [a,b] of [['🌕\r\nα','🌙\r\nα'],['a\r\nb','a\nb'],['phase 1.0','phase 10'],['α','α']]){
    const diff=replacement(a,b);
    assert.equal(a.slice(0,diff.start)+diff.text+a.slice(diff.end),b);
    assert.equal(diff.text.isWellFormed(),true);
  }
  const before = '# прибор\npass\nnoise = 1000\n';
  const after = '# прибор\n# сеанс\n# две станции\npass\nnoise = 1650\n';
  const proposals = proposalLines(before, after, [[1,1,1,3],[2,3,4,5]]);
  assert.deepEqual(proposals.at(-1), {offset:before.indexOf('1000') + 4, text:'noise = 1650'});
});
