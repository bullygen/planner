// Built with the pinned Pyodide classic worker. The HTTP policy blocks all network access.
// Only the editor fetches the static runtime and the explicitly selected project inputs.
self.onmessage = async ({data:{runtime,source,path,inputs}}) => {
  const post=self.postMessage.bind(self);
  let output='';
  const write=line=>{ if(output.length<65536)output+=(line+'\n').slice(0,65536-output.length); };
  try {
    const lock=JSON.parse(new TextDecoder().decode(runtime['pyodide-lock.json']));
    const numpy=lock.packages.numpy.file_name;
    self.fetch=async address=>{
      const file=new URL(address,self.location.href).pathname.split('/').pop();
      const bytes=runtime[file===numpy?'numpy.whl':file];
      if(!(bytes instanceof ArrayBuffer))throw Error('Сеть недоступна в локальном режиме');
      return new Response(bytes,{headers:{'Content-Type':file.endsWith('.wasm')?'application/wasm':'application/octet-stream'}});
    };
    const root=new URL('.',self.location.href).href;
    const py=await self.loadPyodide({indexURL:root,packageBaseUrl:root,lockFileContents:lock,
      jsglobals:Object.create(null),stdout:write,stderr:write});
    // The wheel is checked against pyodide-lock.json at build time. HTTP LAN has no crypto.subtle.
    if(/\b(?:from|import)\s+numpy\b/.test(source))await py.loadPackage('numpy',{checkIntegrity:false});
    const fs=py.FS;
    fs.mkdirTree('/analysis');
    fs.chdir('/analysis');
    fs.writeFile('inputs.json',JSON.stringify(inputs));
    fs.writeFile('source.py',source);
    py.globals.set('script_path',path);
    py.runPython(`
import base64, json, sys, types
from pathlib import Path

_catalog = json.loads(Path("inputs.json").read_bytes())
_files = {}
for i, (name, spec) in enumerate(_catalog.items()):
    target = Path("inputs", str(i), name.split("/")[-1])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(spec.pop("bytes")))
    _files[name] = target

def input_path(name):
    return _files[name]

def output_path(name):
    if name != "report":
        raise KeyError("Локальный выход называется report")
    return Path("report.json")

def read_result(name):
    item = _catalog[name]
    if not item["result"]:
        raise ValueError("Для файла используйте input_path")
    data = json.loads(input_path(name).read_bytes())
    payloads = item["payloads"]
    def restore(value):
        if isinstance(value, dict):
            for key, ref in value.get("payload_refs", {}).items():
                if ref["sha256"] in payloads:
                    value[key] = json.loads(base64.b64decode(payloads[ref["sha256"]]))
            for child in value.values():
                restore(child)
        elif isinstance(value, list):
            for child in value:
                restore(child)
    if payloads:
        restore(data)
    return data

planner = sys.modules["planner"] = types.ModuleType("planner")
client = planner.client = sys.modules["planner.client"] = types.ModuleType("planner.client")
script = client.script = sys.modules["planner.client.script"] = types.ModuleType("planner.client.script")
script.input_path, script.output_path, script.read_result = input_path, output_path, read_result
exec(compile(Path("source.py").read_text(), script_path, "exec"), {"__name__":"__main__", "__file__":script_path})
`);
    let report;
    if(fs.analyzePath('report.json').exists){
      if(fs.stat('report.json').size>1048576)throw Error('Отчёт больше 1 МиБ');
      report=fs.readFile('report.json',{encoding:'utf8'});
      JSON.parse(report);
    }
    post({output,report});
  }catch(error){post({output,error:String(error).slice(-4096)});}
};
