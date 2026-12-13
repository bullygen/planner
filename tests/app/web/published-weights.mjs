// Inspect a completed trainer job through its original branch and graph step.
import assert from 'node:assert/strict';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [state,project,branch,job,base='http://127.0.0.1:8080']=process.argv.slice(2);
assert.ok(state&&project&&branch&&job);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({storageState:state,viewport:{width:1600,height:1000}});
page.setDefaultTimeout(9000);
try {
  await page.goto(base+'/workbench/');
  const expected=await page.evaluate(async ({project,branch,job})=>{
    const root='/api/v1/projects/'+encodeURIComponent(project),address=root+'/jobs/'+encodeURIComponent(job);
    async function read(path){const r=await fetch(path,{credentials:'same-origin'});if(!r.ok)throw Error(r.status+' '+path);return await r.json();}
    const status=await read(address),published=await read(address+'/result'),snapshot=await read(root+'/branches/'+encodeURIComponent(branch));
    if(status.status!=='COMPLETE'||status.branch_id!==branch||status.revision!==snapshot.revision||published.revision!==snapshot.revision)
      throw Error('Job must be complete on the selected revision');
    const graph=Object.values(snapshot.project.items).find(v=>v.type==='PipelineDefinition' && Object.values(v.steps).some(s=>s.operation==='train'));
    const trained=[];
    for(const [id,step] of Object.entries(graph.steps)){
      if(step.operation!=='train')continue;
      const output=published.result.data.steps[id];
      if(output.status!=='COMPLETE'||output.output.type!=='TrainingRun')throw Error('Missing published TrainingRun for '+id);
      const value=path=>read(address+'/value?'+new URLSearchParams({step:id,path}));
      for(let index=0;;index++){
        const prefix='/artifacts/'+index;
        const role=await value(prefix+'/role');
        if(!['model-weights','external-state:weights'].includes(role.value))continue;
        const hash=await value(prefix+'/sha256'),size=await value(prefix+'/size_bytes');
        if(hash.object_name!==output.output.name||hash.revision!==snapshot.revision)throw Error('Result identity mismatch');
        const source={};
        if(role.value==='external-state:weights'){
          source.module=(await value('/config/external_module')).value;
          for(let offset=0;;offset++){
            if((await value('/artifacts/'+offset+'/role')).value==='external-training-data'){
              source.dataset=(await value('/artifacts/'+offset+'/sha256')).value;break;
            }
          }
          if((step.attributes?.initial_model ?? step.initial_model)!=null)
            source.initial=(await value('/provenance/initial_model_contract/sha256')).value;
        }else source.dataset=(await value('/dataset_manifest/dataset_id')).value;
        trained.push({id,name:hash.object_name,sha256:hash.value,bytes:size.value,source});break;
      }
    }
    const [proposal,step]=Object.entries(graph.steps).find(([,s])=>s.operation==='propose');
    const attrs={...step.attributes,...step};
    return {graph:graph.name,revision:snapshot.revision,trained,proposal,model:attrs.model_entry??attrs.training_run};
  },{project,branch,job});
  assert.ok(expected.trained.length);
  await page.getByLabel('Найти проект').fill(project);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await page.locator('[data-project-id="'+project+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await page.getByRole('button',{name:'Вычисления',exact:true}).click();
  const selected=await page.evaluate(async path=>(await fetch(path)).json(),'/api/v1/projects/'+project+'/branches/'+branch);
  assert.equal(selected.active_workflow,expected.graph);
  const weights=new Map();
  page.on('response',async response=>{
    if(new URL(response.url()).pathname.endsWith('/training-results')){
      for(const row of (await response.json()).results)if(row.job===job)weights.set(row.step,row);
    }
  });
  async function checkWeights(trained){
    assert.ok(trained,'Нет результата обучения для входа шага');
    const section=page.getByRole('region',{name:'Входы обучения'});
    const summary=section.getByText('Веса завершённых запусков',{exact:true});
    if(!await summary.evaluate(el=>el.parentElement.open))await summary.click();
    const result=section.locator('[data-training-job="'+job+'"]');
    await expect(result.locator('strong')).toHaveText(/\S/);
    await expect(result).not.toContainText(expected.revision);
    await expect(result).not.toContainText(trained.sha256);
    await expect(result).toContainText(trained.bytes+' байт');
    await expect.poll(()=>weights.get(trained.id)?.name).toBe(trained.name);
    assert.ok(weights.get(trained.id).weights.some(file=>file.sha256===trained.sha256 && file.size_bytes===trained.bytes));
    if(trained.source.module)await expect(result).toContainText(trained.source.module);
    for(const value of Object.values(trained.source).filter(value=>/^[0-9a-f]{64}$/.test(value)))await expect(result).not.toContainText(value);
    if(trained.source.initial)await expect(result).toContainText('Использованы исходные веса');
  }
  const canvas=page.locator('.canvas[aria-label="Схема вычислений"]');
  const stage=name=>canvas.getByRole('button',{name,exact:true});
  await stage('Контрольный сеанс').click();
  await expect(canvas.getByLabel('Шаг этапа')).toHaveValue(expected.proposal);
  await checkWeights(expected.trained.find(t=>'@'+t.id===expected.model));
  await stage('К этапам').click();
  await stage('Обучение').click();
  for(const trained of expected.trained){
    if(expected.trained.length>1)await canvas.getByLabel('Шаг этапа').selectOption(trained.id);
    await checkWeights(trained);
  }
  await stage('К этапам').click();
  await stage('Все шаги').click();
  await expect(canvas.locator('.react-flow__node[data-id="'+expected.proposal+'"]')).toBeVisible();
  const point=await canvas.evaluate(el=>{
    for(const line of el.querySelectorAll('path.react-flow__edge-interaction')){
      for(const fraction of [.5,.3,.7,.15,.85]){
        const local=line.getPointAtLength(line.getTotalLength()*fraction),pos=local.matrixTransform(line.getScreenCTM());
        const edge=document.elementFromPoint(pos.x,pos.y)?.closest('.react-flow__edge');
        if(edge && edge===line.closest('.react-flow__edge'))return {x:pos.x,y:pos.y,id:edge.getAttribute('data-id')};
      }
    }
  });
  assert.ok(point?.id,'На схеме нет доступной связи');
  await canvas.evaluate(el=>el.addEventListener('click',event=>{
    el.dataset.clickedEdge=event.target.closest('.react-flow__edge')?.getAttribute('data-id') ?? '';
  },{once:true,capture:true}));
  await page.mouse.click(point.x,point.y);
  await expect(canvas).toHaveAttribute('data-clicked-edge',point.id);
  console.log('Проверены предложение, связь и файлы весов',expected.trained.map(t=>[t.id,t.bytes]));
} finally {await browser.close();}
