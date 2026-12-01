import os
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'),args=['--no-sandbox','--enable-unsafe-swiftshader'])
 page=b.new_page(viewport={'width':1280,'height':800});errors=[]
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.goto(os.environ.get('LAB_URL', 'http://127.0.0.1:8080'))
 def wait(s): page.wait_for_function('()=>{const g=window.labGame?.scene.getScene("lab");return g?.player && ('+s+')}',timeout=18000)
 def jump():
  page.keyboard.down('Space')
  try:
   wait('g.player.body.velocity.y < 0')
  finally:
   page.keyboard.up('Space')
 def walk(key,condition):
  page.keyboard.down(key);wait(condition);page.keyboard.up(key);page.wait_for_timeout(450)
 wait('g.player.body.blocked.down')
 walk('ArrowRight','g.player.x>293')
 jump();wait('g.room===0')
 wait('g.player.body.blocked.down')
 walk('ArrowRight','g.player.x>317')
 jump();wait('g.discovered.size===1')
 assert page.locator('#details h1').inner_text() == 'Atlas'
 assert 'CT101' in page.locator('#details .selected b').inner_text()
 wait('g.roomNote.text === g.sample[0].nodes[0][1]')
 wait('g.player.body.blocked.down')
 walk('ArrowLeft','g.player.x<165')
 jump();wait('g.room===null')
 page.get_by_role('button',name='Beacon',exact=True).click();wait('g.room===1')
 page.get_by_role('button',name='Router',exact=True).click()
 wait("g.sample[g.room]?.id==='router'")
 page.get_by_role('button',name='Inspect connections').click()
 assert page.locator('#scope').input_value() == 'router'
 page.locator('#additions').check()
 assert page.locator('#edges summary').count() == 1
 page.locator('#edges summary').click()
 assert '192.0.2.11' in page.locator('#edges details[open]').inner_text()
 page.get_by_role('button',name='Enter Beacon').click()
 wait("g.sample[g.room]?.id==='beacon'")
 page.set_viewport_size({'width':390,'height':844})
 page.get_by_role('button',name='Connections',exact=True).click()
 assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
 assert not errors,errors
 print('Game controls, service inspection, router additions, peer navigation and mobile width passed')
 b.close()
