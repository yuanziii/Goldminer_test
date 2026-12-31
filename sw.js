/* 夺金矿坑：把网页和图片存到手机里，没网也能打开玩单人模式 */
const C='gold-v1';
const CORE=['./','index.html','mqtt.min.js',"img/a_deer.png","img/a_hog.png","img/a_marmot.png","img/a_spider.png","img/bg_ice.jpg","img/bg_lava.jpg","img/bg_lobby.jpg","img/bg_mine.jpg","img/bg_sewer.jpg","img/bg_spider.jpg","img/blaster.png","img/blaster_big.png","img/fisher.png","img/fisher_big.png","img/gambler.png","img/gambler_big.png","img/h_blaster.png","img/h_croc.png","img/h_earth.png","img/h_fire.png","img/h_fisher.png","img/h_gambler.png","img/h_gold.png","img/h_pharaoh.png","img/h_princess.png","img/h_santa.png","img/h_strong.png","img/h_thief.png","img/h_water.png","img/h_wood.png","img/p_bag.png","img/p_bell.png","img/p_big.png","img/p_bug.png","img/p_bug0.png","img/p_cane.png","img/p_chest.png","img/p_claw.png","img/p_claw2.png","img/p_crown.png","img/p_crystal.png","img/p_deer.png","img/p_fossil.png","img/p_gem.png","img/p_gift.png","img/p_ginger.png","img/p_hog.png","img/p_marmot.png","img/p_rock.png","img/p_ruby.png","img/p_sign.png","img/p_skull.png","img/p_small.png","img/p_snowman.png","img/p_sock.png","img/p_sock2.png","img/p_tnt.png","img/p_tree.png","img/p_winch.png","img/pharaoh.png","img/pharaoh_big.png","img/princess.png","img/princess_big.png","img/room.jpg","img/s_bombp.png","img/s_egg.png","img/s_egg2.png","img/s_queen.png","img/s_queen2.png","img/s_spider.png","img/s_web.png","img/santa.png","img/santa_big.png","img/strong.png","img/strong_big.png","img/thief.png","img/thief_big.png","img/w_cage_idle.png","img/w_cage_pull.png","img/w_croc_bite.png","img/w_croc_open.png","img/w_croc_stun.png","img/w_croc_swim.png","img/w_gas.png","img/w_gaspop.png","img/w_keysh.png","img/w_lamp.png","img/w_leech.png","img/w_pipe.png","img/w_rat.png","img/w_ripple.png","img/w_rk_hit.png","img/w_rk_idle.png","img/w_rk_out.png","img/w_splash.png","img/w_trash.png","img/w_valve.png"];
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>Promise.all(CORE.map(u=>c.add(new Request(u,{cache:'reload'})).catch(()=>{})))).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{
  const r=e.request,u=new URL(r.url);
  if(r.method!=='GET'||u.origin!==location.origin||u.pathname.indexOf('/api/')>=0||u.pathname.endsWith('/mqtt')||u.pathname.endsWith('sw.js'))return;
  const page=r.mode==='navigate'||u.pathname.endsWith('/')||u.pathname.endsWith('.html');
  if(page){
    /* 网页本身：有网一定拿最新的，保证大家版本一致；没网才用存下来的那份 */
    e.respondWith(fetch(r).then(res=>{if(res.ok){const cp=res.clone();caches.open(C).then(c=>c.put('index.html',cp))}return res}).catch(()=>caches.match('index.html').then(m=>m||caches.match('./'))));
    return;
  }
  /* 图片和脚本：先用存下来的，同时在后台更新 */
  e.respondWith(caches.match(r,{ignoreSearch:true}).then(m=>{
    const net=fetch(r).then(res=>{if(res.ok){const cp=res.clone();caches.open(C).then(c=>c.put(u.pathname,cp))}return res}).catch(()=>m);
    return m||net;
  }));
});
