// Exercise the complete page entrypoint against a stalled WebView2 bridge and virtual clock.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

async function page(api) {
  const elements = new Map();
  const timers = [];
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      textContent: "", dataset: {}, style: {}, addEventListener(type, listener) {this[type] = listener;},
      querySelectorAll() {return [];}, querySelector() {return element("field");}
    });
    return elements.get(id);
  };
  const document = {getElementById: element, querySelector: element, querySelectorAll: () => [],
    addEventListener() {}, documentElement: element("html")};
  const window = {pywebview: api && {api}, addEventListener() {},
    setTimeout(f, ms) {timers.push({f, ms});}};
  const code = fs.readFileSync(path.join(__dirname, "../ui/interface.js"), "utf8");
  vm.runInNewContext(code, {document, window, ResizeObserver: class {observe() {}}});
  await new Promise(resolve => setImmediate(resolve));
  timers.filter(t => t.ms > 1000 && t.ms <= 6000).forEach(t => t.f());
  const read = id => element(id).textContent;
  read.click = id => element(id).click();
  return read;
}

test("a page with no local bridge reports the missing connection", async () => {
  const read = await page(null);
  assert.equal(read("state"), "界面连接失败");
  assert.match(read("step"), /未连接/);
});

test("a broken first snapshot never claims to be interactive", async () => {
  let ready = false;
  const read = await page({options: async () => ({hotkeys: {actions: {}}}),
    poll_state: async () => ({revision: 0, state: null}), ready: () => {ready = true;}});
  assert.equal(ready, false);
  assert.equal(read("state"), "界面连接失败");
  assert.match(read("step"), /首屏/);
});

test("a bridge that never returns the settings shows a startup error", async () => {
  const read = await page({options: () => new Promise(() => {})});
  assert.equal(read("state"), "界面连接失败");
  assert.match(read("step"), /设置/);
});

test("a stalled first snapshot cannot signal readiness", async () => {
  let ready = false;
  const read = await page({options: async () => ({hotkeys: {actions: {}}}),
    poll_state: () => new Promise(() => {}), ready: () => { ready = true; }});
  assert.equal(ready, false);
  assert.equal(read("state"), "界面连接失败");
  assert.match(read("step"), /首屏/);
});

test("stop reaches the bridge ahead of blocked commands and drops queued starts", async () => {
  let release;
  const calls = [];
  const view = await page({options: () => new Promise(() => {}),
    command: action => {
      calls.push(action);
      if (action === "open") return new Promise(resolve => { release = resolve; });
      return Promise.resolve();
    }});
  view.click("directory");
  await new Promise(resolve => setImmediate(resolve));
  view.click("farm-all");
  view.click("stop");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, ["open", "stop"]);
  release();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, ["open", "stop"]);
});
