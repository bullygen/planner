// Exercise the real panels with repeated API rows, delayed snapshots and long lists.
// Vite writes no files. The browser only sees assets built from this checkout.
import assert from 'node:assert/strict';
import path from 'node:path';
import {build} from '../../../src/app/web/node_modules/vite/dist/node/index.js';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const root=path.resolve('src/app/web'),entry=path.join(root,'src/panels-test.tsx');
const code=`
import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {QueryClient,QueryClientProvider} from '@tanstack/react-query';
import {Map as GeoMap} from 'maplibre-gl';
import EdgePanels from './workflow/edge-panels.tsx';
import {useProjectEvents} from './projects/project-events.ts';
import {HistoryPanel} from './projects/project-history.tsx';
import Members from './projects/project-members.tsx';
import ObservationReport from './world/catalogue/observation-report.tsx';
import './world/goals.css';
import CalendarFigure from './calendar/calendar-figure.tsx';
import StationMap from './calendar/station-map.tsx';
import './style.css';
const once=GeoMap.prototype.once;
GeoMap.prototype.once=function(...args){window.geo=this;return once.apply(this,args)};
const noop=()=>{}, project={project:'example',title:'Проект',onBack:noop};
const active={branch_id:'work',head_revision:'v2',access:{read_paths:[''],capabilities:['fork','fork.project','edit']}};
sessionStorage.setItem('aps-plots:test','["temp","power"]');
window.EventSource=class extends EventTarget{constructor(){super();window.stream=this}close(){}};
function Workspace(){
  useProjectEvents(project.project);
  const [panel,setPanel]=useState(null);
  return <div className="docking"><EdgePanels active={panel} visited={panel?[panel]:[]} onChange={setPanel}
    panels={{git:<HistoryPanel {...project} active={active} user="tester" canPublish onOpen={noop} onCopy={noop} openGit={noop}/>,agent:null}}
    canvas={null} storageKey="test"/></div>;
}
const inputs={
  git:<Workspace/>,
  progress:<div className="window-editor"><div className="goals-dialog">
    <ObservationReport url="/api/calendar/catalogue"/></div></div>,
  members:<Members {...project}/>,
  map:<StationMap data={{stations:[
    {id:'BADARY',name:'BADARY',lat_deg:51.77,lon_deg:102.23},
    {id:'KALYAZIN',name:'KALYAZIN',lat_deg:57.22,lon_deg:37.9},
    {id:'HART15M',name:'HART15M',lat_deg:-25.89,lon_deg:27.69},
  ],zones:{type:'FeatureCollection',features:[]},visits:[]}}/>,
  plan:<div className="calendar-pane"><CalendarFigure preferences="test" address="/api/calendar" step={null}
    range={[0,10]} horizon={10} cursor={null} edits={{}} driveIntervals={[]} resourceLabels={{}} density={[]}
    clockTicks={[]} clockUtc={[]} actions={[{start_s:0,duration_s:5,id:'scan',kind:'observe',goal:'test',resources:['test']}]}/></div>,
};
createRoot(document.body).render(<QueryClientProvider client={new QueryClient()}>{inputs[location.hash.slice(1)]}</QueryClientProvider>);
`;
const {output}=await build({root,configFile:false,logLevel:'error',build:{write:false,minify:false,assetsInlineLimit:0,
  rolldownOptions:{input:entry}},plugins:[{name:'panels-test',resolveId:id=>id===entry?id:null,load:id=>id===entry?code:null}]});
const assets=new Map(output.map(asset=>['/'+asset.fileName,asset.code??asset.source]));
const html='<meta charset=utf-8>'+output.filter(asset=>asset.fileName.endsWith('.css')).map(asset=>'<link rel="stylesheet" href="/'+asset.fileName+'">').join('')+
  '<script type=module src="/'+output.find(asset=>asset.isEntry).fileName+'"></script>';
const browser=await chromium.launch({args:['--disable-dev-shm-usage','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
console.log('Chromium',browser.version());
const errors=[];
const capture=async (page,name)=>{
  if(process.env.APS_BROWSER_EVIDENCE_DIRECTORY)await page.screenshot({path:path.join(process.env.APS_BROWSER_EVIDENCE_DIRECTORY,name+'.png')});
};
try {
  for(const name of ['git','members','plan','map','progress']){
    const page=await browser.newPage({viewport:{width:1366,height:768}});
    page.setDefaultTimeout(4000);
    page.on('pageerror',err=>errors.push(err.message));
    let reads=0,runs=0;
    let state={revision:null,version:0};
    const branch={id:'work',owner:'tester',head_revision:'v2'};
    const rev={id:'v2',parent_id:'v1',author_name:'Tester',created_at:'2026-12-19T13:00:00Z'};
    const fields=['temp','power'].map(id=>({id,label:id,source:'План'}));
    const groups=Array.from({length:25},(_,i)=>({label:'Очень длинное название антенны '+i,points:[[1,10],[2,5]]}));
    await page.route('**/*',async route=>{
      const req=route.request(),{pathname,searchParams}=new URL(req.url());
      if(pathname==='/')return route.fulfill({contentType:'text/html',body:html});
      if(assets.has(pathname))return route.fulfill({body:assets.get(pathname),contentType:pathname.endsWith('.css')?'text/css':
        pathname.endsWith('.json')?'application/json':'application/javascript'});
      const key=pathname.split('/').pop();
      if(key==='history')reads++;
      if(key==='runs')runs++;
      if(key==='visibility'&&req.method()==='PUT')state={revision:req.postDataJSON().revision,version:state.version+1};
      const ids=['1','10'];
      const responses={
        catalogue:{executions:1,epoch_utc:'2026-01-01T00:00:00Z',summary:{requests:2,completed_requests:2,
          scheduled_requests:2,sessions:2,executed_sessions:2,observed_sources:2,requested_sources:2,sources:2},
          requests:ids.map((n,i)=>({id:'Q'+n,source_id:'S'+n,required_s:20,scheduled_s:20,executed_s:20,sessions:[i+1],status:'complete'})),
          sources:ids.map(n=>({id:'S'+n,title:'S'+n,requests:1,scheduled:1,completed:1,executed_s:20})),
          sessions:ids.map((n,i)=>({number:i+1,action_id:'scan-'+n,source_id:'S'+n,request_id:'Q'+n,goal_id:'scan-'+n,resources:['A'],executed:true,start_s:i*30,duration_s:20}))},
        branches:{branches:[branch,branch],next_after:null},visibility:state,
        history:{revisions:[rev,{...rev,id:'v1',parent_id:null},rev],next_revision:null},
        work:{branch_id:'work',revision:searchParams.get('revision'),project:{},access:{read_paths:[''],capabilities:['fork','fork.project']}},
        runs:{runs:[]},compare:{changes:[],next_offset:null},series:searchParams.get('field')?{groups,axis:null}:{fields},
      };
      if(searchParams.get('revision')==='v1')await new Promise(resolve=>setTimeout(resolve,450));
      await route.fulfill({json:responses[key]??{users:[],next_offset:null}});
    });
    try {
      await page.goto('http://localhost/#'+name);
      const button=label=>page.getByRole('button',{name:label,exact:true});
      if(name==='progress'){
        await button('Источники').click();
        await button('S1').click();
        await expect(page.locator('tbody tr')).toHaveCount(1,{timeout:1000});
        await button('Q1').click();
        await expect(page.locator('tbody tr')).toHaveCount(1,{timeout:1000});
        await expect(page.locator('tbody tr')).toContainText('scan-1');
        const theme=await page.evaluate(()=>{
          const token=name=>getComputedStyle(document.documentElement).getPropertyValue(name).trim();
          const rgb=name=>{const sample=document.createElement('span');sample.style.color=token(name);
            document.body.append(sample);const value=getComputedStyle(sample).color;sample.remove();return value;};
          return {summary:getComputedStyle(document.querySelector('.progress-summary')).backgroundColor,
            panel:rgb('--panel'),accent:rgb('--accent'),value:getComputedStyle(document.querySelector('.progress-summary strong')).color,
            selection:rgb('--selected'),active:getComputedStyle(document.querySelector('.goals-toolbar [aria-pressed=true]')).backgroundColor};
        });
        assert.equal(theme.summary,theme.panel);
        assert.equal(theme.value,theme.accent);
        assert.equal(theme.active,theme.selection);
        await capture(page,name);
      }else if(name==='git'){
        await page.getByRole('tab',{name:'Git и ветви'}).click();
        const choice=page.getByLabel('Состояние проекта');
        await button('Снимок конфигурации').click();
        await choice.focus();
        const previous=await choice.elementHandle();
        await choice.selectOption('v1');
        assert.ok(await previous.evaluate(el=>el.isConnected&&document.activeElement===el),'Revision selector was remounted');
        await choice.selectOption('v2');
        await expect(choice.locator('option')).toHaveCount(2);
        await expect(page.getByLabel('Ветвь проекта').locator('option')).toHaveCount(1);
        await button('Новая ветвь').click();
        await expect(page.getByLabel('Имя новой ветви')).toBeVisible();
        await button('Форк в мой проект').click();
        await expect(page.getByLabel('Название копии')).toBeVisible();
        await capture(page,name);
        await button('Результаты ветви').click();
        await expect.poll(()=>runs).toBe(1);
        const initial=reads;
        await page.evaluate(()=>window.stream.dispatchEvent(new MessageEvent('job.changed',{data:'{}'})));
        await expect.poll(()=>runs).toBe(2);
        assert.equal(reads,initial,'Job progress reloaded the revision picker');
      }else if(name==='members'){
        await expect(page.getByLabel('Ветвь для публикации')).toHaveValue('work');
        await page.getByLabel('Снимок для публикации').selectOption('v1');
        await capture(page,name);
        await button('Сделать проект публичным').click();
        await expect.poll(()=>state).toEqual({revision:'v1',version:1});
        await button('Снять публикацию').click();
        await expect(button('Сделать проект публичным')).toBeEnabled();
        assert.deepEqual(state,{revision:null,version:2});
      }else if(name==='plan'){
        await button('Графики (2)').click();
        const fig=page.locator('.aps-calendar-figure');
        await expect.poll(()=>fig.evaluate(el=>el._fullLayout?.yaxis3?._length)).toBeGreaterThan(0);
        const keys=page.locator('.calendar-key');
        await expect(keys).toHaveCount(3);
        for(const viewport of [{width:1366,height:768},{width:1920,height:1080}]){
          await page.setViewportSize(viewport);
          await expect.poll(()=>fig.evaluate(el=>el._fullLayout.width)).toEqual(await fig.evaluate(el=>el.clientWidth));
          await expect.poll(()=>keys.evaluateAll(els=>els.every((el,i)=>{
            const graph=document.querySelector('.aps-calendar-figure'),layout=graph._fullLayout;
            const y=layout['yaxis'+(i?i+1:'')],box=el.getBoundingClientRect(),area=graph.getBoundingClientRect();
            return Math.abs(box.top-area.top-y._offset)<=1 && box.height<=y._length+1 &&
              box.left>=area.left+layout.xaxis._offset+layout.xaxis._length && box.right<=area.right+1 &&
              (!i||el.scrollHeight>el.clientHeight&&el.scrollWidth===el.clientWidth);
          }))).toBe(true);
          await capture(page,name+viewport.width);
        }
        await keys.nth(1).getByRole('button').first().click();
        await expect.poll(()=>fig.evaluate(el=>el.data.filter(r=>r.visible===false).map(r=>r.yaxis))).toEqual(['y2']);
      }else{
        await expect(page.locator('.station-map')).toHaveAttribute('data-ready','true',{timeout:15000});
        const coast=await page.evaluate(async()=>{
          const shapes=(await window.geo.getSource('land').getData()).features;
          const rings=shapes.flatMap(f=>f.geometry.coordinates.flat());
          return {
            closed:rings.length>0&&rings.every(ring=>ring.length>=4&&ring[0].every((v,i)=>v===ring.at(-1)[i])),
            jumps:rings.flatMap(ring=>ring.filter(([x],i)=>i&&Math.abs(x-ring[i-1][0])>180)),
          };
        });
        assert.deepEqual(coast,{closed:true,jumps:[]});
        await page.waitForFunction(()=>window.geo.loaded());
        for(const viewport of [{width:1366,height:768},{width:1920,height:1080}]){
          await page.setViewportSize(viewport);
          await expect.poll(()=>page.locator('.station-pin').evaluateAll(nodes=>nodes.filter(node=>{
            const pin=node.getBoundingClientRect(),box=node.closest('.station-map').getBoundingClientRect();
            return pin.top>=box.top && pin.bottom<=box.bottom && pin.left>=box.left && pin.right<=box.right;
          }).length)).toBe(3);
          await capture(page,name+viewport.width);
        }
      }
      console.log(name,'passed');
    }catch(error){errors.push(name+' '+error.message);console.error(name,error.message);}
    finally{await page.close();}
  }
}finally{await browser.close();}
assert.deepEqual(errors,[]);
