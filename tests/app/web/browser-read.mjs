/** Read the published response with the browser's authenticated origin and DNS. */
export function readJson(page,address,params={}){
  return page.evaluate(async({address,params})=>{
    const url=new URL(address,location.origin);
    if(url.origin!==location.origin)throw Error('Выберите адрес открытого проекта');
    for(const [key,value] of Object.entries(params))url.searchParams.set(key,value);
    const response=await fetch(url);
    if(!response.ok)throw Error('Не удалось прочитать данные проекта, HTTP '+response.status);
    return response.json();
  },{address,params});
}
