import frida
dev=frida.get_local_device()
pid=next((p.pid for p in dev.enumerate_processes() if p.name.lower()=='mnm.exe'),None)
print('pid',pid,flush=True)
js=r'''
rpc.exports={
  exps:function(){
    var m=Process.findModuleByName("GameAssembly.dll");
    var out=[];
    m.enumerateExports().forEach(function(e){ if(e.type==='function') out.push([e.name, e.address.sub(m.base).toString()]); });
    return out;
  }
};'''
s=dev.attach(pid);sc=s.create_script(js);sc.load();ex=sc.exports_sync
exps=ex.exps()
print('total exports',len(exps))
for n,r in sorted(exps):
    print('%-45s %s'%(n,r))
s.detach()
