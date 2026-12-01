// Fictional example. Replace these entries with your own inventory.
const machines=[
{id:'atlas',name:'Atlas',kind:'PROXMOX HOST',type:'rack',intro:'Example host running three containers.',nodes:[['CT101 · Secrets','Example secrets service.'],['CT102 · Apps','Example application container.'],['CT103 · Home','Example home automation.']],links:'Example backups go to the storage server.'},
{id:'beacon',name:'Beacon',kind:'PROXMOX HOST',type:'rack',intro:'Example host running two containers.',nodes:[['CT201 · Agent','Example agent service.'],['CT202 · Vault','Example password service.']],links:'Example backups go to the storage server.'},
{id:'compute',name:'Compute',kind:'AI HOST',type:'pc',intro:'Example machine for local workloads.',nodes:[['Model server','Example inference service.']],links:'Other services can use this machine.'},
{id:'storage',name:'Storage',kind:'NAS',type:'nas',intro:'Example storage and backup machine.',nodes:[['Backups','Example shared backup destination.']],links:'Example hosts save backups here.'},
{id:'home',name:'Home',kind:'AUTOMATION',type:'screen',intro:'Example home automation services.',nodes:[['Automation','Example automations.']],links:'Example container on Atlas.'},
{id:'watch',name:'Watcher',kind:'MONITOR',type:'screen',intro:'Example independent monitor.',nodes:[['Monitoring','Example checks.']],links:'Example network monitoring.'},
{id:'router',name:'Router',kind:'GATEWAY',type:'router',intro:'Example network gateway.',nodes:[['LAN','Example local network.']],links:'Connects the example network.'}
];
const people=[{name:'Ari',shirt:'#ce8059'},{name:'Mika',shirt:'#b0789b'},{name:'Jo',shirt:'#8da6be'}];
