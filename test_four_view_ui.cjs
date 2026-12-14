const {readFileSync} = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {test} = require('node:test');

function page(response) {
  const script = readFileSync(path.join(__dirname, 'four-view.html'), 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
  const ids = new Map(), loads = [], revoked = [], requests = [];
  const canvas = () => ({clearRect() {}, putImageData() {},
    createImageData(w,h) {return {data: new Uint8Array(w*h*4)};}});
  const get = id => {
    if (!ids.has(id)) ids.set(id, {
      files: [], value: '45', getContext: canvas,
      addEventListener(event, callback) {this[event] = callback;}
    });
    return ids.get(id);
  };
  const ctx = vm.createContext({
    document: {getElementById: get, createElement: () => ({click() {}})},
    Image: class { set src(url) { this.url = url; loads.push(this); } },
    URL: {createObjectURL: file => file, revokeObjectURL: url => revoked.push(url)},
    fetch: async (...args) => {requests.push(args); assert.ok(response, 'unexpected request'); return response;},
    setTimeout: callback => callback()
  });
  vm.runInContext(script, ctx);
  // Keep image decode ordering real to the UI; isolate canvas segmentation.
  vm.runInContext("maskImage = image => Array(H).fill((image.url === 'old' ? '0' : '1').repeat(W));", ctx);
  const pick = (view, file) => {
    const element = get(view);
    element.files = file ? [file] : [];
    return element.change();
  };
  const all = async () => {
    for (const view of ['front','back','left','right']) {
      const d = pick(view, view);
      loads.at(-1).onload();
      await d;
    }
    assert.equal(get('build').disabled, false);
  };
  return {get, loads, revoked, requests, ctx, pick, all};
}

test('rejecting a replacement invalidates the previous silhouette', async () => {
  const p = page();
  await p.all();
  const pending = p.pick('front', 'bad');
  assert.equal(p.get('build').disabled, true);
  p.loads.at(-1).onerror(new Error('bad image'));
  await pending;
  assert.equal(p.get('build').disabled, true);
  assert.match(p.get('status').textContent, /画像を読めません/);
  await p.get('build').onclick();
  assert.equal(p.requests.length, 0);
});

test('older image decode cannot overwrite the current selection', async () => {
  const p = page();
  await p.all();
  const first = p.pick('front', 'old'), older = p.loads.at(-1);
  const next = p.pick('front', 'new'), newer = p.loads.at(-1);
  newer.onload(); await next;
  older.onload(); await first;
  assert.equal(vm.runInContext('masks.front[0][0]', p.ctx), '1');
  assert.deepEqual(p.revoked.slice(-2), ['new','old']);
});

test('clearing a file prevents a pending decode from re-enabling generation', async () => {
  const p = page();
  await p.all();
  const pending = p.pick('left', 'new');
  await p.pick('left', null);
  p.loads.at(-1).onload();
  await pending;
  assert.equal(p.get('build').disabled, true);
  assert.equal(vm.runInContext('masks.left === undefined', p.ctx), true);
});


test('only four explicit perfect scores can display a perfect match', async () => {
  const response = {ok: true, blob: async () => 'glb'};
  for (const scores of [null, {front: 1, back: 1, left: 1}, {front: 1, back: 1, left: 1, right: 1}]) {
    response.headers = {get: () => scores && JSON.stringify(scores)};
    const p = page(response);
    await p.all();
    await p.get('build').onclick();
    assert.equal(p.requests[0][0], '/api/visual-hull');
    const input = JSON.parse(p.requests[0][1].body);
    assert.deepEqual(Object.keys(input.views), ['front','back','left','right']);
    assert.equal(input.views.front.length, 64);
    const message = p.get('status').textContent;
    if (!scores || scores.right == null) {
      assert.match(message, /採点できません/);
      assert.doesNotMatch(message, /全方向100%一致/);
    } else {
      assert.match(message, /32×64の採点格子では4面とも100%/);
      assert.match(message, /元画像の解像度では未検証/);
    }
  }
});
