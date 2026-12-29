import * as THREE from "./vendor/three.module.min.js";

/**
 * High-craft procedural 3D HUAWEI FreeBuds 7i Charging Case & Earbuds
 * with PBR studio reflections, hinged lid-open choreography, floating buds,
 * dynamic LED battery state, customizable colors/finishes, and 360° drag spin.
 */
export class FreeBuds3DScene {
  constructor(container) {
    this.container = container;
    this.paused = true;
    this.motion = "bloom";
    this.autoRotate = true;
    this.animSpeed = 1.0;

    // Animation state
    this.animClock = 0;
    this.lastFrameTime = performance.now();
    this.rafId = null;

    // Drag-to-rotate state
    this.isDragging = false;
    this.lastPointer = { x: 0, y: 0 };
    this.targetRotY = 0.22;
    this.targetRotX = 0.14;
    this.currentRotY = -0.35;
    this.currentRotX = 0.14;
    this.dragVelocityY = 0;

    // Hardware & Theme parameters
    this.hardware = {
      case_color: "#F5F7FA",
      bud_color: "#FAFBFD",
      accent_metal: "#D6DCE5",
      finish: "glossy",
    };
    this.glowColor = "#4E8BFF";
    this.ledColorHex = "#22C55E";
    this.ledPulse = false;

    this._initRenderer();
    this._initLightingAndEnv();
    this._buildFreeBudsModel();
    this._bindInteractions();
    this._handleResize();

    this.resizeObserver = new ResizeObserver(() => this._handleResize());
    this.resizeObserver.observe(this.container);

    this.replayLidOpen();
  }

  _initRenderer() {
    this.scene = new THREE.Scene();

    const w = Math.max(1, this.container.clientWidth);
    const h = Math.max(1, this.container.clientHeight);
    this.camera = new THREE.PerspectiveCamera(32.5, w / h, 0.1, 50);
    this.camera.position.set(0, 1.46, 6.55);
    this.camera.lookAt(0, 0.085, 0);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: "default",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 0.87;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.container.appendChild(this.renderer.domElement);
  }

  _initLightingAndEnv() {
    // Bake a low-resolution panoramic studio once. The bundled Three.js
    // derives 64px cubemap faces from this 256px texture.
    const studio = document.createElement("canvas");
    studio.width = 256;
    studio.height = 128;
    const ctx = studio.getContext("2d");
    const backdrop = ctx.createLinearGradient(0,0,0,128);
    backdrop.addColorStop(0,"#c5d3ea");
    backdrop.addColorStop(.48,"#2b3952");
    backdrop.addColorStop(.78,"#141d2f");
    backdrop.addColorStop(1,"#778ba8");
    ctx.fillStyle = backdrop;
    ctx.fillRect(0,0,256,128);
    for (const [x,y,w,h,color] of [
      [0,0,256,24,"#ffffff"],[16,32,25,38,"#f6f8ff"],
      [76,28,9,44,"#fbfdff"],[117,31,40,27,"#e8f1ff"],
      [183,35,8,39,"#fff6ee"],[217,30,30,33,"#eef7ff"],
      [0,92,256,9,"#7687a9"],
    ]) {
      ctx.fillStyle=color;
      ctx.fillRect(x,y,w,h);
    }
    const panorama = new THREE.CanvasTexture(studio);
    panorama.colorSpace = THREE.SRGBColorSpace;
    panorama.mapping = THREE.EquirectangularReflectionMapping;
    const pmrem = new THREE.PMREMGenerator(this.renderer);
    this.envRT = pmrem.fromEquirectangular(panorama);
    this.scene.environment = this.envRT.texture;
    panorama.dispose();
    pmrem.dispose();

    // Direct studio lights
    this.ambientLight = new THREE.AmbientLight(0xffffff, 0.55);
    this.scene.add(this.ambientLight);

    this.keyLight = new THREE.DirectionalLight(0xffffff, 1.45);
    this.keyLight.position.set(-3.2, 5.2, 4.6);
    this.scene.add(this.keyLight);

    this.fillLight = new THREE.DirectionalLight(0xdbeafe, 0.85);
    this.fillLight.position.set(4.0, 2.5, 3.0);
    this.scene.add(this.fillLight);

    this.rimLight = new THREE.DirectionalLight(0x88b8ff, 0.95);
    this.rimLight.position.set(0.5, 3.5, -4.5);
    this.scene.add(this.rimLight);

    // Subtle colored underglow light synced to theme
    this.accentLight = new THREE.PointLight(0x4e8bff, 0.9, 6);
    this.accentLight.position.set(0, -1.1, 1.4);
    this.scene.add(this.accentLight);
  }

  _createPebbleHalfGeometry(isTop, rx, ry, rz, seamY) {
    // Parametric smooth ovoid pebble split cleanly at seamY
    const radialSegs = 64;
    const heightSegs = 28;
    const positions = [];
    const uvs = [];
    const indices = [];

    const sinSplit = THREE.MathUtils.clamp(seamY / ry, -0.92, 0.92);
    const phiSplit = Math.acos(sinSplit); // 0 = top pole, PI = bottom pole

    const phiStart = isTop ? 0 : phiSplit;
    const phiEnd = isTop ? phiSplit : Math.PI;

    for (let iy = 0; iy <= heightSegs; iy++) {
      const v = iy / heightSegs;
      const phi = phiStart + v * (phiEnd - phiStart);
      const sinPhi = Math.sin(phi);
      const cosPhi = Math.cos(phi);

      for (let ix = 0; ix <= radialSegs; ix++) {
        const u = ix / radialSegs;
        const theta = u * Math.PI * 2;
        const sinTheta = Math.sin(theta);
        const cosTheta = Math.cos(theta);

        // Subtle superellipsoid fullness so it looks like a sleek Huawei FreeBuds 7i pebble
        let x = rx * sinPhi * cosTheta;
        let y = ry * cosPhi;
        let z = rz * sinPhi * sinTheta;

        // Slightly flatter front & back faces like the real FreeBuds i-series pebble
        const flatFactor = 1.0 - 0.08 * Math.pow(Math.abs(sinTheta), 2.2) * sinPhi;
        z *= flatFactor;

        // Subtle bevel inward right at the seam lip for crisp physical seam look
        const distToSeam = Math.abs(y - seamY);
        if (distToSeam < 0.03) {
          const inset = 1.0 - (1.0 - distToSeam / 0.03) * 0.015;
          x *= inset;
          z *= inset;
        }

        positions.push(x, y, z);
        uvs.push(u, 1 - v);
      }
    }

    const row = radialSegs + 1;
    for (let iy = 0; iy < heightSegs; iy++) {
      for (let ix = 0; ix < radialSegs; ix++) {
        const a = iy * row + ix;
        const b = a + row;
        const c = b + 1;
        const d = a + 1;
        indices.push(a, d, b);
        indices.push(b, d, c);
      }
    }

    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
    geo.setIndex(indices);
    geo.computeVertexNormals();
    return geo;
  }

  _createLogoTexture(isDarkCase) {
    const canvas = document.createElement("canvas");
    canvas.width = 512;
    canvas.height = 128;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.font = "600 44px 'Segoe UI', 'HarmonyOS Sans SC', sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = isDarkCase ? "rgba(225, 232, 245, 0.55)" : "rgba(110, 120, 138, 0.52)";

    const text = "HUAWEI";
    const spacing = 14;
    const totalW = ctx.measureText(text).width + spacing * (text.length - 1);
    let x = (canvas.width - totalW) / 2;
    for (const ch of text) {
      const cw = ctx.measureText(ch).width;
      ctx.fillText(ch, x + cw / 2, canvas.height / 2);
      x += cw + spacing;
    }

    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  }

  _createShadowTexture() {
    const canvas = document.createElement("canvas");
    canvas.width = 256;
    canvas.height = 256;
    const ctx = canvas.getContext("2d");
    const grad = ctx.createRadialGradient(128, 128, 14, 128, 128, 120);
    grad.addColorStop(0, "rgba(15, 23, 42, 0.34)");
    grad.addColorStop(0.55, "rgba(15, 23, 42, 0.14)");
    grad.addColorStop(1, "rgba(15, 23, 42, 0.0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 256, 256);
    return new THREE.CanvasTexture(canvas);
  }

  _createLedGlowTexture() {
    const canvas = document.createElement("canvas");
    canvas.width = 128;
    canvas.height = 128;
    const ctx = canvas.getContext("2d");
    const grad = ctx.createRadialGradient(64, 64, 4, 64, 64, 60);
    grad.addColorStop(0, "rgba(255, 255, 255, 1.0)");
    grad.addColorStop(0.35, "rgba(255, 255, 255, 0.55)");
    grad.addColorStop(1, "rgba(255, 255, 255, 0.0)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 128, 128);
    return new THREE.CanvasTexture(canvas);
  }

  _buildEarbud(side) {
    // side: -1 = Left, +1 = Right
    const group = new THREE.Group();

    // 1. Sculpted tapered teardrop stem (LatheGeometry)
    const stemPts = [
      new THREE.Vector2(0.001, -0.58),
      new THREE.Vector2(0.048, -0.57),
      new THREE.Vector2(0.072, -0.51),
      new THREE.Vector2(0.082, -0.30),
      new THREE.Vector2(0.095, -0.02),
      new THREE.Vector2(0.118, 0.22),
      new THREE.Vector2(0.112, 0.34),
      new THREE.Vector2(0.065, 0.40),
      new THREE.Vector2(0.001, 0.42),
    ];
    const stemGeo = new THREE.LatheGeometry(stemPts, 32);
    // Slightly flatten front-to-back for sleek FreeBuds 7i contour
    stemGeo.scale(0.92, 1.0, 1.08);
    const stemMesh = new THREE.Mesh(stemGeo, this.budMaterial);
    group.add(stemMesh);

    // Metallic charging contact ring at bottom of stem
    const capGeo = new THREE.CylinderGeometry(0.058, 0.048, 0.045, 24);
    const capMesh = new THREE.Mesh(capGeo, this.metalMaterial);
    capMesh.position.set(0, -0.555, 0);
    group.add(capMesh);

    // Subtle metallic touch-bar accent along outer stem
    const barGeo = new THREE.CapsuleGeometry(0.015, 0.26, 8, 16);
    const barMesh = new THREE.Mesh(barGeo, this.metalMaterial);
    barMesh.position.set(side * 0.086, -0.04, 0.02);
    barMesh.rotation.z = -side * 0.05;
    group.add(barMesh);

    // 2. Sculpted acoustic sound head (rounded ergonomic chamber)
    const headGeo = new THREE.SphereGeometry(0.215, 32, 24);
    headGeo.scale(1.12, 0.94, 1.04);
    const headMesh = new THREE.Mesh(headGeo, this.budMaterial);
    headMesh.position.set(-side * 0.135, 0.295, 0.055);
    headMesh.rotation.z = side * 0.22;
    group.add(headMesh);

    // Dark glossy IR wear-detection sensor on inner face
    const sensorGeo = new THREE.CapsuleGeometry(0.036, 0.065, 6, 14);
    const sensorMesh = new THREE.Mesh(sensorGeo, this.darkDetailMaterial);
    sensorMesh.position.set(-side * 0.14, 0.25, 0.235);
    sensorMesh.rotation.z = side * 0.35;
    group.add(sensorMesh);

    // Upper acoustic vent slit
    const ventGeo = new THREE.CapsuleGeometry(0.014, 0.075, 4, 10);
    const ventMesh = new THREE.Mesh(ventGeo, this.darkDetailMaterial);
    ventMesh.position.set(-side * 0.06, 0.46, 0.05);
    ventMesh.rotation.z = Math.PI / 2 - side * 0.15;
    group.add(ventMesh);

    // 3. Angled nozzle + soft translucent silicone ear tip
    const nozzleGroup = new THREE.Group();
    nozzleGroup.position.set(-side * 0.295, 0.29, 0.105);
    nozzleGroup.rotation.z = side * 1.18;
    nozzleGroup.rotation.x = 0.24;

    const tipPts = [
      new THREE.Vector2(0.068, 0.0),
      new THREE.Vector2(0.118, 0.02),
      new THREE.Vector2(0.145, 0.095),
      new THREE.Vector2(0.132, 0.18),
      new THREE.Vector2(0.096, 0.23),
      new THREE.Vector2(0.058, 0.235),
      new THREE.Vector2(0.052, 0.17),
    ];
    const tipGeo = new THREE.LatheGeometry(tipPts, 32);
    const tipMesh = new THREE.Mesh(tipGeo, this.earTipMaterial);
    nozzleGroup.add(tipMesh);

    // Dark inner acoustic mesh inside ear tip
    const meshGeo = new THREE.CylinderGeometry(0.048, 0.048, 0.03, 18);
    const meshCore = new THREE.Mesh(meshGeo, this.darkDetailMaterial);
    meshCore.position.y = 0.18;
    nozzleGroup.add(meshCore);

    group.add(nozzleGroup);

    return group;
  }

  _buildFreeBudsModel() {
    this.rootGroup = new THREE.Group();
    this.rootGroup.position.set(0, -0.06, 0);
    this.scene.add(this.rootGroup);

    // Materials (updated dynamically via applyHardware)
    this.caseMaterial = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color(this.hardware.case_color),
      roughness: 0.14,
      metalness: 0.04,
      clearcoat: 1.0,
      clearcoatRoughness: 0.06,
      envMapIntensity: 1.15,
    });

    this.innerCaseMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#EAEFF7"),
      roughness: 0.38,
      metalness: 0.04,
    });

    this.recessMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#D4DCE8"),
      roughness: 0.55,
      metalness: 0.06,
    });

    this.budMaterial = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color(this.hardware.bud_color),
      roughness: 0.12,
      metalness: 0.05,
      clearcoat: 1.0,
      clearcoatRoughness: 0.05,
      envMapIntensity: 1.25,
    });

    this.earTipMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#F1F4F8"),
      roughness: 0.52,
      metalness: 0.0,
    });

    this.metalMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color(this.hardware.accent_metal),
      roughness: 0.18,
      metalness: 0.92,
      envMapIntensity: 1.4,
    });

    this.darkDetailMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#141820"),
      roughness: 0.3,
      metalness: 0.35,
    });

    this.goldPinMaterial = new THREE.MeshStandardMaterial({
      color: new THREE.Color("#EAB308"),
      roughness: 0.22,
      metalness: 0.95,
    });

    const rx = 1.24;
    const ry = 1.08;
    const rz = 0.64;
    const seamY = 0.24;

    this.caseGroup = new THREE.Group();
    this.rootGroup.add(this.caseGroup);

    // --- LOWER CASE BODY ---
    const lowerGeo = this._createPebbleHalfGeometry(false, rx, ry, rz, seamY);
    this.lowerMesh = new THREE.Mesh(lowerGeo, this.caseMaterial);
    this.caseGroup.add(this.lowerMesh);

    // Oval top deck plate at seamY
    const rScale = Math.sqrt(Math.max(0.01, 1 - (seamY / ry) ** 2));
    const deckGeo = new THREE.CircleGeometry(1.0, 56);
    deckGeo.rotateX(-Math.PI / 2);
    deckGeo.scale(rx * rScale * 0.975, 1, rz * rScale * 0.92);
    const deckMesh = new THREE.Mesh(deckGeo, this.innerCaseMaterial);
    deckMesh.position.y = seamY - 0.004;
    this.caseGroup.add(deckMesh);

    // Recessed cradle wells (soft satin interior shade + subtle rim + gold pogo pins)
    for (const side of [-1, 1]) {
      const wellGeo = new THREE.CircleGeometry(0.21, 32);
      wellGeo.rotateX(-Math.PI / 2);
      wellGeo.scale(1.12, 1, 0.84);
      const wellMesh = new THREE.Mesh(wellGeo, this.recessMaterial);
      wellMesh.position.set(side * 0.44, seamY + 0.002, 0.03);
      this.caseGroup.add(wellMesh);

      const pinGeo = new THREE.CylinderGeometry(0.022, 0.022, 0.02, 14);
      const pinMesh = new THREE.Mesh(pinGeo, this.goldPinMaterial);
      pinMesh.position.set(side * 0.44, seamY + 0.006, 0.03);
      this.caseGroup.add(pinMesh);
    }

    // Rear metallic hinge bar
    const hingeGeo = new THREE.CapsuleGeometry(0.032, 0.56, 8, 16);
    hingeGeo.rotateZ(Math.PI / 2);
    const hingeMesh = new THREE.Mesh(hingeGeo, this.metalMaterial);
    hingeMesh.position.set(0, seamY, -rz * rScale * 0.90);
    this.caseGroup.add(hingeMesh);

    // Front "HUAWEI" subtle logo plane
    this.darkLogo = false;
    this.logoMat = new THREE.MeshBasicMaterial({
      map: this._createLogoTexture(false),
      transparent: true,
      depthWrite: false,
    });
    const logoPlane = new THREE.Mesh(new THREE.PlaneGeometry(0.82, 0.205), this.logoMat);
    logoPlane.position.set(0, -0.02, rz * 0.945);
    this.caseGroup.add(logoPlane);

    // Front Status LED dot + soft glow sprite
    this.ledMat = new THREE.MeshBasicMaterial({ color: new THREE.Color(this.ledColorHex) });
    this.ledMesh = new THREE.Mesh(new THREE.SphereGeometry(0.034, 16, 16), this.ledMat);
    this.ledMesh.position.set(0, -0.25, rz * 0.915);
    this.caseGroup.add(this.ledMesh);

    this.ledSpriteMat = new THREE.SpriteMaterial({
      map: this._createLedGlowTexture(),
      color: new THREE.Color(this.ledColorHex),
      transparent: true,
      opacity: 0.72,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    this.ledSprite = new THREE.Sprite(this.ledSpriteMat);
    this.ledSprite.scale.set(0.26, 0.26, 1);
    this.ledSprite.position.set(0, -0.25, rz * 0.94);
    this.caseGroup.add(this.ledSprite);

    // --- HINGED UPPER LID ---
    const hingeZ = -rz * rScale * 0.89;
    this.lidPivot = new THREE.Group();
    this.lidPivot.position.set(0, seamY, hingeZ);
    this.caseGroup.add(this.lidPivot);

    const lidOffset = new THREE.Group();
    lidOffset.position.set(0, -seamY, -hingeZ);
    this.lidPivot.add(lidOffset);

    const upperGeo = this._createPebbleHalfGeometry(true, rx, ry, rz, seamY);
    this.upperMesh = new THREE.Mesh(upperGeo, this.caseMaterial);
    lidOffset.add(this.upperMesh);

    // Inner lid bottom liner
    const lidLinerGeo = new THREE.CircleGeometry(1.0, 56);
    lidLinerGeo.rotateX(Math.PI / 2);
    lidLinerGeo.scale(rx * rScale * 0.97, 1, rz * rScale * 0.91);
    const lidLiner = new THREE.Mesh(lidLinerGeo, this.innerCaseMaterial);
    lidLiner.position.y = seamY + 0.005;
    lidOffset.add(lidLiner);

    // Subtle sculpted satin cups on lid underside (matching interior shade)
    for (const side of [-1, 1]) {
      const cupGeo = new THREE.CircleGeometry(0.19, 28);
      cupGeo.rotateX(Math.PI / 2);
      cupGeo.scale(1.1, 1, 0.85);
      const cupMesh = new THREE.Mesh(cupGeo, this.recessMaterial);
      cupMesh.position.set(side * 0.44, seamY + 0.002, 0.03);
      lidOffset.add(cupMesh);
    }

    // --- LEFT & RIGHT EARBUDS ---
    this.leftBud = this._buildEarbud(-1);
    this.rightBud = this._buildEarbud(1);
    this.leftBud.scale.setScalar(0.92);
    this.rightBud.scale.setScalar(0.92);
    this.caseGroup.add(this.leftBud);
    this.caseGroup.add(this.rightBud);

    // --- FLOATING GROUND SHADOW + THEME AURA RING ---
    const shadowMat = new THREE.MeshBasicMaterial({
      map: this._createShadowTexture(),
      transparent: true,
      depthWrite: false,
    });
    this.shadowPlane = new THREE.Mesh(new THREE.PlaneGeometry(3.0, 1.95), shadowMat);
    this.shadowPlane.rotation.x = -Math.PI / 2;
    this.shadowPlane.position.set(0, -1.26, 0);
    this.rootGroup.add(this.shadowPlane);

    const ringGeo = new THREE.RingGeometry(1.12, 1.18, 64);
    ringGeo.rotateX(-Math.PI / 2);
    this.auraRingMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color(this.glowColor),
      transparent: true,
      opacity: 0.28,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    this.auraRing = new THREE.Mesh(ringGeo, this.auraRingMat);
    this.auraRing.position.set(0, -1.24, 0);
    this.rootGroup.add(this.auraRing);

    this.applyHardware(this.hardware);
  }

  _bindInteractions() {
    const dom = this.renderer.domElement;

    dom.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      this.isDragging = true;
      this.lastPointer.x = e.clientX;
      this.lastPointer.y = e.clientY;
      this.dragVelocityY = 0;
      dom.setPointerCapture(e.pointerId);
      this._startLoop();
    });

    dom.addEventListener("pointermove", (e) => {
      if (!this.isDragging) return;
      const dx = e.clientX - this.lastPointer.x;
      const dy = e.clientY - this.lastPointer.y;
      this.lastPointer.x = e.clientX;
      this.lastPointer.y = e.clientY;

      this.targetRotY += dx * 0.011;
      this.targetRotX = THREE.MathUtils.clamp(this.targetRotX + dy * 0.007, -0.42, 0.58);
      this.dragVelocityY = this.motion === "still" ? 0 : dx * 0.008;
    });

    const endDrag = () => {
      this.isDragging = false;
    };
    dom.addEventListener("pointerup", endDrag);
    dom.addEventListener("pointercancel", endDrag);

    // The popup handles double-click replay for every stage type.
  }

  _handleResize() {
    const w = Math.max(1, this.container.clientWidth);
    const h = Math.max(1, this.container.clientHeight);
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const size = w+":"+h+":"+ratio;
    if (size === this.size) return;
    this.size = size;
    if (this.renderer.getPixelRatio() !== ratio) this.renderer.setPixelRatio(ratio);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    this._startLoop();
  }

  applyHardware(hw) {
    if (!hw) return;
    const next = { ...this.hardware, ...hw };
    const key = [next.case_color,next.bud_color,next.accent_metal,next.finish].join("|");
    if (key === this.hardwareKey) return;
    this.hardwareKey = key;
    this.hardware = next;

    const caseColor = new THREE.Color(this.hardware.case_color || "#F5F7FA");
    const budColor = new THREE.Color(this.hardware.bud_color || "#FAFBFD");
    const metalColor = new THREE.Color(this.hardware.accent_metal || "#D6DCE5");
    const finish = this.hardware.finish || "glossy";

    this.caseMaterial.color.copy(caseColor);
    this.budMaterial.color.copy(budColor);
    this.metalMaterial.color.copy(metalColor);

    // Derive inner liner & ear tip colors smoothly from case/bud color
    const hsl = {};
    caseColor.getHSL(hsl);
    const isDark = hsl.l < 0.35;

    const innerColor = caseColor.clone().offsetHSL(0, 0, isDark ? 0.05 : -0.04);
    this.innerCaseMaterial.color.copy(innerColor);

    const recessColor = caseColor.clone().offsetHSL(0, 0, isDark ? -0.03 : -0.10);
    this.recessMaterial.color.copy(recessColor);

    const tipColor = budColor.clone().offsetHSL(0, -0.05, isDark ? 0.05 : -0.02);
    this.earTipMaterial.color.copy(tipColor);

    if (finish === "matte") {
      this.caseMaterial.roughness = 0.44;
      this.caseMaterial.metalness = 0.08;
      this.caseMaterial.clearcoat = 0.12;
      this.budMaterial.roughness = 0.28;
      this.budMaterial.metalness = 0.1;
      this.budMaterial.clearcoat = 0.35;
    } else if (finish === "metallic") {
      this.caseMaterial.roughness = 0.22;
      this.caseMaterial.metalness = 0.62;
      this.caseMaterial.clearcoat = 0.75;
      this.budMaterial.roughness = 0.18;
      this.budMaterial.metalness = 0.58;
      this.budMaterial.clearcoat = 0.85;
    } else {
      // glossy ceramic
      this.caseMaterial.roughness = 0.12;
      this.caseMaterial.metalness = 0.04;
      this.caseMaterial.clearcoat = 1.0;
      this.caseMaterial.clearcoatRoughness = 0.05;
      this.budMaterial.roughness = 0.10;
      this.budMaterial.metalness = 0.05;
      this.budMaterial.clearcoat = 1.0;
      this.budMaterial.clearcoatRoughness = 0.04;
    }

    this._startLoop();
    if (isDark === this.darkLogo) return;
    this.darkLogo = isDark;
    if (this.logoMat.map) {
      this.logoMat.map.dispose();
    }
    this.logoMat.map = this._createLogoTexture(isDark);
    this.logoMat.needsUpdate = true;
  }

  applyThemeAccent(glowHex) {
    if (!glowHex || this.lastAccent === glowHex) return;
    this.lastAccent = glowHex;
    this.glowColor = glowHex;
    this._startLoop();
    const c = new THREE.Color(glowHex);
    this.accentLight.color.copy(c);
    this.auraRingMat.color.copy(c);
    this.rimLight.color.copy(c).lerp(new THREE.Color(0xffffff), 0.45);
  }

  setLedState(caseBattery, isConnecting) {
    if (isConnecting) {
      this.ledColorHex = "#38BDF8";
      this.ledPulse = true;
    } else if (caseBattery !== null && caseBattery !== undefined && caseBattery <= 15) {
      this.ledColorHex = "#EF4444";
      this.ledPulse = true;
    } else if (caseBattery !== null && caseBattery !== undefined && caseBattery <= 45) {
      this.ledColorHex = "#F59E0B";
      this.ledPulse = false;
    } else {
      this.ledColorHex = "#22C55E";
      this.ledPulse = false;
    }
    if (this._lastLed === this.ledColorHex) return;
    this._lastLed = this.ledColorHex;
    this._startLoop();
    const c = new THREE.Color(this.ledColorHex);
    this.ledMat.color.copy(c);
    this.ledSpriteMat.color.copy(c);
  }

  prime() {
    // Compile materials and upload textures once, including the closed/open meshes.
    this.animClock = 1;
    this._updateAnimation(0);
    this.renderer.render(this.scene, this.camera);
  }

  setAnimationOptions({ autoRotate, animSpeed, motion }) {
    const changed = this.motion !== motion || this.animSpeed !== animSpeed || this.autoRotate !== autoRotate;
    this.motion = motion || "bloom";
    if (typeof autoRotate === "boolean") this.autoRotate = autoRotate;
    if (typeof animSpeed === "number" && animSpeed > 0.2) this.animSpeed = animSpeed;
    if (changed) this._startLoop();
  }

  replayLidOpen(elapsedSeconds = 0) {
    this.animClock = this.motion === "still" ? 1 : elapsedSeconds * this.animSpeed;
    this.isDragging = false;
    this.dragVelocityY = 0;
    this.currentRotY = this.targetRotY = 0;
    this.currentRotX = this.targetRotX = 0.08;
    this.lastFrameTime = performance.now();
    this._startLoop();
  }

  setPaused(paused) {
    this.paused = paused;
    if (!paused) {
      this.lastFrameTime = performance.now();
      if (!this.rafId) {
        this._startLoop();
      }
    } else if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  _easeOutBack(t) {
    const c1 = 1.45;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  }

  _easeOutCubic(t) {
    return 1 - Math.pow(1 - t, 3);
  }

  _startLoop() {
    if (this.paused || this.rafId !== null) return;
    // Wake immediately on drag or state changes. Use elapsed time for inertia,
    // with a lower drawing rate for the subtle, settled pose.
    const tick = (now) => {
      if (this.paused) {
        this.rafId = null;
        return;
      }
      this.rafId = null;
      const elapsed = (now - this.lastFrameTime) / 1000;
      const still = this.motion === "still";
      const idle = this.animClock > .85 && !this.isDragging && Math.abs(this.dragVelocityY)<.001;
      const quiet = idle && !this.autoRotate && !this.ledPulse;
      if (!still && idle && elapsed < (quiet ? 1/16 : 1/32)) {
        this.rafId = requestAnimationFrame(tick);
        return;
      }
      this.lastFrameTime = now;
      const dt = Math.max(0, Math.min(.12, elapsed));
      this.animClock = still ? 1 : this.animClock + Math.max(0, elapsed) * this.animSpeed;
      this._updateAnimation(dt);
      this.renderer.render(this.scene, this.camera);
      if (this.paused) return;
      if (!still || this.isDragging || Math.abs(this.currentRotY-this.targetRotY)>.002 ||
          Math.abs(this.currentRotX-this.targetRotX)>.002) {
        this.rafId = requestAnimationFrame(tick);
      }
    };
    this.rafId = requestAnimationFrame(tick);
  }

  _updateAnimation(dt) {
    const t = this.animClock;
    const clamp = v => THREE.MathUtils.clamp(v, 0, 1);
    const still = this.motion === "still", spread = this.motion === "spread";
    const spin = this.motion === "spin", wave = this.motion === "wave";
    const entryEase = this._easeOutCubic(clamp(t / .26));
    const hoverY = still ? 0 : Math.sin(t * 2.1) * .021;
    this.caseGroup.position.y = (1-entryEase) * -.18 + hoverY;
    this.caseGroup.scale.setScalar(.91 + .09 * entryEase);
    this.caseGroup.rotation.y = (spin ? -Math.PI * 1.5 : -.23) *
      (1 - this._easeOutCubic(clamp(t / (spin ? .68 : .38))));

    const lidP = clamp((t - .025) / .285);
    this.lidPivot.rotation.x = -1.84 * this._easeOutBack(lidP);
    for (const side of [-1, 1]) {
      const bud = side < 0 ? this.leftBud : this.rightBud;
      const delay = side < 0 ? .115 : wave ? .28 : .14;
      const lift = clamp((t-delay) / (spread ? .445 : .36));
      const ease = this._easeOutBack(lift);
      const drift = still ? 0 : Math.sin(t * 2.5 + side) * .027 * lift;
      const sway = still ? 0 : Math.sin(t * 1.5) * .055 * lift;
      const arc = spread ? .31 * Math.sin(Math.PI * lift) : 0;
      const x = .45 + (spread ? .67 : .40) * ease + arc;
      const y = .28 + (spread ? .77 : .99) * ease + drift;
      bud.position.set(side*x, y, .03 + .35 * ease);
      bud.rotation.set(.14*ease, -side*(.67*ease+sway), side*(.22*ease+arc));
      bud.scale.setScalar(.90+.29*lift);
    }

    // 4. Showcase turntable & smooth drag inertia
    if (!this.isDragging) {
      if (Math.abs(this.dragVelocityY) > 0.0005) {
        this.targetRotY += this.dragVelocityY * dt * 60;
        this.dragVelocityY *= Math.pow(0.06, dt);
      } else if (this.autoRotate && !still && t > 0.85) {
        this.targetRotY += dt * 0.34 * this.animSpeed;
      }
    }

    const damp = 1 - Math.exp(-8.5 * dt);
    this.currentRotY += (this.targetRotY - this.currentRotY) * damp;
    this.currentRotX += (this.targetRotX - this.currentRotX) * damp;

    this.rootGroup.rotation.y = this.currentRotY;
    this.rootGroup.rotation.x = this.currentRotX;

    // 5. LED & Aura breathing
    if (this.ledPulse) {
      const p = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * 5.2));
      this.ledSpriteMat.opacity = 0.85 * p;
      this.ledSprite.scale.setScalar(0.22 + 0.10 * p);
    } else {
      this.ledSpriteMat.opacity = 0.65;
      this.ledSprite.scale.setScalar(0.2);
    }

    const ringScale = 0.96 + 0.08 * Math.sin(t * 2.1);
    this.auraRing.scale.set(ringScale, 1, ringScale);
    this.auraRingMat.opacity = (0.07 + 0.03 * Math.sin(t * 2.1)) * entryEase;
  }
}
