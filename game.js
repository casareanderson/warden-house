'use strict';
// The host supplies the inventory script and its display label.
const labEscape=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const DOORS_PER_HALL = 12;
const controls={left:false,right:false,jump:false};
window.addEventListener('blur',()=>{controls.left=false;controls.right=false;controls.jump=false});
for(const b of document.querySelectorAll('[data-control]')){const k=b.dataset.control;b.addEventListener('pointerdown',e=>{e.preventDefault();b.setPointerCapture(e.pointerId);controls[k]=true});for(const n of ['pointerup','pointercancel','lostpointercapture'])b.addEventListener(n,()=>controls[k]=false)}
class LabRun extends Phaser.Scene{
 constructor(){super('lab');this.seen=new Set();this.discovered=new Set();this.closest=null}
 create(){
  if(!this.textures.exists('hero')){
  const g=this.add.graphics();
  g.fillStyle(0x4f7f81);g.fillRect(0,0,1024,576);g.fillStyle(0xc0e1bd);g.fillRect(0,0,1024,100);g.fillStyle(0x82b59f);g.fillRect(0,100,1024,40);g.generateTexture('sky',1024,576);g.clear();
  g.fillStyle(0x607c54);g.fillRect(0,0,128,28);g.fillStyle(0x62a0b0);g.fillRect(0,0,128,8);g.lineStyle(2,0x435c45);for(let x=0;x<128;x+=32)g.strokeRect(x,8,32,20);g.generateTexture('tile',128,28);g.clear();
  g.fillStyle(0x253e3e);g.fillRect(0,0,86,136);g.fillStyle(0x739789);g.fillRect(7,7,72,120);for(let y=14;y<112;y+=25){g.fillStyle(0x254b43);g.fillRect(13,y,60,19);g.fillStyle(0xbce588);g.fillRect(65,y+6,6,6)}g.generateTexture('rack',86,136);g.clear();
  g.fillStyle(0x73533d);g.fillRect(0,72,96,12);g.fillStyle(0x314d49);g.fillRect(10,15,76,58);g.fillStyle(0x99d2b7);g.fillRect(17,22,62,38);g.fillStyle(0xe1efbb);g.fillRect(25,31,26,5);g.generateTexture('terminal',96,84);g.clear();
  g.fillStyle(0xe5b75d);g.fillRect(6,0,26,8);g.fillStyle(0x5a4032);g.fillRect(10,8,20,8);g.fillStyle(0xe0ab84);g.fillRect(8,16,24,16);g.fillStyle(0x427f75);g.fillRect(6,32,28,23);g.fillStyle(0x374b56);g.fillRect(7,55,10,11);g.fillRect(21,55,10,11);g.generateTexture('hero',38,66);g.clear();
  // Access-point icon: rounded box with two antenna lines on top
  g.fillStyle(0x4a6a5a);g.fillRoundedRect(10,20,40,36,6);g.fillRect(28,10,4,10);g.fillRect(20,14,4,6);g.lineStyle(2,0x99d2b7);g.moveTo(32,20);g.lineTo(32,10);g.moveTo(28,16);g.lineTo(24,8);g.strokePath();g.generateTexture('ap',60,60);g.destroy();
  }
  const sample = inventory.machines;
  const requestedRoom = this.scene.settings.data?.room;
  this.room = Number.isInteger(requestedRoom) && sample[requestedRoom] ? requestedRoom : null;
  const lastPage = Math.max(0, Math.ceil(sample.length / DOORS_PER_HALL) - 1);
  this.page = this.room === null ? Math.min(this.scene.settings.data?.page || 0, lastPage) : Math.floor(this.room / DOORS_PER_HALL);
  const start = this.page * DOORS_PER_HALL;
  const hall = sample.slice(start, start + DOORS_PER_HALL);
  const worldWidth = Math.max(1024, hall.length * 365 + 500);
  this.sample = sample;
  if (this.room === null) {
   document.querySelector('#details').innerHTML = sample.length
    ? '<h1>Explore your machines</h1><p>Choose a room or walk to a doorway. Inside, bump a cartridge to inspect its record.</p>'
    : '<h1>No machines observed</h1><p>The hall is ready for an inventory.</p>';
  }
  this.stations=[];
  this.cartridges=this.physics.add.staticGroup();
  this.blocks=[];
  this.closest=null;
  const inside=this.room!==null;
  const machine=sample[this.room];
  const width=inside?Math.max(1024,420+(machine.nodes.length+1)*200):worldWidth;
  this.physics.world.setBounds(0,0,width,576);
  this.cameras.main.setBounds(0,0,width,576);
  this.surfaces=this.physics.add.staticGroup();
  this.paintWorld(width,machine);
  for(let x=64;x<width+64;x+=128)this.surfaces.create(x,544,'tile');
  if(inside){
   this.portal(105,'OUT',null);
   let apEntries=[...machine.nodes];
   if (machine.kind==='Access point') {
    const clients=(inventory.connections||[]).filter(c=>c.parent===machine.id&&c.source==='hostapd');
    clients.forEach((c)=>{
     const f=JSON.parse(c.facts||'{}');
     const sig=f.signal!=null?' · signal '+f.signal+' dBm':'';
     const flags=f.flags?' · '+f.flags:'';
     apEntries.push(['Client: '+(c.name||c.mac),(c.mac)+sig+flags]);
    });
   }
   apEntries.push(['Connections',connectionSummary(machine)]);
   apEntries.forEach(([title,detail],i)=>this.cartridge(356+200*i,title,detail,i));
   this.open(machine);
  }else{
   hall.forEach((m,i)=>{
    const x=330+i*365;
    this.stations.push({x,m});
    this.add.image(x-84,530,{rack:'rack','access-point':'ap',terminal:'terminal'}[m.type]||'terminal').setOrigin(.5,1)
     .setInteractive({useHandCursor:true}).on('pointerdown',()=>this.open(m));
    this.portal(x,m.name,start+i);
   });
   if (this.page > 0) this.portal(95,'Previous hall',{page:this.page-1});
   if (this.page < lastPage) this.portal(worldWidth-140,'Next hall',{page:this.page+1});
  }
  document.getElementById('location').textContent = inside ? machine.name : 'Hall ' + (this.page+1) + ' of ' + (lastPage+1);
  const spawn=this.scene.settings.data?.spawn ?? (inside?205:95);
  this.player=this.physics.add.sprite(spawn,485,'hero').setCollideWorldBounds(true).setDragX(900).setMaxVelocity(275,750);
  this.player.body.setSize(26,62).setOffset(6,4);
  this.physics.add.collider(this.player,this.surfaces,(player,tile)=>{
   if(tile.portal && player.body.touching.down && tile.body.touching.up)this.travel(tile.destination);
  });
  this.physics.add.collider(this.player,this.cartridges,(player,block)=>{
   if(player.body.touching.up && block.body.touching.down)this.readItem(block.loot);
  });
  this.cursors=this.input.keyboard.createCursorKeys();
  this.keys=this.input.keyboard.addKeys('A,D,W,SPACE');
  this.cameras.main.startFollow(this.player,true,.12,.12);
  this.changing=false;
  this.sign(18,22,inside?machine.name+'  /  '+machine.kind:'LAB RUN  /  MACHINE HALL',19).setScrollFactor(0);
  this.feedback=this.sign(18,60,inside?'Jump under a cartridge to read it':'Jump onto a glowing door ledge to enter',15).setScrollFactor(0);
  if(inside){
   this.roomNote=this.add.text(18,98,machine.intro||machine.kind,{
    font:'16px monospace',color:'#f1f5de',backgroundColor:'#16343c',
    padding:{x:10,y:7},wordWrap:{width:720}
   }).setScrollFactor(0).setDepth(4);
  }
  this.directory();
 }
 sign(x,y,message,size){
  return this.add.text(x,y,String(message),{font:'bold '+size+'px monospace',color:'#effbd9',backgroundColor:'#162e38',padding:{x:8,y:5}}).setDepth(4);
 }
 paintWorld(width,machine){
  const wall=this.add.graphics();
  const palettes={rack:0x355b67,pc:0x5a507a,nas:0x396666,screen:0x416453,router:0x555679,'access-point':0x4a6a5a};
  wall.fillStyle(machine?(palettes[machine.type]||0x365665):0x243951).fillRect(0,0,width,576);
  for(let x=0;x<width;x+=180){
   wall.fillStyle(0x233744).fillRect(x+9,142,162,175);
   wall.fillStyle(machine?0x37515c:0x8eb4d2).fillRect(x+15,148,150,160);
   if(machine){
    for(let y=160;y<295;y+=20){
     wall.fillStyle(0x253a46).fillRect(x+24,y,130,15);
     wall.fillStyle(0x79c2ab).fillRect(x+30,y+5,7,5);
     wall.fillStyle(0x526c73).fillRect(x+54,y+5,86,4);
    }
   }else{
    wall.fillStyle(0x638da1).fillRect(x+24,239,53,70).fillRect(x+121,195,36,113);
    wall.fillStyle(0x536e80).fillRect(x+87,151,5,160);
   }
   wall.fillStyle(0x263e48).fillRect(x,337,180,10);
   wall.fillStyle(0xc5a15d).fillRect(x,340,180,3);
   wall.fillStyle(0x263e48).fillRect(x,501,180,29);
   for(let j=0;j<5;j++)wall.fillStyle(0x4c6769).fillRect(x+12+j*9,508,5,15);
  }
 }
 portal(x,name,destination){
  const g=this.add.graphics();
  g.fillStyle(0x122535).fillRect(x-46,356,92,105);
  g.lineStyle(5,0x39c5cf).strokeRect(x-43,357,86,102);
  g.fillStyle(0x305267).fillRect(x-35,365,70,94);
  g.fillStyle(0xf2c96e).fillTriangle(x-14,414,x,399,x+14,414);
  this.sign(x,327,name,15).setOrigin(.5);
  // One-way sills let the player jump through from directly below.
  const tile=this.surfaces.create(x,471,'tile');
  tile.body.checkCollision.down=false;
  tile.body.checkCollision.left=false;
  tile.body.checkCollision.right=false;
  tile.portal=true;
  tile.destination=destination;
 }
 travel(destination){
  if(this.changing || destination === -1)return;
  this.changing=true;
  if (destination && typeof destination === 'object') {
   this.scene.restart({room:null,page:destination.page,spawn:205});
   return;
  }
  const spawn=destination===null?330+(this.room % DOORS_PER_HALL)*365+90:205;
  this.scene.restart({room:destination,page:this.page,spawn});
 }
 cartridge(x,title,detail,index){
  const key=JSON.stringify([this.sample[this.room]?.id,index]);
  const used=this.discovered.has(key);
  const block=this.add.rectangle(x,365,64,42,used?0x508d78:0xe8af5b).setStrokeStyle(4,0x192d38);
  const glyph=this.sign(x,365,used?'✓':'↑',18).setOrigin(.5);
  this.sign(x,314,title,14).setOrigin(.5);
  const item={x,title,detail,key,block,glyph};
  block.loot=item;
  this.cartridges.add(block);
  this.blocks.push(item);
  block.setInteractive({useHandCursor:true}).on('pointerdown',()=>this.readItem(item));
 }
 readItem(item){
  this.discovered.add(item.key);
  item.block.setFillStyle(0x508d78);
  item.glyph.setText('✓');
  this.tweens.add({targets:item.glyph,y:355,duration:100,yoyo:true});
  this.feedback.setText('Discovered  ·  '+item.title);
  this.roomNote.setText(String(item.detail||'No description recorded.'));
  const machine=this.sample[this.room];
  this.open(machine);
  const entry=Array.from(document.querySelectorAll('#details [data-item]'))
   .find(element=>element.dataset.item===item.key);
  if(entry)entry.classList.add('selected');
 }
 directory(){
  const list=document.querySelector('#stations');
  list.replaceChildren();
  this.sample.forEach((m,i)=>{
   const button=document.createElement('button');
   button.textContent=m.name;
   if (this.room === i) button.setAttribute('aria-current','location');
   button.onclick=()=>this.travel(i);
   list.appendChild(button);
  });
  if(this.room!==null){
   const exit=document.createElement('button');
   exit.textContent='Return to hall';
   exit.onclick=()=>this.travel(null);
   list.prepend(exit);
  }
 }
 open(m){
  this.closest=m.id;
  this.seen.add(m.id);
  let entries=[...m.nodes];
  if (m.kind==='Access point') {
   const clients=(inventory.connections||[]).filter(c=>c.parent===m.id&&c.source==='hostapd');
   clients.forEach((c)=>{
    const f=JSON.parse(c.facts||'{}');
    const sig=f.signal!=null?' · signal '+f.signal+' dBm':'';
    const flags=f.flags?' · '+f.flags:'';
    entries.push(['Client: '+(c.name||c.mac),(c.mac)+sig+flags]);
   });
  }
  entries.push(['Connections',connectionSummary(m)]);
  const rows=entries.map(([title,detail],index)=>{
   const key=JSON.stringify([this.sample[this.room]?.id,index]);
   return `<div class="node" data-item="${labEscape(key)}"><b>${labEscape(title)}</b><small>${labEscape(detail)}</small></div>`;
  }).join('');
  document.querySelector('#details').innerHTML=`<p class="note">${labEscape(m.kind)} · ${labEscape(inventoryLabel)}</p><h1>${labEscape(m.name)}</h1><p>${labEscape(m.intro)}</p>${rows}`;
  const connections = document.createElement('button');
  connections.textContent = 'Inspect connections';
  connections.onclick = () => inspectConnections(m.id);
  document.querySelector('#details').append(connections);
 }
 update(){const body=this.player.body;let left=this.cursors.left.isDown||this.keys.A.isDown||controls.left,right=this.cursors.right.isDown||this.keys.D.isDown||controls.right;body.setAccelerationX(left&&!right?-850:right&&!left?850:0);const jump=Phaser.Input.Keyboard.JustDown(this.cursors.up)||Phaser.Input.Keyboard.JustDown(this.keys.W)||Phaser.Input.Keyboard.JustDown(this.keys.SPACE)||(controls.jump&&!this.wasJump);this.wasJump=controls.jump;if(jump&&(body.blocked.down||body.touching.down))body.setVelocityY(-505);
if(body.velocity.x<-5)this.player.setFlipX(true);else if(body.velocity.x>5)this.player.setFlipX(false);const near=this.stations.find(s=>Math.abs(s.x-84-this.player.x)<74&&this.player.y>310);if(near&&this.closest!==near.m.id)this.open(near.m);if(!near)this.closest=null}
}
startHouse(() => {window.labGame=new Phaser.Game({type:Phaser.AUTO,parent:'game',width:1024,height:576,backgroundColor:'#4f7f81',pixelArt:true,physics:{default:'arcade',arcade:{gravity:{y:1000},debug:false}},scene:LabRun,scale:{mode:Phaser.Scale.FIT,autoCenter:Phaser.Scale.CENTER_BOTH}});});
