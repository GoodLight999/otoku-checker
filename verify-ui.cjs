const vm = require('node:vm'), fs = require('node:fs'), assert = require('node:assert/strict');
const html = fs.readFileSync('index.html','utf8');
const data = JSON.parse(fs.readFileSync(process.argv[2] || 'data.json'));
const tick = () => new Promise(r => setImmediate(r));
const js = html.match(/<script>([\s\S]+?)<\/script>/)[1];
function boot(mode, fetch) {
  const elements = new Map(), storage = new Map([['otoku-rate-smbc','8']]);
  function el(id) { if (!elements.has(id)) elements.set(id, {
    value:'',innerHTML:'', hidden:true, addEventListener(k,fn){this[k]=fn},insertAdjacentHTML(_,h){this.innerHTML+=h}
  }); return elements.get(id); }
  const env={ URL, document:{getElementById:el},fetch };
  Object.defineProperty(env, 'localStorage', { get() {
    if(mode==='blocked') throw new DOMException('Storage blocked','SecurityError');
    return { getItem:k=>storage.get(k), setItem(k,v) { if(mode==='quota') throw new DOMException('Quota','QuotaExceededError'); storage.set(k,v); }};
  }});
  vm.runInNewContext(js, env);
  return {el,storage,search(value){el('search').value=value;el('search').input();return el('results').innerHTML;}};
}
const ok=()=>({ok:true,json:async()=>data});
(async()=>{
 for(const mode of ['normal','blocked','quota']){
   let resolve;const a=boot(mode,()=>new Promise(r=>resolve=r));
   assert.match(a.search('モス'),/読み込み中/);
   resolve(ok());await tick();
   assert.match(a.el('results').innerHTML,/モス/);
   a.el('smbc-rate').value='2.5';a.el('smbc-rate').input();
   assert.match(a.el('results').innerHTML,/2\.5<span/);
   if(mode==='normal') assert.equal(a.storage.get('otoku-rate-smbc'),'2.5');
 }
 let calls=0;
 const a=boot('normal',async()=>{calls++;return calls===1?{ok:false,status:503}:ok();});
 await tick();
 assert.match(a.search('モス'),/読み込みエラー/);
 assert.equal(a.el('retry-load').hidden,false);
 a.el('retry-load').click();await tick();
 assert.equal(a.el('retry-load').hidden,true);
 assert.match(a.el('results').innerHTML,/モス/);
 assert.match(a.search('存在しないチェーン999'),/該当なし/);
 const invalid=boot('normal',async()=>({ok:true,json:async()=>({wrong:true})}));await tick();
 assert.match(invalid.search('モス'),/読み込みエラー/);
 console.log('UI regression checks passed: storage blocked, quota full, loading, HTTP 503 and retry, invalid JSON shape, zero matches');
})().catch(e=>{console.error(e);process.exitCode=1});
