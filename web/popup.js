const $ = id => document.getElementById(id);
const card = $("card"), host = $("canvas-host"), poster = $("poster"), mediaHost = $("media-host");
const classic = $("classic"), clip = $("classic-clip");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
let cfg = {}, snapshot = {}, scene = null, visible = false, sequence = 0;
let countdown, noticeTimer, mediaNode, mediaURL, mediaKey, mediaLoad;
let startedScene = false, playStart = 0, timed = true;
const speed = () => Math.max(.5, Math.min(2, Number(cfg.popup?.animation_speed) || 1));
const style = () => cfg.popup?.model_animation || "classic";
const still = () => style() === "still" || reduced.matches;

function api(name, ...args) {
  return window.pywebview?.api?.[name]?.(...args) ?? Promise.resolve(false);
}

function notice(text) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  noticeTimer = setTimeout(() => $("notice").textContent = "", 2100);
}

function setParticles(enabled) {
  const layer = $("particles-layer");
  if (!!layer.childElementCount === enabled) return;
  layer.replaceChildren();
  if (!enabled) return;
  for (let i=0; i<12; i++) {
    const dot = document.createElement("i");
    dot.className = "spark";
    dot.style.cssText = `left:${8+Math.random()*84}%;top:${22+Math.random()*36}%;--dur:${1.4+Math.random()*2}s;--delay:-${Math.random()*4}s`;
    layer.append(dot);
  }
}

function applyConfig(delta = {}, showing = false) {
  const prevDelay = cfg.popup?.info_delay_ms, prevDuration = cfg.popup?.duration_sec;
  const oldStyle = style();
  const old = cfg;
  cfg = {...cfg, ...delta};
  for (const key of ["popup","theme","hardware"]) {
    if (delta[key]) cfg[key] = {...old[key], ...delta[key]};
  }
  const pop = cfg.popup || {}, th = cfg.theme || {};
  const destination = pop.click_action === "bluetooth" ? "打开 Windows 蓝牙设置" : "查看耳机详情";
  $("open-device").setAttribute("aria-label",destination);
  const focus = Number(pop.media_focus ?? 50);
  card.style.setProperty("--focus", (Number.isFinite(focus) ? Math.min(100,Math.max(0,focus)) : 50)+"%");
  if (delta.theme) {
    for (const [key, prop] of Object.entries({
      card_bg_start:"bg-start",card_bg_end:"bg-end",text_primary:"text-primary",text_secondary:"text-secondary",
      accent_color:"accent",accent_secondary:"accent-2",surface_color:"surface",border_color:"border-color",
      glow_color:"glow-color",glow_intensity:"glow-intensity",bg_image_opacity:"bg-image-opacity"
    })) {
      if (th[key] != null) card.style.setProperty("--"+prop, String(th[key]));
    }
    card.classList.toggle("dark", !!th.is_dark);
    $("bg-image-layer").style.backgroundImage = /^data:image\//i.test(th.bg_image || "") ? `url("${th.bg_image}")` : "";
    setParticles(!!th.show_particles);
    scene?.applyThemeAccent(th.glow_color || th.accent_color);
  }
  if (delta.hardware) {
    card.style.setProperty("--case", cfg.hardware.case_color);
    card.style.setProperty("--bud", cfg.hardware.bud_color);
    scene?.applyHardware(cfg.hardware);
  }
  if (Number.isFinite(clip.duration)) clip.playbackRate = speed();
  scene?.setAnimationOptions({ autoRotate:pop.auto_rotate !== false, animSpeed:speed(), motion:still()?"still":style() });
  if (delta.popup) applySnapshot(snapshot);
  const nextKey = style() === "custom" ? cfg.media?.url : null;
  const sourceChanged = mediaKey !== nextKey;
  if (sourceChanged || (nextKey && mediaLoad?.failed && showing)) prepareMedia(nextKey);
  if (mediaNode?.tagName === "VIDEO") mediaNode.playbackRate = speed();
  if (visible && !showing) {
    if (prevDuration !== pop.duration_sec && timed) startCountdown(true,shownAt);
    if (oldStyle !== style() || sourceChanged) playStage();
    else if (card.classList.contains("loading")) limitDecodeWait();
    else if (!readout.classList.contains("revealed") && !card.classList.contains("loading")
             && (prevDelay !== pop.info_delay_ms || prevDuration !== pop.duration_sec)) queueReadout();
  }
  if (!visible && delta.popup && !["classic","custom"].includes(style())) scheduleScene();
}

const valid = value => Number.isInteger(value) && value >= 0 && value <= 100;
function meter(id, value, charging, description) {
  const group = $("battery-"+id);
  group.hidden = !valid(value);
  if (group.hidden) return 0;
  const label = value+"%";
  if ($("val-"+id).textContent !== label) {
    $("fill-"+id).style.width = label;
    $("val-"+id).textContent = label;
    group.style.setProperty("--charge", value <= 10 ? "#f35855" : value <= 20 ? "#f1a12b" : "var(--power)");
  }
  group.classList.toggle("charging", !!charging);
  group.setAttribute("aria-label", description+" "+label+(charging?"，充电中":""));
  return 1;
}
function applySnapshot(snap = {}) {
  snapshot = snap || {};
  const name = cfg.popup?.custom_device_name?.trim() ||
    (snapshot.device_name || (snapshot.brand && snapshot.brand!=="huawei" ? "蓝牙耳机" : "FreeBuds 7i")).replace(/^HUAWEI\s+/i,"");
  if ($("device-name").textContent !== name) {
    $("device-name").textContent = name;
  }
  if ($("open-device").title !== name) $("open-device").title = name;
  const hasBat = !!(snapshot.spp_connected || snapshot.battery_available);
  const bat = hasBat ? (snapshot.battery || {}) : {};
  const split = valid(bat.left) || valid(bat.right);
  const count =
    meter("left", bat.left, bat.left_charging, "左耳") +
    meter("right", bat.right, bat.right_charging, "右耳") +
    meter("buds", split ? null : bat.global, bat.buds_charging || bat.is_charging, "耳机") +
    meter("case", bat.case, bat.case_charging, "充电盒");
  const status = $("sync-status");
  status.parentElement.dataset.count = String(count);
  status.parentElement.hidden = count === 0;
  status.hidden = true;
  if (status.textContent) status.textContent = "";
  const connecting = snapshot.trigger_reason === "ble_lid_open" && !snapshot.connected && !hasBat;
  const levels = [bat.left,bat.right,bat.global].filter(valid);
  const level = valid(bat.case) ? bat.case : levels.length ? Math.min(...levels) : null;
  card.style.setProperty("--led", connecting ? "#42afff" : valid(level) && level<=15 ? "#ef4444" : "#18cb7c");
  scene?.setLedState(level, connecting);
}

let sceneTimer;
function scheduleScene() {
  if (startedScene || sceneTimer || style()==="classic") return;
  sceneTimer = setTimeout(()=>{sceneTimer=null; loadScene();}, 40);
}

// The native window can open immediately. Three.js loads off the critical path.
async function loadScene() {
  if (style()==="classic" || startedScene || mediaNode || (style()==="custom" && mediaKey && !mediaLoad?.failed)) return;
  startedScene = true;
  try {
    const {FreeBuds3DScene} = await import("./scene3d.js");
    if (style()==="classic" || mediaNode || (style()==="custom" && mediaKey && !mediaLoad?.failed)) {
      startedScene=false; return;
    }
    scene = new FreeBuds3DScene(host);
    scene.applyHardware(cfg.hardware);
    scene.applyThemeAccent(cfg.theme?.glow_color);
    scene.setAnimationOptions({autoRotate:cfg.popup?.auto_rotate!==false, animSpeed:speed(), motion:still()?"still":style()});
    applySnapshot(snapshot);
    scene.prime();
    const current = scene;
    host.querySelector("canvas").addEventListener("webglcontextlost", () => {
      if (scene !== current) return;
      current.setPaused(true);
      host.classList.remove("ready");
      scene = null;
      if (visible && style()!=="classic" && !mediaNode && !card.classList.contains("loading")) {
        poster.classList.remove("hidden");
        playPoster();
      }
    });
    host.querySelector("canvas").addEventListener("webglcontextrestored", () => {
      scene = current;
      applyConfig({hardware:cfg.hardware,theme:cfg.theme});
      applySnapshot(snapshot);
      if (visible && !mediaNode && style()!=="classic" && !card.classList.contains("loading")) playStage(true);
    });
    if (visible && !mediaNode && style()!=="classic" && !card.classList.contains("loading")) playStage(true);
  } catch (error) {
    scene = null;
    host.replaceChildren();
    console.warn("已使用轻量耳机动效",error);
  }
}

function playPoster() {
  for (const anim of poster.getAnimations({subtree:true})) anim.cancel();
  if (still() || !visible) return;
  const motion = style(), scale = 1/speed();
  const ease = "cubic-bezier(.18,.78,.24,1.08)";
  $("poster-lid").style.transformOrigin = "165px 125px";
  $("poster-lid").animate([{transform:"scaleY(-.64)"},{transform:"none"}],{duration:260*scale,easing:ease});
  for (const [i,id] of ["poster-left","poster-right"].entries()) {
    const dx = (i ? -1 : 1)*(motion==="spread" ? 54 : 20);
    $(id).animate([{transform:`translate(${dx}px,69px)`,opacity:0},{opacity:1,offset:.28},{transform:"none",opacity:1}],
      {duration:365*scale, delay:(95+(motion==="wave"?i*145:i*22))*scale, fill:"backwards",easing:ease});
  }
  if (motion==="spin") poster.animate([{transform:"perspective(520px) rotateY(-76deg)"},{transform:"none"}],{duration:560*scale,easing:ease});
}

// Only fetch media on selection/change. A blob URL allows replay without another disk or bridge read.
function releaseMedia() {
  mediaNode?.pause?.();
  mediaHost.replaceChildren();
  if (mediaNode) {
    mediaNode.onerror = null;
    mediaNode.removeAttribute("src");
    mediaNode.load?.();
  }
  mediaNode = null;
  if (mediaURL) URL.revokeObjectURL(mediaURL);
  mediaURL = null;
}
function mediaFailed(request) {
  if (request !== mediaLoad || request.failed) return;
  request.failed = true;
  clearTimeout(request.deadline);
  request.abort();
  releaseMedia();
  if (visible) playStage();
  else scheduleScene();
}
function prepareMedia(key) {
  if (mediaLoad) {
    clearTimeout(mediaLoad.deadline);
    mediaLoad.abort();
  }
  mediaLoad=null;
  clearTimeout(noticeTimer);
  $("notice").textContent="";
  mediaKey=key;
  releaseMedia();
  if (!key) return;
  const request = mediaLoad = new AbortController();
  const type = cfg.media?.type || "";
  request.expiresAt = performance.now()+2400;
  request.deadline = setTimeout(()=>mediaFailed(request), 2400);
  (async()=>{
    const response = await fetch(key, {headers:{"X-FreeBuds":"1"},signal:request.signal});
    if (!response.ok) throw new Error("media");
    const blob = await response.blob();
    if (request.signal.aborted || request !== mediaLoad) return;
    const video = (type || blob.type || "").startsWith("video/");
    const node = document.createElement(video ? "video" : "img");
    if (video) {
      node.loop = node.muted = node.playsInline = true;
      node.preload="auto";
    }
    mediaURL = URL.createObjectURL(blob);
    await new Promise((resolve,reject)=>{
      request.signal.addEventListener("abort",()=>{node.onerror=null;node.removeAttribute("src");reject();},{once:true});
      node.addEventListener(video ? "loadeddata":"load",resolve,{once:true});
      node.onerror=reject;
      node.src=mediaURL;
    });
    if (request.signal.aborted || request !== mediaLoad) return;
    clearTimeout(request.deadline);
    mediaNode=node;
    node.onerror=()=>mediaFailed(request);
    if (visible) playStage();
  })().catch(()=>mediaFailed(request));
}

// Live battery pushes update values, never the reveal deadline. A new
// playback (including double-click replay) invalidates the previous one.
const readout = $("readout");
let revealTimer, playbackId = 0;
function resetReadout() {
  ++playbackId;
  clearTimeout(revealTimer);
  card.classList.remove("show-data");
  readout.classList.remove("revealed");
  readout.setAttribute("aria-hidden","true");
  readout.inert = true;
}
function queueReadout() {
  clearTimeout(revealTimer);
  const id = playbackId;
  const duration = Math.max(3, Number(cfg.popup?.duration_sec)||7)*1000;
  const raw = Number(cfg.popup?.info_delay_ms ?? 1600);
  const target = Math.min(5000, Math.max(0, Number.isFinite(raw) ? raw : 1600));
  const now = performance.now();
  const delay = Math.max(0, Math.min(playStart+target, timed ? shownAt+duration-1200 : Infinity) - now);
  const reveal = () => {
    if (!visible || id !== playbackId) return;
    readout.inert = false;
    readout.setAttribute("aria-hidden","false");
    card.classList.add("show-data");
    readout.classList.add("revealed");
  };
  if (delay === 0) reveal();
  else revealTimer = setTimeout(reveal, delay);
}
let shownAt = 0;
function playStage(resume = false) {
  if (!resume) {
    playStart = performance.now();
    resetReadout();
  }
  const useClassic = style()==="classic";
  const custom = style()==="custom" && !!mediaNode;
  const pending = style()==="custom" && !!mediaKey && !mediaNode && !mediaLoad?.failed;
  const useModel = !useClassic && !custom && !pending;
  card.classList.toggle("immersive",custom || pending);
  card.classList.toggle("loading",!!pending);
  classic.classList.toggle("hidden", !useClassic);
  classic.classList.remove("playing");
  clip.pause();
  if (!custom) mediaNode?.pause?.();
  mediaHost.classList.toggle("hidden",!custom);
  poster.classList.toggle("hidden",!useModel || !!scene);
  host.classList.toggle("ready",useModel && !!scene);
  host.style.visibility = !useModel ? "hidden" : "visible";
  scene?.setPaused(!useModel || !visible);
  // Never flash the 3D placeholder during a local video's initial decode.
  if (pending) { limitDecodeWait(); return; }
  if (!resume) queueReadout();
  if (useClassic) {
    if (!still() && visible && !clip.error) {
      clip.currentTime = 0;
      clip.playbackRate = speed();
      clip.play().then(() => {
        if (visible && style()==="classic" && !clip.paused) classic.classList.add("playing");
      }).catch(() => {}); // A silent first-frame WebP is already in place.
    }
    return;
  }
  if (custom) {
    if (mediaHost.firstChild !== mediaNode) mediaHost.replaceChildren(mediaNode);
    if (mediaNode.tagName==="VIDEO") {
      mediaNode.currentTime = 0;
      mediaNode.playbackRate=speed();
      const current = mediaLoad, token=playbackId;
      if (!reduced.matches) mediaNode.play().catch(() => {
        if (visible && current===mediaLoad && token===playbackId && mediaNode?.paused) mediaFailed(current);
      });
      else mediaNode.pause();
    } else mediaNode.src = mediaURL;
  } else {
    if (style()==="custom" && (!mediaKey || !mediaLoad || mediaLoad.failed)) notice("动画不可用，已切回耳机展示");
    if (scene) scene.replayLidOpen((performance.now() - playStart)/1000);
    else playPoster();
    if (style()!=="custom" || !mediaKey || mediaLoad?.failed) scheduleScene();
  }
}

function limitDecodeWait() {
  if (!timed || !mediaLoad || mediaLoad.failed || mediaNode) return;
  const req=mediaLoad;
  const limit=shownAt+Math.max(3,Number(cfg.popup?.duration_sec)||7)*1000-1200;
  clearTimeout(req.deadline);
  req.deadline=setTimeout(()=>mediaFailed(req), Math.max(0, Math.min(req.expiresAt,limit)-performance.now()));
}

function startCountdown(autoClose,at = performance.now()) {
  shownAt = at;
  timed = autoClose;
  clearTimeout(countdown);
  if (!autoClose) return;
  const id = sequence;
  countdown = setTimeout(() => {
    if (visible && id === sequence) api("hide_popup",id);
  }, Math.max(0,shownAt + Math.max(3,Number(cfg.popup?.duration_sec)||7)*1000 - performance.now()));
}

window.__FREEBUDS_APP__ = {
  onShow(data) {
    if (data.config) applyConfig(data.config,true);
    cancelClick();
    sequence = data.sequence ?? sequence+1;
    applySnapshot(data.snapshot || snapshot);
    visible = true;
    card.classList.remove("resting");
    startCountdown(data.auto_close !== false);
    playStage();
  },
  onRefresh(data) {
    if (!visible) return this.onShow(data);
    const switched = snapshot.device_name && data.snapshot?.device_name && snapshot.device_name !== data.snapshot.device_name;
    if (data.config) applyConfig(data.config, !!switched);
    applySnapshot(data.snapshot || snapshot);
    cancelClick();
    sequence = data.sequence ?? sequence+1;
    startCountdown(data.auto_close !== false);
    if (switched) playStage();
  },
  onHide() {
    cancelClick();
    visible = false;
    resetReadout();
    card.classList.add("resting");
    clearTimeout(countdown);
    clip.pause();
    classic.classList.remove("playing");
    if (mediaNode?.tagName === "VIDEO") {
      mediaNode.pause();
      try { mediaNode.currentTime = 0; } catch {}
    }
    scene?.setPaused(true);
    clearTimeout(noticeTimer);
    $("notice").textContent = "";
    card.classList.remove("loading");
    for (const anim of poster.getAnimations({subtree:true})) anim.cancel();
  },
  onStateUpdate:applySnapshot,
  onConfigUpdate:applyConfig
};

// Single-click navigation shares the stage with drag and double-click replay.
// Only the animation area waits for a possible second click.
let pendingClick, pointer, dragged = false, opening = false;
function cancelClick() {
  clearTimeout(pendingClick);
  pendingClick = null;
  pointer = null;
  dragged = false;
}
async function activate(id) {
  if (!visible || opening || id !== sequence) return;
  opening = true;
  clearTimeout(countdown);
  try {
    if (!await api("activate_popup",id)) throw new Error("navigation");
  } catch {
    if (visible && sequence === id) {
      notice("未能打开，请稍后再试");
      startCountdown(timed);
    }
  } finally {
    opening = false;
  }
}
card.onpointerdown = e => {
  if (e.button !== 0) return;
  pointer = {x:e.clientX,y:e.clientY,id:e.pointerId};
  dragged = false;
};
card.onpointermove = e => {
  if (pointer?.id === e.pointerId && pointer && Math.hypot(e.clientX-pointer.x,e.clientY-pointer.y)>5) {
    dragged = true;
    clearTimeout(pendingClick);
  }
};
card.onpointerup = () => { pointer = null; };
card.onpointercancel = () => { cancelClick(); dragged = true; };
card.onclick = e => {
  if (e.target.closest("#btn-close") || (e.detail && dragged)) return;
  const id = sequence;
  clearTimeout(pendingClick);
  if (e.target.closest("#stage") && e.detail) {
    if (e.detail === 1) pendingClick = setTimeout(()=>activate(id),260);
    return;
  }
  activate(id);
};
$("stage").ondblclick = () => {
  clearTimeout(pendingClick);
  if (visible && !dragged && !opening) { startCountdown(timed); playStage(); }
};
$("btn-close").onclick = e => {
  e?.stopPropagation();
  cancelClick();
  clearTimeout(countdown);
  api("hide_popup",sequence);
};
document.addEventListener("keydown", e => { if (e.key==="Escape") $("btn-close").click(); });
card.oncontextmenu = e => { e.preventDefault(); cancelClick(); api("open_settings"); };
reduced.onchange = () => { applyConfig({popup:cfg.popup}); if (visible) playStage(); };
