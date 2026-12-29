let cfg = null;
let presets = { themes: {}, hardware: {} };
let media = null;
let saving = Promise.resolve();
let revision = 0, motionVersion = 0;
const ui = id => document.getElementById(id);
function enqueue(task) {
  ++revision;
  const result = saving.then(task);
  saving = result.catch(()=>{showToast("设置未保存，请检查文件写入权限"); return null;});
  return saving;
}


function api(name, ...args) {
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[name] === "function") {
    return window.pywebview.api[name](...args);
  }
  return Promise.resolve(null);
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(showToast._tid);
  showToast._tid = setTimeout(() => t.classList.remove("show"), 2200);
}

function normalizeHex(color, fallback = "#0A59F7") {
  if (typeof color === "string" && /^#[0-9a-fA-F]{6}$/.test(color.trim())) {
    return color.trim();
  }
  return fallback;
}

// Serialize writes so fast selections cannot overwrite a newer choice.
function saveConfig(method, arg) {
  return enqueue(async () => {
    const updated = await api(method, arg);
    if (!updated) throw new Error("update");
    cfg = updated;
    return cfg;
  });

}

function patchConfig(partial) {
  return saveConfig("update_config", partial);
}

function syncMotion() {
  const pop = cfg.popup;
  const custom = pop.model_animation === "custom" && !!media;
  for (const [id,key] of [["window-motion","window_animation"],["model-motion","model_animation"]]) {
    for (const btn of document.querySelectorAll("#"+id+" button")) {
      const selected = btn.dataset.val === pop[key];
      btn.classList.toggle("active",selected);
      btn.setAttribute("aria-pressed",String(selected));
    }
  }
  for (const [id, key] of [["window-speed","window_speed"],["pop-anim-speed","animation_speed"]]) {
    const range = document.getElementById(id);
    range.value = Number(pop[key]) || 1;
    document.getElementById(id+"-val").textContent = Number(range.value).toFixed(1)+"×";
  }
  document.getElementById("window-speed").disabled = pop.window_animation === "instant";
  const fixed = pop.model_animation === "still" || (custom && !media.type?.startsWith("video/") && !/\.(mp4|webm)$/i.test(media.name || ""));
  ui("pop-duration").value = pop.duration_sec || 7;
  ui("motion-current").textContent = custom ? "本地动画" : document.querySelector("#model-motion .active")?.textContent || "";
  syncCrop(custom && document.querySelector("#tab-motion.active") ? media : null);
  const delay = document.getElementById("info-delay");
  const focus = document.getElementById("media-focus");
  delay.value = (pop.info_delay_ms ?? 1600)/1000;
  focus.value = pop.media_focus ?? 50;
  displayFraming();
  document.getElementById("media-framing").classList.toggle("hidden",!custom);
  document.getElementById("pop-anim-speed").disabled = fixed;
  document.getElementById("pop-auto-rotate").disabled = custom || fixed || pop.model_animation==="classic";
  document.getElementById("pop-auto-rotate").checked = !!pop.auto_rotate;
  document.getElementById("local-info").classList.toggle("hidden",!media);
  document.getElementById("media-name").textContent = media?.name || "";
  document.getElementById("choose-media").textContent = media ? "更换动画" : "＋ 导入动画";
  document.getElementById("use-media").disabled = custom;
  document.getElementById("use-media").textContent = custom ? "使用中" : "使用";
}

async function selectMotion(key, value) {
  const rev = ++motionVersion;
  const updated = await patchConfig({popup:{[key]:value}});
  if (rev !== motionVersion) return;
  syncMotion();
  if (updated) await api("preview_popup");
  return !!updated;
}

async function importAnimation(file) {
  if (!file) return;
  if (!/\.(gif|webp|mp4|webm)$/i.test(file.name) || !file.size || file.size>12*1024*1024) {
    return showToast("请选择 12 MB 以内的 GIF、WebP、MP4 或 WebM");
  }
  const button = document.getElementById("choose-media");
  button.disabled = true;
  button.textContent = "读取中…";
  const url = URL.createObjectURL(file);
  const video = /\.(mp4|webm)$/i.test(file.name);
  const probe = document.createElement(video?"video":"img");
  try {
    await new Promise((resolve,reject) => {
      const timer = setTimeout(reject,10000);
      probe.addEventListener(video?"loadeddata":"load",()=>{clearTimeout(timer); resolve();},{once:true});
      probe.onerror = () => {clearTimeout(timer); reject();};
      probe.muted = true;
      probe.src = url;
    });
    const base64 = await new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    const res = await enqueue(async()=>{
      const info = await api("save_animation",file.name,base64);
      if (info?.url) {
        media = info;
        cfg.popup.model_animation = "custom";
      }
      return info;
    });
    if (!res?.url) return showToast(res?.error || "动画未保存");

    await api("preview_popup");
    showToast("已使用本地动画");
  } catch {
    showToast("无法读取或播放，请更换文件或视频编码");
  } finally {
    probe.onerror = null;
    probe.removeAttribute("src");
    probe.load?.();
    URL.revokeObjectURL(url);
    button.disabled = false;
    syncMotion();
  }
}

function displayFraming() {
  const sec = Number(ui("info-delay").value);
  const duration = Number(ui("pop-duration").value);
  const effective = Math.min(sec, duration-1.2);
  ui("pop-duration-val").textContent = duration+" 秒";
  ui("intro-time").textContent = "纯动画 "+effective.toFixed(1)+" 秒";
  ui("data-time").textContent = "显示信息 "+(duration-effective).toFixed(1)+" 秒";
  ui("timing-tip").textContent = sec>effective ?
    "为留出 1.2 秒查看电量，自动弹窗会在 "+effective.toFixed(1)+" 秒时显示信息。" :
    "名称先出现，电量随后淡入。合盖或断开连接时可提前收起。";
  document.querySelector(".timing-strip").style.setProperty("--split",effective*100/duration+"%");
  for (let b of ui("delay-choices").children) b.setAttribute("aria-pressed",String(Number(b.dataset.ms)===Math.round(sec*1000)));
  const focus = Number(document.getElementById("media-focus").value);
  document.getElementById("info-delay-val").textContent = sec ? sec.toFixed(1)+" 秒" : "立即";
  ui("crop-view").style.setProperty("--focus", focus+"%");
  document.getElementById("media-focus-val").textContent = focus===50 ? "居中" : focus+"%";
}
function bindMotion() {
  const delay = document.getElementById("info-delay");
  const focus = document.getElementById("media-focus");
  delay.oninput = focus.oninput = displayFraming;
  ui("go-timing").onclick = ()=>{goToTab("motion"); delay.focus()};
  ui("center-focus").onclick = ()=>{focus.value=50;displayFraming();focus.onchange()};
  for (const b of ui("delay-choices").children) b.onclick=()=>{
    delay.value=Number(b.dataset.ms)/1000;
    displayFraming();delay.onchange();
  };
  delay.onchange = () => selectMotion("info_delay_ms",Math.round(Number(delay.value)*1000));
  focus.onchange = () => selectMotion("media_focus",Number(focus.value));
  for (const [id,key] of [["window-motion","window_animation"],["model-motion","model_animation"]]) {
    for (const btn of document.querySelectorAll("#"+id+" button")) {
      btn.onclick = () => selectMotion(key,btn.dataset.val);
    }
  }
  for (const [id,key] of [["window-speed","window_speed"],["pop-anim-speed","animation_speed"]]) {
    const range = document.getElementById(id);
    range.oninput = () => document.getElementById(id+"-val").textContent = Number(range.value).toFixed(1)+"×";
    range.onchange = () => selectMotion(key,Number(range.value));
  }
  const input = document.getElementById("file-media");
  document.getElementById("choose-media").onclick = () => input.click();
  input.onchange = () => { const file = input.files[0]; input.value = ""; importAnimation(file); };
  document.getElementById("use-media").onclick = () => selectMotion("model_animation","custom");
  document.getElementById("clear-media").onclick = async () => {
    const cleared = await enqueue(async()=>{
      if (!await api("clear_animation")) return false;
      media = null;
      if (cfg.popup.model_animation==="custom") cfg.popup.model_animation="classic";
      return true;
    });
    if (!cleared) return showToast("无法移除动画");
    syncMotion();
    showToast("已移除本机副本，原文件保留");
    api("preview_popup");
  };
}

function renderThemePresets() {
  const grid = document.getElementById("theme-presets-grid");
  grid.innerHTML = "";
  for (const [id, th] of Object.entries(presets.themes || {})) {
    const btn = document.createElement("button");
    btn.className = `preset-card ${cfg.theme_preset === id ? "active" : ""}`;
    btn.style.background = `linear-gradient(145deg, ${th.card_bg_start}, ${th.card_bg_end})`;
    btn.style.color = th.text_primary;
    btn.innerHTML = `
      <div class="preset-dots">
        <span class="preset-dot" style="background:${th.accent_color}"></span>
        <span class="preset-dot" style="background:${th.accent_secondary}"></span>
        <span class="preset-dot" style="background:${th.glow_color}"></span>
      </div>
      <div class="preset-name">${th.name}</div>
      <div class="preset-desc">${th.desc || ""}</div>
    `;
    btn.addEventListener("click", async () => {
      const updated = await saveConfig("apply_theme_preset", id);
      if (updated) {
        cfg = updated;
        syncAllControls();
        showToast(`已切换主题：${th.name}`);
      }
    });
    grid.appendChild(btn);
  }
}

const FINISH_LABELS = { glossy: "高光陶瓷", matte: "磨砂丝绒", metallic: "液态金属" };

function renderHardwarePresets() {
  const grid = document.getElementById("hw-presets-grid");
  grid.innerHTML = "";
  for (const [id, hw] of Object.entries(presets.hardware || {})) {
    const btn = document.createElement("button");
    btn.className = `hw-card ${cfg.hardware_preset === id ? "active" : ""}`;
    btn.innerHTML = `
      <span class="hw-swatch" style="background:${hw.case_color}"></span>
      <div>
        <div class="hw-name">${hw.name}</div>
        <div class="hw-finish">${FINISH_LABELS[hw.finish] || hw.finish}</div>
      </div>
    `;
    btn.addEventListener("click", async () => {
      const updated = await saveConfig("apply_hardware_preset", id);
      if (updated) {
        cfg = updated;
        syncAllControls();
        showToast(`已切换耳机配色：${hw.name}`);
      }
    });
    grid.appendChild(btn);
  }
}

function syncAllControls() {
  if (!cfg) return;
  renderThemePresets();
  renderHardwarePresets();

  const th = cfg.theme || {};
  const hw = cfg.hardware || {};
  const pop = cfg.popup || {};
  const tr = cfg.triggers || {};

  // Theme controls
  document.getElementById("th-bg-start").value = normalizeHex(th.card_bg_start, "#F9FBFF");
  document.getElementById("th-bg-end").value = normalizeHex(th.card_bg_end, "#EEF3FF");
  document.getElementById("th-accent").value = normalizeHex(th.accent_color, "#0A59F7");
  document.getElementById("th-accent2").value = normalizeHex(th.accent_secondary, "#6B8CFF");
  document.getElementById("th-text").value = normalizeHex(th.text_primary, "#141824");
  document.getElementById("th-glow").value = normalizeHex(th.glow_color, "#4E8BFF");

  const glowI = Number(th.glow_intensity ?? 0.45);
  document.getElementById("th-glow-intensity").value = glowI;
  document.getElementById("th-glow-intensity-val").textContent = `${Math.round(glowI * 100)}%`;
  document.getElementById("th-particles").checked = th.show_particles !== false;

  const bgOp = Number(th.bg_image_opacity ?? 0.28);
  document.getElementById("th-bg-opacity").value = bgOp;
  document.getElementById("th-bg-opacity-val").textContent = `${Math.round(bgOp * 100)}%`;

  // Hardware controls
  document.getElementById("hw-case-color").value = normalizeHex(hw.case_color, "#F5F7FA");
  document.getElementById("hw-bud-color").value = normalizeHex(hw.bud_color, "#FAFBFD");
  document.getElementById("hw-metal-color").value = normalizeHex(hw.accent_metal, "#D6DCE5");
  document.querySelectorAll("#hw-finish-group .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.val === (hw.finish || "glossy"));
  });

  syncMotion();
  document.querySelectorAll("#pop-pos-group .pos-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.val === (pop.position || "bottom_right"));
  });

  syncDestination();
  document.getElementById("pop-custom-name").value = pop.custom_device_name || "";
  document.getElementById("app-autostart").checked = Boolean(cfg.auto_start);

  // Trigger controls
  document.getElementById("trig-enabled").checked = tr.enabled !== false;
  document.getElementById("trig-auto-switch").checked = tr.auto_switch_devices !== false;
  document.getElementById("trig-connect").checked = tr.trigger_on_connect !== false;
  document.getElementById("trig-case-wake").checked = tr.trigger_on_case_wake !== false;
  document.getElementById("trig-ble").checked = tr.ble_enabled !== false;

  const rssi = Number(tr.ble_rssi_threshold ?? -68);
  document.getElementById("trig-rssi").value = rssi;
  document.getElementById("trig-rssi-val").textContent = `${rssi} dBm`;

  const cd = Number(tr.ble_cooldown_sec ?? 10);
  document.getElementById("trig-cooldown").value = cd;
  document.getElementById("trig-cooldown-val").textContent = `${cd} 秒`;

  // Bound BLE banner
  const boundBanner = document.getElementById("bound-banner");
  const boundSig = tr.ble_bound_signature || "";
  const boundAddr = tr.ble_bound_address || "";
  if (boundSig || boundAddr) {
    boundBanner.classList.remove("hidden");
    document.getElementById("bound-text").textContent = `已绑定耳机广播 · ${boundAddr || boundSig}`;
  } else {
    boundBanner.classList.add("hidden");
  }
}

const devicePanel = window.createDevicePanel({
  read: async () => ({snapshot:await api("get_snapshot"),alias:cfg?.popup.custom_device_name}),
  writeMode: mode => api("set_anc_mode", mode),
  manage: () => goToTab("triggers")
});

function syncDestination() {
  const action = cfg.popup.click_action === "bluetooth" ? "bluetooth" : "device";
  for (const key of ["device","bluetooth"]) {
    const btn = document.getElementById("action-"+key);
    btn.classList.toggle("active",key===action);
    btn.setAttribute("aria-pressed",String(key===action));
  }
}

let statusVersion = 0;
async function refreshLiveStatus(snapshot) {
  const version = ++statusVersion;
  const snap = snapshot || await api("get_snapshot");
  if (!snap || version !== statusVersion) return;
  devicePanel.render(snap, cfg?.popup.custom_device_name || "");
  const pill = document.getElementById("live-rpc-pill");
  if (snap.spp_connected) {
    pill.className = "live-pill ok";
    pill.textContent = `已直连 · ${snap.device_name || "FreeBuds"}`;
  } else if (snap.battery_source === "xiaomi_ble") {
    pill.className = "live-pill ok";
    pill.textContent = `小米 BLE · ${snap.device_name || "Xiaomi Buds"}`;
  } else if (snap.os_connected && snap.battery_source === "windows_hfp") {
    pill.className = "live-pill ok";
    pill.textContent = `通用电量 · ${snap.device_name || "蓝牙耳机"}`;
  } else if (snap.os_connected) {
    pill.className = "live-pill ok";
    pill.textContent = `${snap.device_name || "耳机"} 同步中…`;
  } else {
    pill.className = "live-pill";
    pill.textContent = "等待耳机连接";
  }
}

async function refreshPairedDevices() {
  const list = document.getElementById("paired-list");
  if (!list) return;
  const devices = await api("list_paired_devices");
  if (!Array.isArray(devices) || devices.length === 0) {
    list.innerHTML = `<div class="empty-ble">未找到已配对蓝牙设备，请先在 Windows 蓝牙中配对耳机</div>`;
    return;
  }
  const activeMac = (cfg?.device?.address || "").toUpperCase();
  list.innerHTML = "";
  for (const d of devices) {
    const isSelected = activeMac && String(d.address || "").toUpperCase() === activeMac;
    const row = document.createElement("div");
    row.className = "ble-item";
    let brandTag = `<span class="ble-tag steady">其他蓝牙</span>`;
    if (d.is_huawei) brandTag = `<span class="ble-tag">华为/荣耀</span>`;
    else if (d.is_xiaomi) brandTag = `<span class="ble-tag">小米/Redmi</span>`;
    else if (d.is_audio) brandTag = `<span class="ble-tag">蓝牙音频</span>`;
    const connTag = d.connected ? `<span class="ble-tag">已连接</span>` : "";
    row.innerHTML = `
      <div class="ble-info">
        <div class="ble-title">
          <span class="ble-name"></span>
          ${brandTag}
          ${connTag}
        </div>
        <div class="ble-sub"></div>
      </div>
      <button class="secondary-btn" ${isSelected ? "disabled" : ""}>${isSelected ? "当前设备" : "选择"}</button>
    `;
    row.querySelector(".ble-sub").textContent = "MAC "+(d.address || "—");
    row.querySelector(".ble-name").textContent = d.name;
    row.querySelector("button").addEventListener("click", async () => {
      const updated = await enqueue(()=>api("select_device", d.name, d.address));
      if (updated) {
        cfg = updated;
        showToast(`已切换监听耳机：${d.name}`);
        refreshPairedDevices();
        refreshLiveStatus();
      }
    });
    list.appendChild(row);
  }
}

async function refreshBleRadar() {
  const res = await api("get_ble_radar");
  const list = document.getElementById("ble-list");
  if (!res) return;
  if (!res.ble_available) {
    list.textContent = "蓝牙监听不可用 · " + (res.ble_error || "请检查蓝牙开关");
    return;
  }
  const devices = res.devices || [];
  if (devices.length === 0) {
    list.innerHTML = `<div class="empty-ble">暂未捕获到华为/小米 BLE 信号 —— 请把耳机靠近电脑并打开充电盒盖</div>`;
    return;
  }
  list.innerHTML = "";
  for (const d of devices) {
    const row = document.createElement("div");
    row.className = "ble-item";
    const brandBadge = d.brand === "xiaomi" ? `<span class="ble-tag">小米 BLE</span>` : `<span class="ble-tag">华为 BLE</span>`;
    const steadyBadge = d.is_steady
      ? `<span class="ble-tag steady">持续广播(可能为手机/平板)</span>`
      : `<span class="ble-tag">新出现信号</span>`;
    const batPart = d.battery_summary ? ` · 电量 ${d.battery_summary}` : "";
    row.innerHTML = `
      <div class="ble-info">
        <div class="ble-title">
          <span class="ble-name"></span>
          ${brandBadge}
          ${steadyBadge}
          <span class="rssi" style="margin-left:auto;color:#0A59F7"></span>
        </div>
        <div class="ble-sub"></div>
      </div>
      <button class="secondary-btn">绑定</button>
    `;
    row.querySelector(".rssi").textContent = d.rssi+" dBm";
    const line = row.querySelector(".ble-sub");
    line.title=line.textContent = `${d.company_id} · MAC ${d.address} · 特征 ${d.signature || "-"}${batPart} · ${d.age_sec}s 前`;
    row.querySelector(".ble-name").textContent = d.name;
    row.querySelector("button").addEventListener("click", async () => {
      if (!await patchConfig({
        triggers: {
          ble_bound_signature: d.signature,
          ble_bound_address: d.address,
          ble_only_when_bound: true,
        },
      })) return;
      syncAllControls();
      showToast("已绑定为你的耳机开盖信号！");
    });
    list.appendChild(row);
  }
}

function goToTab(tab) {
  for (const b of document.querySelectorAll(".nav-item")) {
    b.classList.toggle("active", b.dataset.tab === tab);
    if (b.dataset.tab === tab) b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  for (const panel of document.querySelectorAll(".tab-panel")) {
    panel.classList.toggle("active",panel.id==="tab-"+tab);
  }
  document.querySelector(".content").scrollTop = 0;
  if (tab==="motion" && cfg) syncMotion();
  else syncCrop(null);
  if (tab==="triggers" && cfg) {
    refreshPairedDevices();
    refreshBleRadar();
  } else if (tab==="device" && cfg) {
    refreshLiveStatus();
  }
}
// Crop preview renders only while editing a local animation. Capture a single
// decoded frame so a second video decoder never runs alongside the popup.
let cropKey, cropRequest;
async function syncCrop(source) {
  const key = source?.url || null, host = ui("crop-view");
  if (key === cropKey) return;
  cropRequest?.abort();
  cropKey=key;
  host.replaceChildren();
  if (!key) return;
  const request = cropRequest = new AbortController(), signal = request.signal;
  let el, objectURL;
  const timeout = setTimeout(()=>request.abort(),6500);
  try {
    const response = await fetch(key,{headers:{"X-FreeBuds":"1"}, signal});
    if (!response.ok) throw new Error("读取失败");
    const blob = await response.blob();
    if (signal.aborted) return;
    objectURL=URL.createObjectURL(blob);
    const video = (source.type || blob.type).startsWith("video/");
    el=document.createElement(video?"video":"img");
    el.muted=true;
    await new Promise((resolve,reject)=>{
      signal.addEventListener("abort",reject,{once:true});
      el.onerror=reject;
      el.addEventListener(video?"loadeddata":"load",resolve,{once:true});
      el.src=objectURL;
    });
    if (signal.aborted) return;
    const w=el.videoWidth||el.naturalWidth, h=el.videoHeight||el.naturalHeight;
    const scale=Math.min(1,1024/Math.max(w,h)), frame=document.createElement("canvas");
    frame.width=Math.max(1,Math.round(w*scale));frame.height=Math.max(1,Math.round(h*scale));
    frame.getContext("2d").drawImage(el,0,0,frame.width,frame.height);
    host.replaceChildren(frame);
    ui("crop-note").textContent=w+" × "+h+"　·　"+(w/h>368/334?"左右":"上下")+"移动取景，50% 为居中。";
    ui("center-focus").disabled=false;
  } catch {
    if (request===cropRequest) {
      cropKey=null;
      host.textContent="暂无缩略图";
      ui("crop-note").textContent="可直接预览弹窗查看取景。";
    }
  } finally {
    clearTimeout(timeout);
    if (el) { el.onerror=null;el.removeAttribute("src");el.load?.() }
    if (objectURL) URL.revokeObjectURL(objectURL);
  }
}

// Coalesce fast input; commit the last sample before previewing or changing tabs.
const pendingPatches = new Map();
function schedulePatch(id, patch, after) {
  clearTimeout(pendingPatches.get(id)?.timer);
  const commit = ()=>{
    const task=pendingPatches.get(id);
    if (!task) return;
    pendingPatches.delete(id);
    clearTimeout(task.timer);
    patchConfig(patch).then(ok=>{if(ok && after) after()});
  };
  pendingPatches.set(id,{commit,timer:setTimeout(commit,135)});
}
function flushPatches(){for (const p of pendingPatches.values()) p.commit()}
document.addEventListener("change",e=>pendingPatches.get(e.target.id)?.commit(),true);
document.addEventListener("pointerdown",e=>{if(e.target.closest("button"))flushPatches()},true);
window.addEventListener("blur",flushPatches);

function bindEvents() {
  for (const btn of document.querySelectorAll(".nav-item")) {
    btn.addEventListener("click", () => goToTab(btn.dataset.tab));
  }
  document.getElementById("go-device").onclick = () => goToTab("device");
  document.getElementById("btn-system-bluetooth").onclick = async () => {
    if (!await api("open_bluetooth_settings")) showToast("无法打开系统蓝牙设置");
  };
  for (const key of ["device","bluetooth"]) {
    document.getElementById("action-"+key).onclick = async () => {
      if (await patchConfig({popup:{click_action:key}})) {
        syncDestination();
        showToast(key==="device" ? "单击将打开耳机详情" : "单击将打开 Windows 蓝牙设置");
      }
    };
  }

  document.getElementById("btn-preview-now").addEventListener("click", async () => {
    flushPatches();
    await saving;
    api("preview_popup");
  });

  // Theme colors
  const bindColor = (id, key) => {
    document.getElementById(id).addEventListener("input", (e) => {
      schedulePatch(id,{theme_preset:"custom",theme:{[key]:e.target.value}},renderThemePresets);
    });
  };
  bindColor("th-bg-start", "card_bg_start");
  bindColor("th-bg-end", "card_bg_end");
  bindColor("th-accent", "accent_color");
  bindColor("th-accent2", "accent_secondary");
  bindColor("th-text", "text_primary");
  bindColor("th-glow", "glow_color");

  document.getElementById("th-glow-intensity").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    document.getElementById("th-glow-intensity-val").textContent = `${Math.round(v * 100)}%`;
    schedulePatch("th-glow-intensity",{ theme: { glow_intensity: v } });
  });

  document.getElementById("th-particles").addEventListener("change", (e) => {
    patchConfig({ theme: { show_particles: e.target.checked } });
  });

  document.getElementById("th-bg-opacity").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    document.getElementById("th-bg-opacity-val").textContent = `${Math.round(v * 100)}%`;
    schedulePatch("th-bg-opacity",{ theme: { bg_image_opacity: v } });
  });

  // Custom background image
  document.getElementById("btn-pick-bg").addEventListener("click", () => {
    document.getElementById("file-bg-image").click();
  });
  document.getElementById("file-bg-image").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 4 * 1024 * 1024) {
      showToast("图片请小于 4MB");
      return;
    }
    const reader = new FileReader();
    reader.onload = async () => {
      if (!await patchConfig({ theme: { bg_image: String(reader.result || "") } })) return;
      showToast("已应用自定义背景图！");
      api("preview_popup");
    };
    reader.readAsDataURL(file);
  });
  document.getElementById("btn-clear-bg").addEventListener("click", async () => {
    if (!await patchConfig({ theme: { bg_image: "" } })) return;
    showToast("已清除背景图");
  });

  // Theme Export / Import
  document.getElementById("btn-export-theme").addEventListener("click", async () => {
    flushPatches();
    await saving;
    const payload = {
      theme: cfg.theme,
      hardware: cfg.hardware,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "freebuds3d-theme.json";
    a.click();
    URL.revokeObjectURL(url);
    showToast("已导出主题文件");
  });
  document.getElementById("btn-import-theme").addEventListener("click", () => {
    document.getElementById("file-import-theme").click();
  });
  document.getElementById("file-import-theme").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size>7*1024*1024) return showToast("主题文件过大");
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const parsed = JSON.parse(String(reader.result || "{}"));
        const patch = { theme_preset: "custom" };
        if (parsed.theme) patch.theme = parsed.theme;
        if (parsed.hardware) {
          patch.hardware_preset = "custom";
          patch.hardware = parsed.hardware;
        }
        if (!parsed.theme && !parsed.hardware) throw new Error("theme");
        if (!await patchConfig(patch)) return;
        syncAllControls();
        showToast("已导入自定义主题！");
        api("preview_popup");
      } catch {
        showToast("主题 JSON 格式无效");
      }
    };
    reader.readAsText(file);
  });

  // Hardware controls
  const bindHwColor = (id, key) => {
    document.getElementById(id).addEventListener("input", (e) => {
      schedulePatch(id,{hardware_preset:"custom",hardware:{[key]:e.target.value}},renderHardwarePresets);
    });
  };
  bindHwColor("hw-case-color", "case_color");
  bindHwColor("hw-bud-color", "bud_color");
  bindHwColor("hw-metal-color", "accent_metal");

  document.querySelectorAll("#hw-finish-group .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      patchConfig({ hardware_preset: "custom", hardware: { finish: btn.dataset.val } });
      document.querySelectorAll("#hw-finish-group .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  document.getElementById("pop-auto-rotate").addEventListener("change", (e) => {
    patchConfig({ popup: { auto_rotate: e.target.checked } });
  });
  // Popup settings
  document.querySelectorAll("#pop-pos-group .pos-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!await selectMotion("position", btn.dataset.val)) return;
      document.querySelectorAll("#pop-pos-group .pos-btn").forEach((b) => b.classList.toggle("active", b === btn));
      showToast("已更新弹出位置");
    });
  });
  ui("pop-duration").oninput = displayFraming;
  ui("pop-duration").onchange = () => selectMotion("duration_sec",Number(ui("pop-duration").value));
  document.getElementById("pop-custom-name").addEventListener("input", (e) => {
    if (!e.isComposing) schedulePatch("pop-custom-name",{popup:{custom_device_name:e.target.value}});
  });
  document.getElementById("app-autostart").addEventListener("change", async (e) => {
    if (!await patchConfig({ auto_start: e.target.checked })) {e.target.checked=!!cfg.auto_start;return}
    showToast(e.target.checked ? "已开启开机自启" : "已关闭开机自启");
  });

  // Trigger settings
  document.getElementById("trig-enabled").addEventListener("change", (e) => {
    patchConfig({ triggers: { enabled: e.target.checked } });
  });
  document.getElementById("trig-auto-switch").addEventListener("change", (e) => {
    patchConfig({ triggers: { auto_switch_devices: e.target.checked } });
    showToast(e.target.checked ? "已开启多耳机自动共存" : "已切换为仅监听当前选定耳机");
  });
  document.getElementById("trig-connect").addEventListener("change", (e) => {
    patchConfig({ triggers: { trigger_on_connect: e.target.checked } });
  });
  document.getElementById("trig-case-wake").addEventListener("change", (e) => {
    patchConfig({ triggers: { trigger_on_case_wake: e.target.checked } });
  });
  document.getElementById("trig-ble").addEventListener("change", (e) => {
    patchConfig({ triggers: { ble_enabled: e.target.checked } });
  });
  document.getElementById("trig-rssi").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    document.getElementById("trig-rssi-val").textContent = `${v} dBm`;
    schedulePatch("trig-rssi",{ triggers: { ble_rssi_threshold: v } });
  });
  document.getElementById("trig-cooldown").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    document.getElementById("trig-cooldown-val").textContent = `${v} 秒`;
    schedulePatch("trig-cooldown",{ triggers: { ble_cooldown_sec: v } });
  });

  document.getElementById("btn-refresh-paired")?.addEventListener("click", refreshPairedDevices);
  document.getElementById("btn-refresh-ble").addEventListener("click", refreshBleRadar);
  document.getElementById("btn-unbind-ble").addEventListener("click", async () => {
    if (!await patchConfig({
      triggers: {
        ble_bound_signature: "",
        ble_bound_address: "",
        ble_only_when_bound: false,
      },
    })) return;
    syncAllControls();
    showToast("已解除耳机 BLE 绑定");
  });
}

let initEpoch=0;
async function refreshSettings() {
  const token=++initEpoch;
  flushPatches();
  await saving;
  const start=revision;
  const data = await api("get_initial_data");
  if (!data || token!==initEpoch || start!==revision) return;
  cfg = data.config;
  presets = data.presets;
  media = data.media;
  syncAllControls();
  refreshLiveStatus(data.snapshot);
  if (document.getElementById("tab-triggers").classList.contains("active")) {
    refreshPairedDevices();
    refreshBleRadar();
  }
}

bindEvents();
bindMotion();
window.refreshSettings = refreshSettings;
window.openSettingsPage = page => {
  goToTab(page==="device" ? "device" : "motion");
  return refreshSettings();
};
goToTab(window.location.hash==="#device" ? "device" : "motion");
if (window.pywebview?.api) refreshSettings();
else window.addEventListener("pywebviewready", refreshSettings, {once:true});
setInterval(() => {
  if (document.hidden || !cfg) return;
  refreshLiveStatus();
  if (document.getElementById("tab-triggers").classList.contains("active")) refreshBleRadar();
}, 2500);
