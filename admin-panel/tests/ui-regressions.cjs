// Optional browser regression test: install Playwright separately; API and maps use local test doubles.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const {createServer}=await import('vite');
 const server=await createServer({root:require('node:path').resolve(__dirname,'..'),server:{host:'127.0.0.1',port:5184,open:false}}); await server.listen();
 const browser=await chromium.launch({headless:true});
 let checks=0; const ok=(name)=>{checks++; console.log('PASS '+name)};
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 const now=new Date().toISOString();
 const cameras=Array.from({length:10},(_,i)=>({camera_id:i+1,title:`Камера ${i+1}`,address:'Москва, ул. Тестовая, 10',source:'/media/demo.mp4',image_width:1920,image_height:1080,calib:null,latitude:55.75,longitude:37.61,is_active:true,created_at:now,updated_at:now}));
 const zones=[{zone_id:101,title:'Зона A',camera_id:1,capacity:10,occupied:6,free_count:4,pay:0},{zone_id:102,title:'Зона B',camera_id:1,capacity:20,occupied:5,free_count:15,pay:100}].map(z=>({...z,zone_type:'standard',is_active:true,location_type:'street',occupancy_updated_at:now,image_polygon:[[0,0],[100,0],[100,100],[0,100]],geometry:{type:'Polygon',coordinates:[[[37.61,55.75],[37.611,55.75],[37.611,55.751],[37.61,55.751],[37.61,55.75]]]},camera_info:cameras[0]}));
 let cameraLimit=10;
 let role='admin'; let posted=null; let patched=null;
 const user=()=>({user_id:role==='admin'?1:2,email:'qa@example.test',full_name:'QA',global_role:role,permissions:role==='admin'?[]:['zones.view'],partner_memberships:[]});
 await context.addInitScript(({user})=>{
   if (!localStorage.getItem('parktrack.session.v1')) localStorage.setItem('parktrack.session.v1',JSON.stringify({accessToken:'test-session',user}));
   window.__maps=[];
   class Collection{constructor(){this.items=[]}add(i){this.items.push(i)}}
   class Placemark{constructor(coords,props,opts){this.coords=coords;this.props=props;this.opts=opts;this.handlers={};this.events={add:(event,fn)=>this.handlers[event]=fn}}}
   class MapMock{constructor(el){this.collections=[];this.container={fitToViewport(){}};this.behaviors={enable(){}};this.geoObjects={add:c=>this.collections.push(c),remove:c=>this.collections=this.collections.filter(x=>x!==c)}; window.__maps.push(this);el.setAttribute('data-map-mock','true')}
    setCenter(){} setBounds(){} destroy(){window.__maps=window.__maps.filter(x=>x!==this)}}
   window.ymaps={ready:fn=>fn(),Map:MapMock,GeoObjectCollection:Collection,Placemark};
 },{user:user()});
 await context.route('**/api/v1/**',async route=>{
   const req=route.request(),u=new URL(req.url()),path=u.pathname.replace('/api/v1','');
   let body={}; let status=200;
   if(path==='/auth/me') body=user();
   else if(path==='/partners') body={items:[],total:0};
   else if(path==='/health') body={status:'ok'};
   else if(path==='/version') body={api_version:'1'};
   else if(path==='/cameras/new') {posted=req.postDataJSON(); cameras.push({...cameras[0],...posted,camera_id:11});body={camera_id:11};status=201;}
   else if(path==='/cameras') {if(role==='user'){status=403;body={detail:'Forbidden'}}else body=cameras.slice(0,cameraLimit)}
   else if(/^\/cameras\/\d+$/.test(path)){const c=cameras.find(c=>c.camera_id===Number(path.split('/').pop()));if(req.method()==='PUT'){patched=req.postDataJSON();Object.assign(c,patched)}body=c}
   else if(path==='/zones') body=Number(u.searchParams.get('offset'))>0?[]:zones.filter(z=>!u.searchParams.get('camera_id')||z.camera_id===Number(u.searchParams.get('camera_id')));
   else if(path.includes('/detections')) body={items:[{detection_run_id:1,raw_snapshot_url:'http://127.0.0.1:5184/sample.png',annotated_snapshot_url:'http://127.0.0.1:5184/sample.png'}]};
   else if(path==='/users/me') body=user();
   else {status=404;body={detail:'Mock not configured: '+path}}
   await route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
 });
 const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:5184/#/cameras');
 await page.locator('.camera-list-item').nth(9).waitFor();
 const sizes=await page.locator('.camera-list-scroll').evaluate(el=>({height:el.clientHeight,scroll:el.scrollHeight,header:el.querySelector('.camera-list-header').getBoundingClientRect().height,row:el.querySelector('.camera-list-item').getBoundingClientRect().height}));
 assert.equal(sizes.height,360);assert.equal(sizes.row,64);assert.equal(sizes.header,40);assert(sizes.scroll>sizes.height);ok('10 camera rows stay in a 360px scroll container (5 visible rows)');
 await page.locator('.camera-list-scroll').evaluate(el=>el.scrollTop=el.scrollHeight);
 assert(await page.locator('.camera-list-scroll').evaluate(el=>el.scrollTop>0));ok('camera list scrolls internally');
 cameraLimit=5; await page.reload(); await page.locator('.camera-list-item').nth(4).waitFor();
 const five=await page.locator('.camera-list-scroll').evaluate(el=>({height:el.clientHeight,scroll:el.scrollHeight}));
 assert.equal(five.height,360);assert.equal(five.scroll,360);ok('exactly five camera rows are fully visible without vertical clipping');
 cameraLimit=20;await page.reload();await page.locator('.camera-list-item').nth(9).waitFor();
 await page.getByRole('button',{name:'+ Добавить камеру',exact:true}).click();
 const form=page.locator('.add-camera-form');
 await form.getByPlaceholder('Название камеры').fill('Новая камера');
 await form.getByPlaceholder('https://... или rtsp://...').fill('/sample.png');
 await form.getByRole('button',{name:'Создать',exact:true}).click();
 assert.equal(posted,null);assert.equal(await form.getByRole('textbox',{name:'Адрес камеры'}).evaluate(el=>el.validationMessage),'Укажите адрес камеры.');ok('camera create requires a readable address');
 await form.getByRole('textbox',{name:'Адрес камеры'}).fill('  Санкт-Петербург, ул. Примерная, 10  ');
 await form.getByRole('button',{name:'Создать',exact:true}).click();
 await page.waitForFunction(()=>!document.querySelector('.add-camera-form'));
 assert.equal(posted.address,'Санкт-Петербург, ул. Примерная, 10');ok('camera creation sends and displays trimmed address');
 const address=page.getByRole('textbox',{name:'Адрес камеры'});
 await address.fill('');
 await page.getByRole('button',{name:'Сохранить настройки',exact:true}).click();
 await page.getByText('Укажите адрес камеры.',{exact:true}).waitFor();
 assert.equal(patched,null);
 await address.fill('Москва, Новый адрес, 20');
 await page.getByRole('button',{name:'Сохранить настройки',exact:true}).click();
 await page.waitForTimeout(150);assert.equal(patched.address,'Москва, Новый адрес, 20');ok('camera editor validates and persists address');
 await page.locator('.camera-list-item').first().click();
 await page.getByRole('button',{name:'Разметить',exact:true}).click();
 await page.waitForURL('**/#/labeler');
 await page.getByRole('button',{name:'+ Добавить зону',exact:true}).waitFor();
 assert.equal(await page.getByText('Настройки камеры',{exact:true}).count(),0);
 assert.equal(await page.getByRole('button',{name:'Сохранить камеру',exact:true}).count(),0);ok('labeler keeps zone controls and removes camera settings');
 await page.locator('.sidebar .list .item').first().click();
 await page.getByRole('button',{name:'Редактировать полигон',exact:true}).click();
 await page.getByText('Tool: editZone',{exact:true}).waitFor();ok('existing zones remain selectable and polygon editing is available');
 await page.goto('http://127.0.0.1:5184/#/parkings');
 await page.locator('.parkings-table .table-row').nth(1).waitFor();
 assert.equal(await page.locator('.parkings-table .table-row').count(),2);
 const rows=await page.locator('.parkings-table .table-row').allTextContents();
 assert(rows[0].includes('Зона A')&&rows[1].includes('Зона B'));
 assert(rows.every(x=>x.includes('Москва, ул. Тестовая, 10')&&x.includes('Работает')));ok('admin parking table shows two zones and manual address');
 await page.goto('http://127.0.0.1:5184/#/');
 await page.locator('.parkings-table .table-row').nth(1).waitFor();
 assert((await page.locator('.metric-card').filter({hasText:'Парковки'}).innerText()).includes('2'));ok('overview counts zones as parkings');
 role='user';
 await page.evaluate(user=>localStorage.setItem('parktrack.session.v1',JSON.stringify({accessToken:'user-session',user})),user());
 // Reload without repeating the admin initialization script.
 await context.clearCookies();
 // Reuse the validated mock setup, with session overridden after document creation.
 await page.reload();
 await page.evaluate(user=>{localStorage.setItem('parktrack.session.v1',JSON.stringify({accessToken:'user-session',user}));},user());
 await page.goto('http://127.0.0.1:5184/#/parkings');
 // auth/me always returns user even if startup script has the earlier role.
 await page.locator('.user-parkings-layout').waitFor();
 assert.equal(await page.locator('.metric-card').filter({hasText:'Свободных мест'}).count(),0);
 assert.equal(await page.locator('.metric-card').count(),3);ok('user overview has three cards, without free-space total');
 await page.getByRole('button',{name:'Добавить «Зона A» в избранное',exact:true}).click();
 await page.waitForTimeout(100);
 let marks=await page.evaluate(()=>window.__maps.flatMap(m=>m.collections.flatMap(c=>c.items)).map(x=>({props:x.props,opts:x.opts})));
 assert(marks.some(m=>decodeURIComponent(m.opts.iconImageHref||'').includes('★')));ok('favorite immediately changes marker to a star with cameras API denied');
 await page.evaluate(()=>window.__maps[0].collections[0].items[0].handlers.click());
 await page.locator('.parking-card h2').getByText('Зона A',{exact:true}).waitFor();
 assert((await page.locator('.parking-card').innerText()).includes('Москва, ул. Тестовая, 10'));ok('star marker remains clickable and opens the parking card');
 await page.locator('.parking-card').getByRole('button',{name:'Убрать «Зона A» из избранного',exact:true}).click();
 await page.waitForTimeout(100);
 marks=await page.evaluate(()=>window.__maps.flatMap(m=>m.collections.flatMap(c=>c.items)).map(x=>x.opts));
 assert(!marks.some(m=>decodeURIComponent(m.iconImageHref||'').includes('★')));ok('removing favorite immediately restores ordinary markers');
 await page.goto('http://127.0.0.1:5184/#/cameras');
 await page.getByText('Для этого раздела у текущей сессии недостаточно прав.',{exact:true}).waitFor();ok('ordinary user cannot open the camera management route');
 assert.equal(errors.length,0,errors.join('\n'));ok('no browser JavaScript errors');
 console.log(`${checks} UI checks passed (API and Yandex SDK mocked)`);
 await browser.close(); await server.close();
})().catch(e=>{console.error(e);process.exit(1)});
