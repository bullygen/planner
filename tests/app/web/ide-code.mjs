// Capture the actual editor after navigating to the function, preserving its tabs and line numbers.
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {goToPython} from './edit-sketch.mjs';

export const screenshots=process.env.APS_CODE_SCREENSHOTS;

export async function showCode(page,id,route,files){
  if(!screenshots)return;
  await mkdir(screenshots,{recursive:true});
  const ide=page.locator('.hosted-ide .ide-main');
  for(const view of ['main','world','links','variants']){
    const name=view==='links'?'world.py':view+'.py';
    if(!files[name])continue;
    const lines=files[name].split('\n');
    const anchor=view==='links'?/^ +world\.(place|connect|bind)\(/:/^def \w+\(/;
    const start=lines.findIndex(line=>anchor.test(line));
    assert.ok(start>=0,view);
    const top=view==='main'?0:Math.max(0,start-3);
    const code=await goToPython(page,name,start+1);
    await expect(code.locator('.cm-activeLine')).toHaveText(lines[start]);
    await expect(ide.getByRole('alert')).toHaveCount(0);
    await expect(ide.getByRole('tab',{selected:true})).toHaveText(name);
    await page.mouse.move(0,0);
    const clip=await ide.evaluate(async(node,{top,count})=>{
      const scroll=node.querySelector('.cm-scroller');
      const height=node.querySelector('.cm-activeLine').getBoundingClientRect().height;
      const padding=parseFloat(getComputedStyle(scroll.querySelector('.cm-content')).paddingTop);
      scroll.scrollTo(0,top?Math.round(height*top+padding):0);
      await document.fonts.ready;
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
      const rect=node.getBoundingClientRect();
      const offset=scroll.getBoundingClientRect().y-rect.y;
      const gap=(padding-scroll.scrollTop)%height;
      const first=gap<-.5?gap+height:gap;
      const visible=Math.floor((scroll.clientHeight-first)/height);
      return {x:rect.x,y:rect.y,width:rect.width,height:offset+first+height*Math.min(visible,count)};
    },{top,count:lines.length});
    await expect(code.locator('.cm-activeLine')).toBeInViewport();
    await page.screenshot({path:join(screenshots,id+'-'+route+'-'+view+'.png'),clip,animations:'disabled',caret:'hide'});
  }
}
