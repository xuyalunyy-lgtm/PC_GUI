const test = require("node:test");
const assert = require("node:assert/strict");
const { bytes, opKey, savings, sourceList, paintFrame } = require("../../canvas_web/resource_workbench.js");
const { createCommandDispatch } = require("../../canvas_web/command_dispatch.js");

test("resource estimates preserve unknown values and signed byte deltas", () => {
  assert.equal(bytes(null), "—");
  assert.equal(bytes(0), "0 B");
  assert.equal(bytes(1024, true), "+1.00 KiB");
  assert.equal(bytes(-1, true), "-1 B");
  assert.equal(opKey({kind:"font",font_id:"body",bpp:2}), opKey({kind:"font",font_id:"body",bpp:4}));
  assert.notEqual(opKey({kind:"remove",component:"nav",widget:"a"}), opKey({kind:"remove",component:"nav",widget:"b"}));
});

test("combined recalculation follows replaced asset names, ignores removed baseline and partial estimates", () => {
  const rows = [{key:"image:a.gif", asset:"a.gif", bytes:4000}, {key:"image:b.png", bytes:100},
    {key:"font:default/18", bytes:1250}, {key:"image:old.png", removed:true, bytes:0}];
  const trial = {impacts:[{kind:"image",asset:"a.gif",result_asset:"x.png"}],
    report:{rankings:{flash:[{key:"image:x.png",bytes:800},{key:"image:b.png",bytes:110}]}}};
  assert.deepEqual(savings(rows, {}, trial, "flash").map(r=>r.saved), [3200,-10,1250,undefined]);
  assert.equal(savings(rows, {estimates_partial:true}, trial, "flash")[0].saved, undefined);
  assert.equal(rows[0].saved, undefined);
});

test("firmware lists remain relative and both native pickers wait for the owner window", async () => {
  const list = sourceList({add_sources:["a.c"],remove_sources:["pages/b.c"],sources:["a.c"]});
  assert.match(list, /新增编译\na.c\n\n移出编译\npages\/b.c/);
  const received = [];
  const dispatch = createCommandDispatch({getDesktopFileIo:()=>true, commandClient:{
    commandAsync:async (name, payload, opts)=>received.push([name,opts.timeoutMs])}});
  for (const name of ["pick_firmware_target","pick_firmware_receipt"]) await dispatch.commandAsync(name, {});
  assert.deepEqual(received, [["pick_firmware_target",0],["pick_firmware_receipt",0]]);
});

test("comparison requires actual WASM pixels", async () => {
  const frame = {program:{lvgl_release:"8.4.0"}};
  await assert.rejects(paintFrame({load:async()=>false}, frame), /8.4.0/);
  await assert.rejects(paintFrame({load:async()=>true,applyProgram:async()=>({mode:"dom",painted:true})},frame), /WASM/);
  assert.deepEqual(await paintFrame({load:async()=>true,applyProgram:async()=>({mode:"wasm",painted:true})},frame), []);
});
