"use strict";

const byId = (id) => document.getElementById(id);
const display = (id, message) => {
  const element = byId(id);
  if (element.textContent !== message) element.textContent = message;
};
const disable = (id, value) => { byId(id).disabled = value; };
const pages = ["home", "materials", "demo"];
const materialButtons = new Map();
const farmCards = new Map();
const stockArt = /* STOCK_ART */ {};
const stockIcon = row => stockArt[row.id] || row.icon;
const demoCards = new Map();
const countFields = [["bag", "背包"], ["box", "仓库"], ["offered", "已献"], ["target", "目标"]];
let farmState;
let bridge;
let commandQueue = Promise.resolve();
let revision = -1;
let lastLog = 0;
let lastNotices = "";
let lastRepairs = "";
let pendingSampleRepair = null;
let lastEnvironmentRows = "";
let initialized = false;
let starting = false;
let uiOptions;
const hotkeyDialog = byId("hotkey-dialog");
const shortcutRows = new Map();
let draftKeys;
let listening = "";
let keyMessage = "";

function stopHelp() {
  return farmState ? "运行中可按 " + farmState.keys.stop + " 停止。" : "请检查工具窗口。";
}

function connectionIssue(message) {
  byId("current").dataset.tone = "error";
  display("state", "界面连接失败");
  display("step", message);
}

let commandGeneration = 0;
function send(action, value = null) {
  if (!bridge) return;
  if (action === "stop") {
    commandGeneration += 1;
    commandQueue = Promise.resolve();
  }
  const generation = commandGeneration;
  commandQueue = commandQueue
    .then(() => generation === commandGeneration ? bridge.command(action, value) : undefined)
    .catch(() => connectionIssue("无法提交操作。" + stopHelp()));
}

function configure(options) {
  uiOptions = options;
  display("material-geometry", `${options.geometry} · 中文 HUD`);
  for (const [action, [title, , group]] of Object.entries(options.hotkeys.actions)) {
    const button = document.createElement("button");
    button.className = "hotkey-row";
    const key = document.createElement("kbd");
    button.append(title, key);
    button.addEventListener("click", () => {
      listening = listening === action ? "" : action;
      keyMessage = "";
      showKeys();
    });
    shortcutRows.set(action, {button, key, title});
    byId("hotkeys-" + group).append(button);
  }
}

function shortcutLabel(chord) {
  const parts = chord.split("+");
  const name = uiOptions.hotkeys.labels[parts.pop()];
  return [...parts, name].join("+");
}

function showKeys() {
  const taken = new Map();
  const conflicts = new Set();
  const game = new Set();
  const {gameKeys, labels, contexts} = uiOptions.hotkeys;
  for (const [id, chord] of Object.entries(draftKeys)) {
    const main = chord.split("+").pop();
    if (gameKeys[main]) game.add(labels[main] + "（" + gameKeys[main] + "）");
    for (const context of contexts[id]) {
      const token = context + "/" + chord;
      if (taken.has(token)) {
        conflicts.add(taken.get(token));
        conflicts.add(id);
      }
      taken.set(token, id);
    }
  }
  for (const [id, {button, key, title}] of shortcutRows) {
    key.textContent = listening === id ? "请按键…" : shortcutLabel(draftKeys[id]);
    button.setAttribute("aria-pressed", String(listening === id));
    button.classList.toggle("duplicate", conflicts.has(id));
    button.title = title + " · " + shortcutLabel(draftKeys[id]);
  }
  const tip = byId("hotkey-status");
  tip.dataset.tone = keyMessage || conflicts.size ? "error" : game.size ? "warning" : "idle";
  tip.textContent = keyMessage || (listening ? "正在设置「" + shortcutRows.get(listening).title + "」，再次点击该项可取消录入。"
    : conflicts.size ? Array.from(conflicts, id => shortcutRows.get(id).title).join("、") + " 存在重复键位，请修改后保存。"
    : game.size ? Array.from(game).join("、") + " 也可能触发游戏操作。工具不会拦截游戏按键，仍可保存。"
    : "启动时请切回游戏。停止键在游戏外也有效。使用小键盘时请开启 Num Lock。");
  disable("hotkey-save", Boolean(listening || conflicts.size));
}

function renderKeys(state) {
  disable("hotkeys-open", !state.idle || state.stallWaitSeconds != null);
  for (const element of document.querySelectorAll("[data-key]")) {
    const text = state.keys[element.dataset.key];
    if (element.textContent !== text) element.textContent = text;
  }
  if (state.task !== "hotkeys") {
    if (hotkeyDialog.open) hotkeyDialog.close();
    return;
  }
  if (!hotkeyDialog.open) {
    draftKeys = {...state.bindings};
    listening = "";
    keyMessage = "";
    showKeys();
    hotkeyDialog.showModal();
  }
  if (state.hotkeyError && state.hotkeyError !== farmState?.hotkeyError) {
    keyMessage = state.hotkeyError;
    showKeys();
  }
}

window.addEventListener("keydown", event => {
  if (!listening || !hotkeyDialog.open) return;
  event.preventDefault();
  event.stopPropagation();
  const code = event.code;
  if (event.repeat || /^(Control|Alt|Shift)(Left|Right)$/.test(code)) return;
  const keys = uiOptions.hotkeys;
  let main = keys.keys[event.keyCode];
  if (code === "NumpadEnter") main = "NumEnter";
  else if (/^(Key[A-Z]|Digit[0-9])$/.test(code)) main = code.slice(-1);
  else if (/^Numpad[0-9]$/.test(code)) main = "Num" + code.slice(-1);
  else if (code === "NumpadDecimal") main = "NumDecimal";
  else if (!main && Object.hasOwn(keys.labels, code)) main = code;
  if (!main || event.metaKey || (event.altKey && ["F4", "Tab", "Space", "Esc"].includes(main))
      || (event.ctrlKey && main === "Esc")
      || (event.ctrlKey && event.altKey && main === "Delete")) {
    keyMessage = "此按键无法录入，请换一个键。";
  } else {
    draftKeys[listening] = [event.ctrlKey && "Ctrl", event.altKey && "Alt",
      event.shiftKey && "Shift", main].filter(Boolean).join("+");
    listening = "";
    keyMessage = "";
  }
  showKeys();
}, true);
byId("hotkeys-open").addEventListener("click", () => send("hotkeys_open"));
byId("hotkey-cancel").addEventListener("click", () => send("hotkeys_cancel"));
hotkeyDialog.addEventListener("cancel", event => {
  event.preventDefault();
  send("hotkeys_cancel");
});
byId("hotkey-reset").addEventListener("click", () => {
  for (const [name, spec] of Object.entries(uiOptions.hotkeys.actions)) draftKeys[name] = spec[1];
  listening = "";
  keyMessage = "";
  showKeys();
});
byId("hotkey-save").addEventListener("click", () => send("hotkeys_save", {...draftKeys}));

function renderLog(rows) {
  const last = rows.at(-1)?.[0] ?? 0;
  if (last === lastLog) return;
  lastLog = last;
  const list = byId("log");
  const scroll = byId("log-scroll");
  const nearEnd = scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 25;
  const items = rows.map(([, stamp, message]) => {
    const item = document.createElement("li");
    const time = document.createElement("time");
    const text = document.createElement("span");
    time.textContent = stamp;
    text.textContent = message;
    item.append(time, text);
    return item;
  });
  list.replaceChildren(...items);
  byId("log-section").hidden = rows.length === 0;
  if (nearEnd) scroll.scrollTop = scroll.scrollHeight;
}

function renderNotices(notices) {
  const signature = JSON.stringify(notices);
  if (signature === lastNotices) return;
  lastNotices = signature;
  byId("route-notices").hidden = notices.length === 0;
  const rows = notices.map(({label, count, detail}) => {
    const row = document.createElement("li");
    const title = document.createElement("span");
    title.textContent = label;
    row.title = detail;
    row.append(title);
    if (count > 1) {
      const total = document.createElement("small");
      total.textContent = `×${count}`;
      total.setAttribute("aria-label", `出现 ${count} 次`);
      row.append(total);
    }
    return row;
  });
  byId("notice-list").replaceChildren(...rows);
}

function renderProfile(state, route) {
  const {record, stop, trial, snapshot} = state.keys;
  const stock = route.active === "default";
  const custom = route.active === "custom";
  display("route-default", stock || !route.hasDefault ? "默认路线" : "恢复默认");
  byId("route-default").setAttribute("aria-pressed", String(stock));
  byId("route-custom").setAttribute("aria-pressed", String(custom));
  disable("route-default", !state.idle || stock || route.draft || !route.hasDefault);
  disable("route-custom", !state.idle || custom || route.draft || !route.hasCustom);
  byId("route-custom").title = route.draft ? `按 ${trial} 试跑并确认通过，或先放弃试录` :
    route.hasCustom ? "切换至已通过的自定义路线" : "录一轮或选已有录像，试跑通过后启用";
  byId("route-auto").checked = route.autoLoadout;
  disable("route-auto", !state.idle || (!route.draft && !custom));
  display("route-auto-label", route.draft ? "试录自动配装" : "自动配装");
  byId("route-draft").hidden = !route.draft;
  disable("route-discard", !state.idle || !route.draft);
  const active = stock ? "默认路线" : "原自定义路线";
  const review = route.status === "pending" ? "点「确认通过」" : `按 ${trial} 试跑并确认通过`;
  display("route-draft-note", route.activeReady ? `首页和演示仍用${active}。${review}后启用新路线。`
    : `${review}后，首页和演示将启用这条路线。`);
  const note = !route.hasDefault ? "缺少随附路线。可补回默认路线包，现有录像仍保留。" :
    !route.autoLoadout ? "请自行准备武器、持握和法术。换图和复活后也不会自动切换。" :
    !route.draft && !route.hasCustom ? `直接按 ${record} 录一轮，按 ${trial} 试跑并确认通过后自动启用自定义路线。` : "";
  display("route-note", note);
  byId("route-note").hidden = !note;
  display("material-record-hint", `选中螺旋剑残骸，按 ${record}。${uiOptions.captureCountdownSeconds} 秒倒计时后站稳 1 秒，打怪、拾取，再回到「最后休息的营火」。松开键鼠等 2 秒，按 ${stop} 停录。最长 ${uiOptions.materialClipSeconds} 秒，${snapshot} 截图。`);
  const prep = route.autoLoadout ? "按录像开头切换预装武器、持握和法术" : "保留当前武器、持握和法术";
  display("material-setup-hint", `回到起点按 ${trial} 试跑，${prep}。请现场核对打怪、拾取和回火，试跑不保存视频。`);
}

function editRoute(action, enabled) {
  send("route_edit", {action, id: farmState.materialRoute, enabled});
}
for (const action of ["default", "custom", "discard"]) {
  byId("route-" + action).addEventListener("click", () => editRoute(action));
}
byId("route-auto").addEventListener("change", event => editRoute("auto", event.target.checked));
byId("route-rebind").addEventListener("click", () => {
  const route = farmState.materialRoutes.find(row => row.id === farmState.materialRoute);
  if (route && route.mismatch) {
    if (farmState.materialRoutes.some(row => row.id === route.mismatch && row.draft)) {
      send("repair_material", route.mismatch);
      return;
    }
    send("route_edit", {action: "rebind", id: route.id, target: route.mismatch, reference: route.reference});
  }
});

function showLocationCheck(state) {
  const button = byId("route-location-check");
  const route = state.materialRoutes.find(row => row.activeMismatch &&
    (state.page === "home" || (state.page === "demo" && state.demoSelection.includes(row.id))));
  button.hidden = !route;
  if (!route) return;
  const target = state.materialRoutes.find(row => row.id === route.activeMismatch);
  button.disabled = !state.idle;
  button.onclick = () => send("repair_material", route.id);
  display(button.id, route.name + " · 录像起点疑似" + target.location + "　核对路线 ›");
}

function revealSampleRepair(state) {
  if (!pendingSampleRepair || state.page !== "materials" ||
      (pendingSampleRepair !== true && pendingSampleRepair !== state.materialRoute)) return;
  pendingSampleRepair = null;
  const advanced = byId("material-advanced");
  advanced.open = true;
  advanced.querySelector("summary").focus({preventScroll: true});
  advanced.scrollIntoView({block: "nearest"});
}

const sampleDialog = byId("sample-dialog");
const sampleOptions = [...sampleDialog.querySelectorAll('input[type="checkbox"]')];

byId("sample-reset").addEventListener("click", () => {
  if (!farmState?.idle || farmState.page !== "materials") return;
  sampleDialog.dataset.material = farmState.materialRoute;
  display("sample-target", byId("pickup-scope").textContent);
  for (const item of sampleOptions) item.checked = item.defaultChecked;
  disable("sample-apply", false);
  sampleDialog.showModal();
});
sampleDialog.addEventListener("change", () => {
  disable("sample-apply", !sampleOptions.some(item => item.checked));
});
byId("sample-apply").addEventListener("click", () => {
  const material = sampleDialog.dataset.material;
  const scopes = sampleOptions.filter(item => item.checked).map(item => item.value);
  if (!sampleDialog.open || !scopes.length) return;
  sampleDialog.close();
  if (farmState.idle && farmState.page === "materials" && farmState.materialRoute === material) {
    send("restore_samples", {material, scopes});
  }
});

function renderAdvanced(state, selected) {
  if (sampleDialog.open && (!state.idle || state.page !== "materials" || sampleDialog.dataset.material !== selected.id)) {
    sampleDialog.close();
  }
  const advanced = byId("material-advanced");
  if (advanced.dataset.material !== selected.id) {
    advanced.dataset.material = selected.id;
    display("pickup-scope", selected.name);
    display("kill-scope", selected.name);
    // A line number and a quantity describe only one material's pickup screenshot.
    byId("sample-slot").value = "1";
    byId("sample-quantity").value = "1";
  }
  for (const id of ["sample-slot", "sample-quantity", "sample-pickup", "sample-kill", "choose-coin", "sample-reset"]) {
    disable(id, !state.idle || state.imagesAvailable === false);
  }
  display("coin-status", state.coinReference ? "已配置" : "未配置");
  byId("coin-status").title = state.coinReference;
  display("choose-coin", state.coinReference ? "更换硬币截图" : "选择硬币截图");
  revealSampleRepair(state);
}

function renderMaterials(state) {
  const routes = state.materialRoutes;
  for (const route of routes) {
    if (!materialButtons.has(route.id)) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "material-option";
      const name = document.createElement("strong");
      name.textContent = route.name;
      const status = document.createElement("span");
      button.append(name, status);
      button.addEventListener("click", () => send("material_route", route.id));
      byId("material-list").append(button);
      materialButtons.set(route.id, {button, status});
    }
    const {button, status} = materialButtons.get(route.id);
    button.setAttribute("aria-pressed", String(route.id === state.materialRoute));
    button.dataset.status = route.status;
    button.disabled = !state.idle;
    const role = route.draft ? "试录 · " : route.active === "custom" ? "自定义 · " : "";
    const text = route.mismatch ? "核对营火" : role + route.label;
    if (status.textContent !== text) status.textContent = text;
    button.classList.toggle("location-alert", !!route.mismatch);
  }
  const selected = routes.find(({id}) => id === state.materialRoute);
  const pending = selected.status === "pending";
  renderProfile(state, selected);
  display("material-total", `${routes.filter(route => route.activeReady).length}/${routes.length} 已启用`);
  display("material-location", selected.name + " · " + selected.location);
  const target = routes.find(row => row.id === selected.mismatch);
  byId("route-mismatch").hidden = !target;
  disable("route-rebind", !state.idle || !target);
  if (target) {
    const note = target.draft ? "请先处理目标试录。" :
      target.hasCustom ? "确认后才替换原路线。" :
      pending || selected.draft ? "改绑后保留试跑状态。" : "改绑后首页和演示同步生效。";
    display("route-mismatch-note", "起点疑似「" + target.location + "」。" + note);
    display("route-rebind", target.draft ? "查看" + target.name : "改绑到" + target.name);
  }
  display("material-reference", (selected.draft ? "试录 · " : "") + (selected.reference || "尚无参考录像"));
  byId("material-reference").title = selected.reference;
  renderAdvanced(state, selected);
  display("material-detail", selected.detail);
  byId("material-detail").hidden = !selected.detail;
  byId("material-attempt-actions").hidden = !pending && !selected.hasAttempt;
  byId("material-review").hidden = !pending;
  byId("material-review-hint").hidden = !pending;
  byId("material-setup-hint").hidden = pending;
  display("material-run-label", state.materialArmed ? "切回游戏按" : "单次试跑");
  display("material-run-key", state.startKey);
  byId("material-run-key").hidden = false;
  disable("material-choose", !state.idle || state.imagesAvailable === false);
  disable("material-record", !state.idle || !!state.deviceIssue);
  disable("material-run", !state.idle || !!state.deviceIssue || !selected.available);
  byId("material-attempt").hidden = !selected.hasAttempt;
  disable("material-attempt", !state.idle || !selected.hasAttempt);
  disable("material-pass", !state.idle || !pending || !selected.available);
  disable("material-fail", !state.idle || !pending);
}

function formatDuration(totalSeconds) {
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor(totalSeconds / 60) % 60;
  const seconds = totalSeconds % 60;
  return [hours, minutes, seconds].map((part) => String(part).padStart(2, "0")).join(":");
}

function renderTimer(state) {
  display("farm-time", formatDuration(state.farmSeconds));
  byId("farm-clock").dataset.running = String(state.farmTiming);
}

const environmentInputs = new Map();
function selectedEnvironment() {
  return [...environmentInputs.keys()].filter(id => environmentInputs.get(id).checked);
}

function renderEnvironment(state) {
  const report = state.environmentCheck;
  const running = report?.running === true;
  const rows = report?.rows ?? [];
  const tone = running ? "active" : !rows.length ? "idle"
    : rows.every((row) => ["success", "manual"].includes(row.tone)) ? "success" : "warning";
  const checked = report?.selected || [];
  const part = checked.length > 0 && checked.length < state.materialRoutes.length;
  const done = rows.some(row => row.tone === "manual") ? "已检查" : "已通过";
  const badge = {idle: "未检查", active: "检查中", success: part ? `已查${checked.length}条` : done, warning: "请核对"}[tone];
  byId("environment-open").dataset.tone = tone;
  display("environment-badge", badge);
  disable("environment-open", !state.idle || !!state.deviceIssue);
  if (!byId("environment-dialog").open) return;
  for (const route of state.materialRoutes) {
    if (!environmentInputs.has(route.id)) {
      const label = document.createElement("label");
      label.className = "checkbox";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.addEventListener("change", () => renderEnvironment(farmState));
      label.append(box, route.name, document.createElement("small"));
      byId("environment-scope").append(label);
      environmentInputs.set(route.id, box);
    }
    const box = environmentInputs.get(route.id);
    box.disabled = !state.idle;
    box.parentElement.lastChild.textContent = route.activeAuto ? "" : "手动";
  }
  const scope = selectedEnvironment();
  const changed = !running && JSON.stringify(checked) !== JSON.stringify(scope);
  const current = state.materialRoutes.find(row => row.id === state.materialRoute);
  display("environment-one", "仅" + current.name);
  disable("environment-all", !state.idle);
  disable("environment-one", !state.idle);
  byId("environment-status").dataset.tone = changed ? "idle" : tone;
  disable("environment-start", !state.idle || !!state.deviceIssue || !scope.length);
  display("environment-status", running ? (state.mousePass
    ? `鼠标穿透中 · ${state.keys.stop} 或切回工具停止　${report.step}` : report.step) : !scope.length ? "请至少选择一条路线。"
    : changed || !rows.length ? `开始后请在 8 秒内切回游戏。按 ${state.keys.stop} 可停止。`
      : tone === "success" ? `已检查 ${scope.length} 条路线。手动配装的项目请自行确认。`
        : "检查结束。请核对提示，调整后可再次检查。");
  byId("environment-results").hidden = changed;
  const serialized = JSON.stringify(rows);
  if (serialized === lastEnvironmentRows) return;
  lastEnvironmentRows = serialized;
  byId("environment-results").replaceChildren(...rows.map((row) => {
    const item = document.createElement("div");
    item.dataset.tone = row.tone;
    const name = document.createElement("dt");
    name.textContent = row.name;
    const detail = document.createElement("dd");
    detail.textContent = row.detail;
    item.append(name, detail);
    return item;
  }));
}

function manualHint(id, routes) {
  const names = routes.filter(row => !row.activeAuto && row.activeReady).map(row => row.name);
  byId(id).hidden = !names.length;
  display(id, names.length ? "手动配装 · " + names.join("、") + "。换图或复活后将沿用当前装备。" : "");
}

function renderFarm(state) {
  farmState = state;
  renderEnvironment(state);
  const confirmed = state.farmCounts.every((row) => row.remaining !== null);
  const countsTone = state.farmPending ? "warning" : confirmed ? "success" : "idle";
  byId("farm-counts").dataset.tone = countsTone;
  display("farm-counts-badge", {idle: "未设定", success: "已设定", warning: "待核对"}[countsTone]);
  const completed = state.farmCounts.filter((row) => row.remaining === 0).length;
  const skipped = state.farmCounts.filter(row => row.goal === 0).length;
  display("farm-completed", skipped === 6 ? "全部跳过" : `${completed - skipped}/${6 - skipped} 已达标`);
  display("farm-all-key", state.farmAllKey);
  const stopMinutes = byId("farm-stop-minutes");
  byId("unlimited-single").checked = state.unlimitedSingle;
  disable("unlimited-single", !state.idle);
  stopMinutes.title = `0 不限时，${state.keys.stop} 停止`;
  stopMinutes.disabled = !state.idle;
  if (stopMinutes !== document.activeElement) stopMinutes.value = state.farmStopMinutes;
  byId("farm-stop-countdown").hidden = state.farmStopSeconds === null;
  display("farm-stop-countdown", state.farmStopSeconds === null ? ""
    : `定时停止还剩 ${formatDuration(state.farmStopSeconds)}`);
  byId("auto-shutdown").checked = state.autoShutdown;
  disable("auto-shutdown", !!state.readOnly);
  byId("auto-shutdown-on-stall").checked = state.autoShutdownOnStall === true;
  disable("auto-shutdown-on-stall", !!state.readOnly);
  const stallMinutes = byId("farm-stall-minutes");
  stallMinutes.disabled = !state.idle || state.stallWaitSeconds != null;
  if (stallMinutes !== document.activeElement) stallMinutes.value = state.farmStallMinutes;
  const limit = state.farmStallMinutes * 60;
  const rotation = uiOptions.switchAfterSeconds;
  const priority = state.autoShutdownOnStall && limit <= rotation;
  const stallHint = byId("farm-stall-hint");
  stallHint.hidden = !priority;
  stallHint.title = `想先尝试换图，请将等待时间设为大于 ${rotation / 60} 分钟。`;
  display("farm-stall-hint", priority ? "关机优先于换图" : "");
  byId("farm-stall").title = `正式刷取连续 ${state.farmStallMinutes} 分钟无击杀，倒计时 ${uiOptions.shutdownDelaySeconds} 秒后关机。按 ${state.keys.stop} 可取消。` + (priority ? stallHint.title : "");
  const warnAfter = state.autoShutdownOnStall ? Math.min(rotation, limit - 60) : rotation;
  const stalled = state.farmNoKillSeconds != null && state.farmNoKillSeconds >= warnAfter;
  byId("farm-stall-status").hidden = !stalled;
  const remaining = limit - state.farmNoKillSeconds;
  const stallAction = remaining > 0 ? `再过 ${formatDuration(remaining)} 进入关机倒计时` : "等待安全停止";
  display("farm-stall-status", stalled
    ? `未识别到击杀 ${formatDuration(state.farmNoKillSeconds)} · ${state.autoShutdownOnStall ? stallAction : "继续尝试恢复"}`
    : "");
  const shutdownLabel = state.shutdownReason === "auto_shutdown_on_stall" ? "异常自动关机" : "刷齐后自动关机";
  let powerNotice = "";
  if (state.stallWaitSeconds != null) {
    powerNotice = `刷取中断 · ${formatDuration(state.stallWaitSeconds)} 后进入异常关机倒计时，按 ${state.keys.stop} 取消。`;
  } else if (state.shutdownSeconds != null) {
    powerNotice = `${shutdownLabel} · 电脑将在 ${state.shutdownSeconds} 秒后关机。按 ${state.keys.stop} 取消。`;
  }
  byId("shutdown-countdown").hidden = !powerNotice;
  display("shutdown-countdown", powerNotice);
  const pending = state.idle && state.farmPending;
  const waiting = state.page === "home" && state.startCountdown !== null;
  display("farm-all-label", waiting && state.armedKey === state.farmAllKey ? "等待启动" : "一键刷齐");
  const hint = waiting ? campaignCountdown(state) : state.farmError || (pending ? `${pending.name}有一轮待核对` :
    state.unlimitedSingle ? `单刷按 ${state.keys.stop} 或定时停止，一键刷齐仍按目标。` :
    confirmed ? "" : "在「数量与目标」中填写，或从存档核对。");
  display("farm-hint", hint);
  byId("farm-hint").hidden = !hint;
  manualHint("farm-manual", state.materialRoutes);
  disable("farm-all", !state.idle || !!state.deviceIssue || completed === 6);
  disable("farm-counts", !state.idle);
  byId("farm-pending").hidden = !pending;
  for (const row of state.farmCounts) {
    if (!farmCards.has(row.id)) {
      const card = document.createElement("article");
      card.className = "farm-card";
      const image = document.createElement("img");
      image.alt = "";
      const title = document.createElement("strong");
      title.textContent = row.name;
      const progress = document.createElement("span");
      const rate = document.createElement("span");
      rate.className = "secondary";
      const button = document.createElement("button");
      button.className = "button";
      const action = document.createElement("span");
      const key = document.createElement("kbd");
      button.append(action, " ", key);
      button.addEventListener("click", () => send("farm_start", row.id));
      card.append(image, title, progress, rate, button);
      byId("farm-cards").append(card);
      farmCards.set(row.id, {image, progress, rate, button, action, key});
    }
    const {image, progress, rate, button, action, key} = farmCards.get(row.id);
    if (key.textContent !== row.shortcut) key.textContent = row.shortcut;
    const profile = state.materialRoutes.find(route => route.id === row.id);
    const custom = profile.active === "custom";
    image.parentElement.classList.toggle("custom-route", custom);
    button.title = (custom ? (profile.activeAuto ? "自定义路线" : "自定义路线 · 手动配装") : "默认路线")
      + " · " + profile.location + " · " + profile.activeReference;
    button.setAttribute("aria-label", `只刷${row.name}，${row.shortcut}`);
    const label = waiting && state.armedKey === row.shortcut ? "等待启动" : state.unlimitedSingle ? "不限量" : "单刷";
    if (action.textContent !== label) action.textContent = label;
    const icon = stockIcon(row);
    image.hidden = !icon;
    if (icon && image.getAttribute("src") !== "data:image/png;base64," + icon) {
      image.src = "data:image/png;base64," + icon;
    }
    progress.textContent = row.remaining === null ? "待确认" : row.goal === 0 ? "已跳过"
      : row.remaining === 0 ? `已达标 · ${row.goal}` : `还差 ${row.remaining} / ${row.goal}`;
    progress.title = row.remaining === null ? "" : `背包 ${row.bag} · 仓库 ${row.box} · 已献 ${row.offered}`;
    rate.hidden = !row.kills;
    rate.textContent = row.kills ? `爆率 ${(100 * row.drops / row.kills).toFixed(1)}% · ${row.drops}/${row.kills}` : "";
    button.disabled = !state.idle || !!state.deviceIssue || (!state.unlimitedSingle && row.remaining === 0);
  }
  renderCounts(state);
}

function campaignCountdown(state) {
  const lock = state.armedKey.includes("小键盘") ? "开启 Num Lock，" : "";
  return `还有 ${state.startCountdown} 秒。${lock}切回游戏按 ${state.armedKey}。${state.keys.stop} 取消。`;
}

function renderDemo(state) {
  byId("demo-retry").hidden = !state.demoRetry;
  byId("demo-controls").hidden = Boolean(state.demoRetry);
  const icons = new Map(state.farmCounts.map(row => [row.id, stockIcon(row)]));
  const selected = new Set(state.demoSelection);
  let readyCount = 0;
  for (const route of state.materialRoutes) {
    if (!demoCards.has(route.id)) {
      const label = document.createElement("label");
      label.className = "demo-card checkbox";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.setAttribute("aria-label", route.name);
      const copy = document.createElement("span");
      const name = document.createElement("strong");
      name.textContent = route.name;
      const status = document.createElement("small");
      const result = document.createElement("small");
      result.className = "demo-result";
      result.hidden = true;
      copy.append(name, status, result);
      const image = document.createElement("img");
      image.alt = "";
      label.append(input, copy, image);
      byId("demo-routes").append(label);
      const card = {input, status, result, image};
      input.addEventListener("change", () => send("demo_select", {id: route.id, selected: input.checked}));
      demoCards.set(route.id, card);
    }
    const card = demoCards.get(route.id);
    card.status.title = route.location + " · " + route.activeReference;
    const ready = route.activeReady;
    if (ready) readyCount++;
    card.input.checked = selected.has(route.id);
    card.input.disabled = !state.idle || !ready;
    const detail = !route.activeReady ? (route.draft ? "尚未启用" : route.label)
      : !route.activeAuto ? "手动配装" : route.active === "custom" ? "自定义路线" : route.location;
    if (card.status.textContent !== detail) card.status.textContent = detail;
    const retrying = route.id === state.demoRetry;
    const last = retrying ? "正在重试" : state.demoResults[route.id] || "";
    if (card.result.textContent !== last) {
      card.result.textContent = last;
      card.result.hidden = !last;
      card.result.dataset.tone = last === "首次完成" ? "success"
        : retrying ? "active" : last === "重试完成" ? "retry" : "warning";
    }
    const icon = icons.get(route.id);
    card.image.hidden = !icon;
    if (icon) {
      const source = `data:image/png;base64,${icon}`;
      if (card.image.getAttribute("src") !== source) card.image.src = source;
    }
  }
  display("demo-count", `已选 ${selected.size} 项 · ${readyCount}/${demoCards.size} 可演示`);
  display("demo-start-label", state.demoArmed ? "等待启动" : "开始演示");
  display("demo-start-key", state.keys.demo);
  manualHint("demo-manual", state.materialRoutes.filter(row => selected.has(row.id)));
  disable("demo-start", !state.idle || !!state.deviceIssue || selected.size === 0);
  byId("demo-settings").hidden = readyCount === demoCards.size;
  disable("demo-settings", !state.idle);
  display("demo-hint", state.demoArmed ? campaignCountdown(state) : !readyCount
    ? "请先在路线设置通过单次试跑。"
    : selected.size === 0 ? "勾选至少一条路线。"
      : `在传火祭祀场落点按 ${state.keys.demo} 启动。每轮尝试用 1 枚硬币，不录像。`);
}

function renderRepairs(state) {
  const signature = JSON.stringify([state.repairs, state.idle]);
  if (signature === lastRepairs) return;
  lastRepairs = signature;
  byId("route-repairs").hidden = !state.repairs.length;
  byId("repair-list").replaceChildren(...state.repairs.map((repair) => {
    const row = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = repair.title;
    row.append(title);
    if (repair.detail) {
      const detail = document.createElement("p");
      detail.className = "secondary";
      detail.textContent = repair.detail;
      row.append(detail);
    }
    const instruction = document.createElement("p");
    instruction.textContent = repair.instruction;
    row.append(instruction);
    if (repair.action) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button";
      button.disabled = !state.idle;
      if (repair.action === "counts") {
        button.textContent = "设定数量目标";
        button.addEventListener("click", openFarmCounts);
      } else {
        const samples = repair.area === "samples";
        button.textContent = samples ? "去高级设置" : "去路线设置";
        button.addEventListener("click", () => {
          pendingSampleRepair = samples ? (repair.material || true) : null;
          if (repair.material) send("repair_material", repair.material);
          else send("page", "materials");
          // Selecting the already-visible route might not create a new state revision.
          if (samples) revealSampleRepair(farmState);
        });
      }
      row.append(button);
    }
    return row;
  }));
}

byId("demo-start").addEventListener("click", () => send("demo_start"));
byId("demo-settings").addEventListener("click", () => send("page", "materials"));

const countDialog = byId("farm-dialog");
const countForm = byId("farm-count-form");
const characterSelect = byId("inventory-players");
let countSession = null;
let displayedPreview = -1;
let draftSlot = null;
let baseDraft = null;
const drafts = new Map();

function readDraft() {
  return Object.fromEntries(farmState.farmCounts.map(({id}) => [id,
    Object.fromEntries(countFields.map(([field]) => [field, fieldOf(id, field).value]))]));
}

function showZeroAction() {
  const onlyOffered = Boolean(farmState.inventory?.preview);
  const query = onlyOffered ? 'input[name$=".offered"]:placeholder-shown' :
    'input[name]:not([name$=".target"]):placeholder-shown';
  byId("farm-zero").hidden = !countForm.querySelector(query);
  display("farm-zero", onlyOffered ? "空白已献填 0" : "空白填 0");
}

function fieldOf(id, field) {
  return countForm.elements.namedItem(id + "." + field);
}

function countRow(row) {
  const line = document.createElement("tr");
  const heading = document.createElement("th");
  heading.scope = "row";
  const item = document.createElement("span");
  item.className = "farm-count-item";
  if (stockIcon(row)) {
    const image = document.createElement("img");
    image.className = "farm-count-icon";
    image.alt = "";
    image.src = "data:image/png;base64," + stockIcon(row);
    item.append(image);
  }
  const label = document.createElement("span");
  label.textContent = row.name;
  const rewards = document.createElement("small");
  rewards.id = "rewards-" + row.id;
  label.append(rewards);
  item.append(label);
  heading.append(item);
  line.append(heading);
  const fields = {};
  for (const [field, title] of countFields) {
    const cell = line.insertCell();
    const input = document.createElement("input");
    input.type = "number";
    input.inputMode = "numeric";
    input.min = "0";
    input.max = "999999";
    input.required = true;
    input.placeholder = "—";
    input.value = (field === "target" ? row.goal : row[field]) ?? "";
    input.name = row.id + "." + field;
    input.setAttribute("aria-label", row.name + title);
    if (field === "target") input.title = "累计目标，填 0 跳过";
    const before = document.createElement("small");
    input.dataset.before = input.value;
    cell.append(input, before);
    fields[field] = input;
  }
  const remaining = line.insertCell();
  remaining.className = "farm-count-remaining";
  const output = document.createElement("output");
  output.setAttribute("aria-label", row.name + "还差");
  remaining.append(output);
  const update = () => {
    const inputs = Object.values(fields);
    for (const input of inputs) {
      const changed = input.dataset.before !== input.value;
      input.classList.toggle("changed", changed);
      const original = changed && input.dataset.before ? "原 " + input.dataset.before : "";
      const fromSave = input.dataset.saved && input.dataset.saved !== input.value
        ? "档 " + input.dataset.saved : "";
      input.nextElementSibling.textContent = fromSave || original;
      if (input.dataset.saved !== undefined) {
        input.title = [original, fromSave].filter(Boolean).join(" · ");
      }
    }
    const {bag, box, offered, target} = fields;
    const left = inputs.every(input => input.validity.valid)
      ? Math.max(0, target.valueAsNumber - bag.valueAsNumber - box.valueAsNumber - offered.valueAsNumber)
      : null;
    remaining.dataset.complete = String(left === 0);
    output.textContent = target.value === "0" ? "跳过" : left === null ? "—" : left === 0 ? "达标" : String(left);
    showZeroAction();
  };
  for (const input of Object.values(fields)) input.addEventListener("input", update);
  update();
  return line;
}

function writeCount(id, field, value) {
  const input = fieldOf(id, field);
  input.value = value ?? "";
  input.dispatchEvent(new Event("input"));
}

function selectedInventory() {
  return farmState.inventory?.preview?.players.find(p => p.slot === Number(characterSelect.value));
}

function previewCharacter() {
  if (draftSlot !== null) drafts.set(draftSlot, readDraft());
  const player = selectedInventory();
  draftSlot = player?.slot ?? null;
  const draft = drafts.get(draftSlot);
  for (const row of farmState.farmCounts) {
    const record = player?.rows[row.id];
    for (const [field] of countFields) {
      const fromSave = field === "bag" || field === "box";
      const input = fieldOf(row.id, field);
      if (fromSave) input.dataset.saved = record?.[field] ?? "";
      const initial = fromSave && record ? record[field] : baseDraft[row.id][field];
      writeCount(row.id, field, draft ? draft[row.id][field] : initial);
    }
    const label = byId("rewards-" + row.id);
    label.textContent = !record ? "" : record.bag === null ? "库存待核对" :
      record.needed === null ? "奖励待核对" : record.needed === 0 ? "奖励已齐" :
      "奖励 " + record.done + "/" + record.total;
    label.classList.toggle("complete", record?.needed === 0);
  }
  byId("farm-achievement").hidden = !player;
  byId("farm-reconcile").checked = false;
  display("count-description", player ? "橙框为改动，请核对已献和目标。" : "请选择角色。");
  updateCountControls(farmState.inventory);
}

function updateCountControls(flow) {
  const locked = flow.busy || Boolean(flow.preview && !selectedInventory());
  for (const input of countForm.querySelectorAll("input")) input.disabled = locked;
  for (const id of ["farm-zero", "farm-preset", "farm-achievement", "farm-count-save"]) disable(id, locked);
}

function renderCounts(state) {
  const flow = state.inventory;
  if (!flow) {
    if (countDialog.open) {
      countDialog.close();
      byId("farm-count-body").replaceChildren();
      characterSelect.replaceChildren();
      display("inventory-stamp", "");
      drafts.clear();
      draftSlot = baseDraft = null;
    }
    countSession = null;
    return;
  }
  if (countSession !== flow.session) {
    countSession = flow.session;
    displayedPreview = -1;
    byId("farm-count-body").replaceChildren(...state.farmCounts.map(countRow));
    showZeroAction();
    byId("farm-reconcile-row").hidden = !state.farmPending;
    byId("farm-reconcile").checked = false;
    byId("farm-achievement").hidden = true;
    byId("farm-legacy-hint").hidden = state.farmCounts[0].bag !== null || state.concordRemaining === state.farmCounts[0].preset;
    display("farm-legacy-hint", "旧记录 · 约定之证还差 " + state.concordRemaining + " 个");
    display("count-description", "还差 = 目标 − 背包 − 仓库 − 已献");
    if (!countDialog.open) countDialog.showModal();
  }
  const preview = flow.preview;
  if (displayedPreview !== flow.revision) {
    displayedPreview = flow.revision;
    characterSelect.replaceChildren();
    byId("inventory-status").hidden = !preview;
    if (preview) {
      if (!baseDraft) baseDraft = readDraft();
      drafts.clear();
      draftSlot = null;
      if (preview.players.length > 1) characterSelect.append(new Option("选择角色", ""));
      for (const player of preview.players) characterSelect.append(new Option(player.label, String(player.slot)));
      display("inventory-stamp", "存档 " + preview.saved);
      byId("farm-legacy-hint").hidden = true;
      previewCharacter();
      if (flow.focus && state.farmCounts.some(row => row.id === flow.focus)) {
        const target = fieldOf(flow.focus, "target");
        target.closest("tr").classList.add("atlas-focus");
        target.focus();
      }
    }
  }
  characterSelect.disabled = flow.busy || !preview;
  display("farm-import", flow.busy ? "检测中…" : preview ? "重新检测" : "从存档核对");
  display("farm-count-save", preview ? "确认更新" : "保存");
  display("inventory-error", flow.error);
  byId("inventory-error").hidden = !flow.error;
  disable("farm-import", flow.busy);
  updateCountControls(flow);
  byId("farm-reconcile").required = Boolean(state.farmPending);
}

function openFarmCounts() { send("counts_open"); }
byId("farm-counts").addEventListener("click", openFarmCounts);
byId("farm-import").addEventListener("click", () => {
  disable("farm-import", true);
  disable("farm-count-save", true);
  send("inventory_preview");
});
characterSelect.addEventListener("change", previewCharacter);
byId("farm-count-cancel").addEventListener("click", () => send("counts_cancel"));
countDialog.addEventListener("cancel", event => { event.preventDefault(); send("counts_cancel"); });
byId("farm-zero").addEventListener("click", () => {
  for (const row of farmState.farmCounts) {
    const fields = farmState.inventory.preview ? ["offered"] : ["bag", "box", "offered"];
    for (const field of fields) {
      const input = fieldOf(row.id, field);
      if (!input.value && !input.validity.badInput) writeCount(row.id, field, 0);
    }
  }
});
byId("farm-preset").addEventListener("click", () => {
  for (const row of farmState.farmCounts) writeCount(row.id, "target", row.preset);
});
byId("farm-achievement").addEventListener("click", () => {
  const player = selectedInventory();
  if (!player) return;
  for (const row of farmState.farmCounts) {
    const record = player.rows[row.id];
    if (record.needed !== null) writeCount(row.id, "target", record.needed);
  }
});
countForm.addEventListener("keydown", event => {
  if (event.key === "Enter" && event.target.tagName === "INPUT") event.preventDefault();
});
countForm.addEventListener("submit", event => {
  event.preventDefault();
  const flow = farmState.inventory;
  const player = selectedInventory();
  if (!flow || flow.busy || (flow.preview && !player) || !countForm.reportValidity()) return;
  const rows = Object.fromEntries(farmState.farmCounts.map(({id}) => [id, Object.fromEntries(
    countFields.map(([field]) => [field, fieldOf(id, field).valueAsNumber]))]));
  send("farm_counts", {rows, reconcile: byId("farm-reconcile").checked, session: countSession,
    revision: displayedPreview, slot: player?.slot, confirm: Boolean(player)});
});
byId("sample-pickup").addEventListener("click", () => {
  const slot = byId("sample-slot"), quantity = byId("sample-quantity");
  if (!slot.reportValidity() || !quantity.reportValidity()) return;
  send("farm_sample", {kind: "pickup", material: farmState.materialRoute,
    slot: slot.valueAsNumber, quantity: quantity.valueAsNumber});
});
byId("sample-kill").addEventListener("click", () =>
  send("farm_sample", {kind: "kill", material: farmState.materialRoute}));

function render(state) {
  renderKeys(state);
  for (const page of pages) {
    const selected = page === state.page;
    const tab = byId("tab-" + page);
    tab.disabled = false;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    byId(page).hidden = !selected;
  }
  disable("stop", !state.canStop);
  byId("stop").classList.toggle("passing", !!state.mousePass);
  display("stop-label", state.mousePass ? "鼠标穿透中" : "停止");
  byId("window-on-top").checked = state.windowOnTop;
  disable("window-on-top", !!state.readOnly);

  renderMaterials(state);
  showLocationCheck(state);
  renderFarm(state);
  renderTimer(state);
  renderDemo(state);

  byId("current").dataset.tone = state.deviceIssue ? "warning" : state.tone;
  display("state", state.readOnly ? "只读模式" : state.deviceIssue ? "操作暂不可用" : state.state);
  display("step", state.deviceIssue || state.step);
  display("progress", state.progress);
  byId("progress").hidden = !state.progress;
  renderRepairs(state);
  renderNotices(state.routeNotices);
  renderLog(state.log);
  display("path", state.path || "");
  byId("records").hidden = !state.path && !state.hasImage;
  byId("directory").hidden = !state.path;
  byId("image").hidden = !state.hasImage;
  byId("path").hidden = !state.path;
  byId("path").title = state.path;
  disable("directory", !state.idle || !state.path);
  disable("image", !state.idle || !state.hasImage);
  disable("all", !state.idle);
}

for (const page of pages) {
  const tab = byId("tab-" + page);
  tab.addEventListener("click", () => send("page", page));
  tab.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const offset = event.key === "ArrowLeft" ? -1 : 1;
    const next = event.key === "Home" ? pages[0] : event.key === "End" ? pages.at(-1)
      : pages[(pages.indexOf(page) + offset + pages.length) % pages.length];
    byId("tab-" + next).focus();
    send("page", next);
  });
}
for (const [id, action, value] of [
  ["farm-all", "farm_start"], ["farm-pending", "open", "farm_pending"],
  ["choose-coin", "choose_coin"],
  ["stop", "stop"], ["image", "open", "image"],
  ["directory", "open", "directory"], ["all", "open", "all"],
  ["material-choose", "choose_material_reference"], ["material-record", "material_capture", "capture"],
  ["material-run", "material_trial"],
  ["material-attempt", "open", "material_attempt"], ["material-pass", "material_review", true],
  ["material-fail", "material_review", false],
]) {
  byId(id).addEventListener("click", () => send(action, value));
}
byId("auto-shutdown").addEventListener("change", (event) => send("auto_shutdown", event.currentTarget.checked));
byId("auto-shutdown-on-stall").addEventListener("change", (event) => send("auto_shutdown_on_stall", event.currentTarget.checked));
byId("unlimited-single").addEventListener("change", (event) => send("unlimited_single", event.currentTarget.checked));
byId("window-on-top").addEventListener("change", (event) => send("window_on_top", event.currentTarget.checked));
byId("environment-open").addEventListener("click", () => {
  byId("environment-dialog").showModal();
  renderEnvironment(farmState);
});
byId("environment-dialog").addEventListener("close", () => send("environment_cancel"));
for (const scope of ["one", "all"]) {
  byId("environment-" + scope).addEventListener("click", () => {
    for (const [id, box] of environmentInputs) box.checked = scope === "all" || id === farmState.materialRoute;
    renderEnvironment(farmState);
  });
}
byId("environment-start").addEventListener("click", () => {
  disable("environment-start", true);
  send("environment_check", selectedEnvironment());
});
function bindMinutes(id, action, field) {
  const input = byId(id);
  input.addEventListener("change", () => {
    if (input.reportValidity()) send(action, input.valueAsNumber);
    else input.value = farmState[field];
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter") input.blur();
    if (event.key === "Escape") {
      input.value = farmState[field];
      input.blur();
    }
  });
}
bindMinutes("farm-stop-minutes", "farm_stop_minutes", "farmStopMinutes");
bindMinutes("farm-stall-minutes", "farm_stall_minutes", "farmStallMinutes");
const masthead = document.querySelector(".masthead");
const utilities = masthead.querySelector(".banner-utilities");
const quantityButton = byId("farm-counts");
const demoTab = byId("tab-demo");
const clock = byId("farm-clock");
const headerObserver = new ResizeObserver(() => {
  const height = masthead.getBoundingClientRect().height;
  const area = utilities.getBoundingClientRect();
  const buttonWidth = quantityButton.getBoundingClientRect().width;
  const leftEdge = demoTab.getBoundingClientRect().right;
  const rightEdge = clock.getBoundingClientRect().left;
  const desiredOffset = (leftEdge + rightEdge - area.left - area.right) / 2;
  const offsetLimit = Math.max(0, (area.width - buttonWidth) / 2);
  const offset = rightEdge - leftEdge >= buttonWidth
    ? Math.max(-offsetLimit, Math.min(offsetLimit, desiredOffset)) : 0;
  document.documentElement.style.setProperty("--masthead-height", `${height}px`);
  utilities.style.setProperty("--utilities-offset", `${offset}px`);
});
for (const element of [masthead, utilities, quantityButton, demoTab, clock]) {
  headerObserver.observe(element, {box: "border-box"});
}

async function start() {
  if (starting || initialized) return;
  starting = true;
  bridge = window.pywebview.api;
  try {
    const options = await bridge.options();
    configure(options);
    async function poll() {
      try {
        const update = await bridge.poll_state(revision, document.hidden === true);
        if (update) {
          render(update.state);
          revision = update.revision;
          if (!initialized) {
            initialized = await bridge.ready(options.startupId, revision);
            if (!initialized) throw new Error("未能确认首屏状态");
          }
        }
      } catch {
        connectionIssue("无法刷新状态。" + stopHelp());
        revision = -1;
      }
      window.setTimeout(poll, 150);
    }
    await poll();
  } catch {
    connectionIssue("无法读取工具设置。请关闭后重新打开。");
  }
}
window.addEventListener("pywebviewready", start);
if (window.pywebview?.api) start();
window.setTimeout(() => {
  if (!initialized) connectionIssue(uiOptions ? "读取首屏状态超时。请检查启动窗口。" :
    starting ? "读取设置超时。请检查启动窗口。" : "未连接到本地程序。请检查启动窗口。");
}, 6000);
