/** Read visible user interface labels, including SVG, help text and select options. */
export async function findTechnicalLabels(page){
  const labels = 'button,label,option,legend,summary,h1,h2,h3,p,td,th,dd,dt,.world-node,[role=alert]';
  const visible = labels.split(',').filter(tag=>tag!=='option').map(tag=>tag+':visible');
  const controls = [...visible, 'option', 'input:visible:not([type=password])', '[title]:visible',
    '[aria-label]:visible', 'img[alt]:visible'].join(',');
  const lines=await page.locator(controls).evaluateAll((rows,labels)=>rows
    .filter(row=>!row.closest('.markdown-preview,.reference-code') &&
      (row.tagName!=='OPTION' || row.closest('select')?.getClientRects().length))
    .map(row=>[row.matches(labels)?row.textContent:'',row.title,row.getAttribute('aria-label'),
      row.getAttribute('alt'),row.placeholder,row.type==='text'?row.value:''].filter(Boolean).join(' ')),labels);
  const text=await page.evaluate(()=>{
    const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
    const parts=[];
    for(let node=walker.nextNode();node;node=walker.nextNode()){
      const el=node.parentElement;
      if(!el || !node.textContent.trim() || el.closest('script,style,pre,code,textarea,option,.markdown-preview,.reference-code'))continue;
      if(!el.checkVisibility({visibilityProperty:true}) || el.closest('[hidden]'))continue;
      const bounds=new Range();bounds.selectNodeContents(node);
      if(bounds.getClientRects().length)parts.push(node.textContent.trim());
    }
    return parts;
  });
  const generated=await page.locator('button:visible,button [class]:visible').evaluateAll(elements=>
    elements.flatMap(el=>['::before','::after'].map(pseudo=>getComputedStyle(el,pseudo).content))
      .filter(value=>value && value!=='none' && value!=='normal'));
  const identity=/(?:(?<![a-z0-9.])(?=[\da-f]*[a-f])[\da-f]{16,64}(?![a-z0-9.])|[_-][\da-f]{8,15}(?![a-z\d])|[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})/i;
  const shortIdentity=/(?<![a-z0-9.])(?=[\da-f]{0,14}[a-f])[\da-f]{8,15}(?![a-z0-9.])/i;
  const technical=/(?:sha-?(?:1|256|512)|fingerprint|manifest_digest|passport|\b(?:hash(?:es)?|versions?|revisions?)\b|х[еэ]ш|паспорт|(?:^|[^а-яё])(?:верси|ревизи)[а-яё]*)/i;
  const format=/\b(?:[a-z][a-z0-9_]*(?:-[a-z][a-z0-9_]*)*-\d+\.\d+(?:\.\d+)?|v\d+\.\d+(?:\.\d+)?)\b/i;
  const arrow=/[\u2190-\u21ff\u2794\u2798-\u27af\u27f0-\u27ff]|(?:^|\s)(?:->|<-)(?:$|\s)/;
  const jsonFields=await page.locator('textarea:visible').evaluateAll(elements=>elements.flatMap(field=>{
    if(field.closest('.markdown-preview,.source-view,.reference-code') || !/^\s*[[{]/.test(field.value))return [];
    const values=[];
    try {JSON.parse(field.value,(key,value)=>{
      if(key)values.push(key);
      if(typeof value==='string' && !/token|password|credential|secret/i.test(key))values.push(value);
      return value;
    });} catch { /* Python and incomplete drafts are not JSON fields. */ }
    return values;
  }));
  const jsonFindings=jsonFields.filter(value=>identity.test(value)||shortIdentity.test(value)||technical.test(value)||format.test(value)||arrow.test(value))
    .map(value=>'Описание объекта, '+(value.length>60?'служебное значение':value));
  return [...new Set([...jsonFindings,...[...lines,...text,...generated].filter(line=>
    /\bstep_[1-9]\d*\b/.test(line) || identity.test(line) || shortIdentity.test(line) || technical.test(line) || format.test(line) || arrow.test(line))])];
}
