const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');

async function run() {
  const html = fs.readFileSync('index.html', 'utf8');
  const data = JSON.parse(fs.readFileSync(process.argv[2] || 'data.json', 'utf8'));
  for (const issuer of ['SMBC', 'MUFG'])
    assert.ok(data.stores.filter(s => s.card_type === issuer).length >= 25, issuer);
  assert.ok(data.meta.mufg_general, 'MUFG common conditions');
  const keys = data.stores.map(s => s.card_type + ':' + s.name);
  assert.equal(new Set(keys).size, keys.length, 'unique store names per issuer');
  for (const s of data.stores) {
    assert.ok(typeof s.name === 'string' && s.name.trim());
    assert.ok(s.aliases.every(x => typeof x === 'string'));
    assert.ok(Object.values(s.conditions).every(x => typeof x === 'string'));
    assert.equal(new URL(s.source_url).protocol, 'https:');
    if (s.official_list_url) assert.equal(new URL(s.official_list_url).protocol, 'https:');
  }
  const elements = {};
  const el = id => elements[id] ??= {
    value: '', innerHTML: '',
    addEventListener(name, listener) { this.onInput = listener; },
    insertAdjacentHTML(pos, html) { this.innerHTML += html; },
  };
  vm.runInNewContext(html.match(/<script>([\s\S]+?)<\/script>/)[1], {
    URL,
    document: {getElementById: el},
    localStorage: {getItem: () => null, setItem: () => {}},
    async fetch(path) {
      assert.equal(path, './data.json');
      return {ok: true, json: async () => data};
    },
  });
  await new Promise(r => setImmediate(r));
  const search = query => {
    const e = el('search');
    e.value = query;
    e.onInput();
    return el('results').innerHTML;
  };
  for (const q of ['セブン', 'ローソン', 'スタバ']) {
    const h = search(q);
    assert.ok(h.includes('三井住友') && h.includes('三菱UFJ'), q);
  }
  assert.match(search('サイゼ'), /store_list\/saizeriya\.jsp/);
  assert.match(search('KFC'), /store_list\/kfc\.jsp/);
  if (process.env.SNAPSHOT_TEST === '1') {
    assert.match(search('スタバ'), /Apple Pay.*オンライン入金/s);
    assert.match(search('王将'), /テイクアウトネット予約事前決済.*店内モバイルオーダーは対象となりません/s);
    assert.match(search('くら寿司'), /Amexも対象/);
    assert.match(search('スシロー'), /お持ち帰りネット注文.*デリバリーは対象外/s);
    assert.match(search('オーケー'), /Amexも対象.*ネットスーパーのご利用は対象外/s);
    assert.match(search('アカチャンホンポ'), /QUICPayご利用分は、対象外/);
    assert.match(search('ドミー'), /該当なし/);
    assert.match(search('桃菜'), /該当なし/);
    assert.doesNotMatch(html, /対象店舗や条件が大きく異なる場合があります/);
    assert.match(search('ミニストップ'), /2027年2月1日/);
    assert.match(search('UCC Cafe Plaza'), /上島珈琲店/);
  }
  assert.match(search('存在しないチェーン999'), /該当なし/);
  execFileSync(process.execPath, ['verify-ui.cjs', ...(process.argv[2] ? [process.argv[2]] : [])], { stdio: 'inherit' });
  console.log(data.stores.length + ' entries: data schema, store search and official links passed');
}
run().catch(e => {console.error(e);process.exitCode=1;});
