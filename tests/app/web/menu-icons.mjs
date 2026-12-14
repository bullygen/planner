import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';

export async function inspectMenu(page,selector,oneRow=false){
  const controls=await page.locator(selector).evaluateAll(rows=>rows.filter(row=>row.checkVisibility()).map(row=>{
    const rect=row.getBoundingClientRect();
    const svg=row.querySelector('svg')?.getBoundingClientRect();
    return {name:row.getAttribute('aria-label')||row.innerText.trim(),title:row.title,
      icon:!!svg && svg.width>=12 && svg.height>=12,
      middle:Math.round(rect.top+rect.height/2), fits:rect.left>=0 && rect.right<=innerWidth};
  }));
  assert.ok(controls.length,selector);
  for(const control of controls){
    assert.ok(control.name && control.icon && control.title && control.fits,JSON.stringify(control));
    if(oneRow)assert.ok(Math.abs(control.middle-controls[0].middle)<3,JSON.stringify(controls));
  }
}

export async function captureMenu(page,name){
  const dir=process.env.APS_MENU_SCREENSHOTS;
  if(!dir)return;
  await mkdir(dir,{recursive:true});
  await page.evaluate(()=>document.fonts.ready);
  await page.mouse.move(0,0);
  await page.screenshot({path:join(dir,name+'-'+page.viewportSize().width+'.png')});
}
