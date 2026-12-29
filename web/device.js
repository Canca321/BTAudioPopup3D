// Shared by the native settings window and the self-contained offline example.
window.createDevicePanel = function ({read, writeMode, manage, demo = false}) {
  const byId = id => document.getElementById(id);
  const modes = ["cancellation","normal","awareness"];
  let last = {}, busy = false, version = 0, feedback = "";
  const valid = n => Number.isInteger(n) && n>=0 && n<=100;
  const manageButton = byId("detail-manage");
  if (manage) manageButton.onclick = manage;
  else manageButton.style.display = "none";

  function render(snap, alias = "") {
    if (!snap) return;
    ++version;
    if (last.device_name !== snap.device_name || !snap.spp_connected || last.anc?.mode !== snap.anc?.mode) feedback = "";
    last = snap;
    const live = Boolean(snap.spp_connected);
    const hasBat = Boolean(live || snap.battery_available);
    const bat = hasBat ? snap.battery || {} : {};
    const source = snap.battery_source || "";
    const name = (alias || "").trim() || (snap.device_name || "FreeBuds").replace(/^HUAWEI\s+/i,"");
    byId("detail-name").textContent = byId("detail-name").title = name;
    const status = byId("detail-status");
    const online = live || Boolean(snap.os_connected) || source === "xiaomi_ble";
    status.classList.toggle("live", online);
    const wearing = snap.in_ear == null ? "" : snap.in_ear ? " · 佩戴中" : " · 未佩戴";
    if (live) {
      status.textContent = (demo ? "模拟连接" : "已连接") + wearing;
    } else if (source === "xiaomi_ble") {
      status.textContent = snap.os_connected ? "已连接 · 小米 BLE" : "开盖广播 · 小米 BLE";
    } else if (snap.os_connected && source === "windows_hfp") {
      status.textContent = "已连接 · 系统通用电量";
    } else if (snap.os_connected) {
      status.textContent = snap.brand === "huawei" ? "蓝牙已连接 · 正在同步" : "蓝牙已连接";
    } else {
      status.textContent = "未连接";
    }

    const globalOnly = hasBat && !valid(bat.left) && !valid(bat.right) && valid(bat.global);
    const split = valid(bat.left) || valid(bat.right);
    const powerRow = byId("power-left").parentElement.parentElement;
    const summary = byId("battery-status");
    const have = split || globalOnly || valid(bat.case);
    powerRow.hidden = !have;
    summary.hidden = have;
    if (!have) summary.textContent = online ? "设备暂未上报电量" : "连接耳机后可查看电量";
    byId("detail-pic").hidden = !!(snap.brand && snap.brand !== "huawei" && snap.brand !== "honor");
    byId("detail-firmware").parentElement.hidden = !live || !snap.software_ver;
    const leftLabel = byId("label-left");
    if (leftLabel) leftLabel.textContent = globalOnly ? "总电量" : "左耳";

    const values = {
      left: globalOnly ? bat.global : bat.left,
      right: bat.right,
      case: bat.case
    };
    const charges = {
      left: globalOnly ? Boolean(bat.buds_charging || bat.is_charging) : Boolean(bat.left_charging),
      right: Boolean(bat.right_charging),
      case: Boolean(bat.case_charging)
    };
    for (const k of ["left","right","case"]) {
      const el = byId("power-"+k), bar = byId("level-"+k);
      const charge = values[k], known = valid(charge);
      el.parentElement.hidden = !known;
      el.textContent = known ? charge+"%" : "—";
      el.classList.toggle("charging",known && charges[k]);
      bar.style.width = (known ? charge : 0)+"%";
      bar.style.backgroundColor = charge <= 10 ? "#f3544d" : charge <= 20 ? "#f2ac1c" : "#55c640";
    }
    powerRow.style.setProperty("--parts",String(Math.max(1,Object.values(values).filter(valid).length)));
    byId("detail-firmware").textContent = live && snap.software_ver ? snap.software_ver : "—";
    const links = live ? snap.dual_connect || [] : [];
    byId("live-devices").textContent = links.length ?
      links.map(d => (d.name || "蓝牙设备") + (d.playing ? "  ·  正在播放" : "  ·  已连接")).join("\n") :
      live ? "耳机暂未上报设备列表" :
      (online && snap.brand && snap.brand !== "huawei") ? "当前连接方式不提供设备列表" :
      "等待耳机直连";
    updateControls();
  }
  function updateControls() {
    const live = Boolean(last.spp_connected);
    for (const key of modes) {
      const b = byId("mode-"+key);
      b.disabled = busy || !live;
      const selected = live && last.anc?.mode === key;
      b.classList.toggle("active",selected);
      b.setAttribute("aria-pressed",String(selected));
    }
    const nonHuawei = Boolean((last.os_connected || last.battery_source === "xiaomi_ble") && last.brand && last.brand !== "huawei");
    byId("noise-note").textContent = !live ? (nonHuawei ? "仅华为直连耳机支持降噪控制" : "直连后可用") : busy ? "正在切换…" :
      feedback || (demo ? "仅模拟切换" : !last.anc?.mode ? "等待耳机回报" : "");
  }
  async function refresh() {
    const request = ++version;
    const data = await read();
    if (request === version && data?.snapshot) render(data.snapshot,data.alias || "");
  }
  for (const mode of modes) byId("mode-"+mode).onclick = async () => {
    if (!last.spp_connected || busy || mode === last.anc?.mode) return;
    const device=last.device_name;
    busy = true;
    feedback = "";
    updateControls();
    try {
      const ok = await writeMode(mode);
      await refresh();
      if (device===last.device_name && last.spp_connected && (!ok || last.anc?.mode !== mode)) feedback = "耳机未确认，请重试";
    } catch {
      if (device===last.device_name && last.spp_connected) feedback = "切换失败，请检查连接";
    } finally {
      busy = false;
      updateControls();
    }
  };
  return {refresh, render};
};
