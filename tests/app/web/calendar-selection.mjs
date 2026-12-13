export async function openSelection(dialog){
  await dialog.getByRole('button',{name:'Выбрать данные',exact:true}).click();
  return dialog.getByRole('region',{name:'Выбор данных под расписанием'});
}
export async function markField(picker,id){
  const escaped=await picker.page().evaluate(value=>CSS.escape(value),id);
  const input=picker.locator('input[type=checkbox][value='+escaped+']');
  await input.waitFor({state:'attached',timeout:20000});
  for(const selector of ['details.field-section','details.field-family']){
    const parent=input.locator('xpath=ancestor::'+(selector.endsWith('section')?'details[@class="field-section"]':'details[@class="field-family"]'));
    if(await parent.count() && !await parent.evaluate(el=>el.open))await parent.locator(':scope > summary').click();
  }
  await input.check();
}
export async function applySelection(picker){
  const dialog=picker.page().getByRole('region',{name:'Расписание',exact:true});
  await picker.getByRole('button',{name:/^Сохранить выбор/}).click();
  const plots=dialog.getByRole('button',{name:/^Графики \(/});
  if(await plots.count() && await plots.getAttribute('aria-expanded')==='false')await plots.click();
}

export async function checkPickerWidth(picker){
  const widths=await picker.evaluate(el=>({width:el.clientWidth,scroll:el.scrollWidth}));
  if(widths.width===0 || widths.scroll>widths.width+1)throw Error('Data picker overflow '+JSON.stringify(widths));
}

export async function checkAxisLabels(fig){
  const beyond=await fig.evaluate(el=>{
    const bounds=el.getBoundingClientRect();
    return [...el.querySelectorAll('g[class$="tick"] text,g.annotation-text-g text')].filter(text=>{
      const rect=text.getBoundingClientRect();
      return rect.width && (rect.left<bounds.left-2 || rect.right>bounds.right+2);
    }).map(text=>text.textContent);
  });
  if(beyond.length)throw Error('Axis labels outside the plot '+JSON.stringify(beyond));
}
