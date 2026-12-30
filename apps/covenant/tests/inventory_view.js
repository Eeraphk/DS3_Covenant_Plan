// Regression checks included only in the temporary, isolated WebView2 fixture.
async function checkInventoryView() {
  const tests = [];
  const assert = (value, label) => {
    if (!value) throw new Error(label);
    tests.push(label);
  };
  async function until(condition, label) {
    const stop = Date.now() + 6000;
    while (Date.now() < stop && !condition()) {
      await new Promise(resolve => window.setTimeout(resolve, 75));
    }
    assert(condition(), label);
  }
  try {
    await until(() => farmState?.farmCounts.length === 6, "six cards");
    assert(document.documentElement.scrollWidth <= window.innerWidth + 1, "header fits window");
    const tabs = document.querySelector(".masthead-controls .tabs");
    const pin = byId("window-on-top").closest("label").getBoundingClientRect();
    const nav = tabs.getBoundingClientRect();
    assert(!byId("atlas-open") && !byId("atlas-label") && tabs.children.length === 3,
      "no reverse atlas entry in the farming window");
    assert(nav.right < pin.left && pin.top >= nav.top && pin.bottom <= nav.bottom,
      "window pin stays on the same line as the tabs");
    assert(byId("log-section").hidden && byId("records").hidden, "hide unused diagnostic controls");
    assert([...document.querySelectorAll(".farm-card button")].every(el =>
      el.scrollWidth <= el.clientWidth + 1), "card buttons fit");
    assert([...document.querySelectorAll(".farm-card strong")].every(el =>
      el.offsetHeight <= parseFloat(getComputedStyle(el).lineHeight) * 1.5), "six names stay on one line");
    const button = byId("farm-counts");
    const changed = (id, field) => fieldOf(id, field).classList.contains("changed");
    const value = (id, field) => fieldOf(id, field).value;
    const choose = slot => {
      characterSelect.value = String(slot);
      characterSelect.dispatchEvent(new Event("change"));
    };
    send("fixture_handoff");
    await until(() => countDialog.open && characterSelect.options.length === 1, "one incoming role opens preview");
    assert(characterSelect.value === "1" && value("sunlight", "bag") === "3", "handed-off role is selected");
    assert(fieldOf("sunlight", "target").closest("tr").classList.contains("atlas-focus"),
           "requested material is highlighted");
    assert(value("sunlight", "target") === "120", "handoff preserves over-30 custom goal");
    writeCount("sunlight", "target", 225);
    byId("farm-count-cancel").click();
    await until(() => !countDialog.open, "cancel handed-off preview");
    assert(farmState.farmCounts[1].goal === 120 && farmState.farmCounts[1].bag === 4, "discard external draft");
    button.click();
    await until(() => countDialog.open, "quantity dialog opens");
    assert(countForm.querySelectorAll("input[type=number]").length === 24, "24 editable numbers");
    assert(value("sunlight", "target") === "120", "saved target above 30");
    writeCount("sunlight", "offered", 7);
    assert(changed("sunlight", "offered"), "edited highlight");
    byId("farm-import").click();
    await until(() => characterSelect.options.length === 3, "received two mock characters");
    assert(byId("farm-count-save").disabled, "must choose slot");
    choose(1);
    assert(value("sunlight", "bag") === "27" && value("sunlight", "box") === "60", "inventory autofill");
    assert(value("sunlight", "target") === "120" && value("sunlight", "offered") === "7", "keep manual values");
    assert(fieldOf("sunlight", "bag").nextElementSibling.textContent === "原 4", "previous value visible");
    writeCount("sunlight", "bag", 23);
    assert(fieldOf("sunlight", "bag").nextElementSibling.textContent === "档 27", "source visible after override");
    assert(fieldOf("sunlight", "bag").closest("tr").querySelector("output").textContent === "30", "computed remaining");
    const cells = [...countForm.querySelectorAll("input[type=number],.farm-count-table th,.farm-count-table td")];
    assert(!cells.some(e => e.scrollWidth > e.clientWidth + 1), "no cropped columns");
    assert(document.querySelector(".count-scroll").scrollWidth <= document.querySelector(".count-scroll").clientWidth + 1,
           "no horizontal scroll");
    assert(countDialog.scrollWidth <= countDialog.clientWidth + 1, "dialog fits desktop");
    choose(3);
    assert(value("concord", "bag") === "" && value("concord", "box") === "", "unknown stock stays blank");
    assert(!countForm.checkValidity(), "unknown inventory needs input");
    writeCount("concord", "target", 755);
    byId("farm-achievement").click();
    assert(value("concord", "target") === "755", "uncertain reward keeps target");
    choose(1);
    assert(value("sunlight", "bag") === "23" && value("concord", "target") === "30", "per-slot drafts");
    byId("farm-achievement").click();
    assert(value("sunlight", "target") === "10" && value("tongue", "target") === "0", "missing tiers only");
    byId("farm-preset").click();
    assert(value("sunlight", "target") === "30" && value("tongue", "target") === "10", "defaults restored");
    byId("farm-count-cancel").click();
    await until(() => !countDialog.open, "discard dialog");
    assert(farmState.farmCounts[1].goal === 120 && farmState.farmCounts[1].bag === 4, "no premature write");
    assert(!characterSelect.options.length && !drafts.size, "discard sensitive preview");
    button.click();
    await until(() => countDialog.open, "reopen editor");
    byId("farm-import").click();
    await until(() => characterSelect.options.length === 3, "fresh preview");
    choose(1);
    writeCount("sunlight", "bag", 13);
    writeCount("sunlight", "target", 160);
    writeCount("sunlight", "offered", 7);
    assert(byId("farm-count-save").textContent === "确认更新", "explicit approval");
    byId("farm-count-save").click();
    await until(() => !countDialog.open, "save confirmed");
    assert(farmState.farmCounts[1].remaining === 80, "manual override committed");
    assert(!byId("log-section").hidden, "log shown after update");
    byId("unlimited-single").click();
    await until(() => farmState.unlimitedSingle, "unlimited single route");
    assert(!farmCards.get("shackle").button.disabled, "single route despite zero target");
    assert(!byId("farm-all").disabled, "other targets still available");
    const normal = farmState;
    render({...normal, deviceIssue: "键鼠监听不可用"});
    assert(byId("step").textContent.includes("键鼠监听不可用"), "show the device failure");
    for (const id of ["material-record", "material-run", "demo-start", "farm-all", "environment-open"]) {
      assert(byId(id).disabled, id + " guarded while input unavailable");
    }
    assert([...farmCards.values()].every(card => card.button.disabled), "single starts disabled");
    assert(!byId("farm-counts").disabled, "stock remains available without input");
    render({...normal, readOnly: true, idle: false, deviceIssue: "settings.json 无法读取"});
    for (const id of ["window-on-top", "auto-shutdown", "auto-shutdown-on-stall", "farm-counts"]) {
      assert(byId(id).disabled, id + " locked while storage unavailable");
    }
    render(normal);
    assert(!byId("farm-all").disabled, "controls restored on normal startup");
    await bridge.checked(tests, "");
  } catch (error) {
    await window.pywebview.api.checked(tests, error.message + " / " + byId("step").textContent);
  }
}
if (window.pywebview?.api) checkInventoryView();
else window.addEventListener("pywebviewready", checkInventoryView, {once: true});
