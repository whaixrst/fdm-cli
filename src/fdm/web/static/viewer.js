/* Local interactive GLB viewer built on the vendored three.js bundle.
 * Loaded lazily by app.js; no network/CDN access and no model mutation.
 */
(function () {
  "use strict";

  function make(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "未知大小";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KiB";
    return (bytes / 1048576).toFixed(1) + " MiB";
  }

  function mount(host, options) {
    const config = options || {};
    const models = (config.models || []).filter((item) => item && item.url);
    const lib = window.FdmThree;
    let disposed = false;
    let running = false;
    let raf = 0;
    let abort = null;
    let renderer = null;
    let scene = null;
    let camera = null;
    let controls = null;
    let pmrem = null;
    let envTarget = null;
    let bounds = null;
    let resizeObserver = null;
    let loadedBytes = 0;
    const groups = [];
    const materials = new Set();

    const shell = make("div", "viewer-shell");
    const toolbar = make("div", "viewer-toolbar");
    const viewButtons = make("div", "viewer-button-row");
    const actionButtons = make("div", "viewer-button-row");
    const legend = make("div", "viewer-legend");
    const status = make("div", "viewer-status", "准备加载 3D 模型…");
    const stage = make("div", "viewer-stage");
    const canvas = document.createElement("canvas");
    canvas.className = "viewer-canvas";
    canvas.setAttribute("aria-label", "交互式 3D 模型预览");
    const loading = make("div", "viewer-loading");
    const loadingText = make("div", "viewer-loading-text", "准备加载 3D 模型…");
    const loadingBarTrack = make("div", "viewer-loading-track");
    const loadingBar = make("div", "viewer-loading-bar");
    loadingBarTrack.append(loadingBar);
    loading.append(loadingText, loadingBarTrack);
    stage.append(canvas, loading);
    const fallbackHost = make("div", "viewer-fallback is-hidden");
    toolbar.append(viewButtons, actionButtons);
    shell.append(toolbar, legend, status, stage, fallbackHost);
    host.append(shell);

    const viewDefs = [
      ["front", "正面", [0, 0, 1]],
      ["left", "左侧", [-1, 0, 0]],
      ["back", "背面", [0, 0, -1]],
      ["right", "右侧", [1, 0, 0]],
      ["home", "复位", [0.38, 0.28, 1]],
    ];
    if (config.interact) {
      viewDefs.splice(4, 0, ["top", "俯视", [0, 1, 0.0001]], ["bottom", "仰视", [0, -1, 0.0001]]);
    }
    const viewButtonsByKey = {};
    for (const [key, label, direction] of viewDefs) {
      const button = make("button", "viewer-button", label);
      button.type = "button";
      button.disabled = true;
      button.dataset.view = key;
      button.onclick = () => setView(direction, key);
      viewButtons.append(button);
      viewButtonsByKey[key] = button;
    }
    const wireButton = make("button", "viewer-button", "线框");
    wireButton.type = "button";
    wireButton.disabled = true;
    wireButton.onclick = () => {
      const enabled = !wireButton.classList.contains("active");
      wireButton.classList.toggle("active", enabled);
      wireButton.setAttribute("aria-pressed", String(enabled));
      for (const material of materials) material.wireframe = enabled;
    };
    const fullscreenButton = make("button", "viewer-button", "全屏");
    fullscreenButton.type = "button";
    fullscreenButton.onclick = () => {
      if (document.fullscreenElement === shell) {
        document.exitFullscreen().catch(() => {});
      } else if (shell.requestFullscreen) {
        shell.requestFullscreen().catch(() => {});
      }
    };
    const screenshotButton = make("button", "viewer-button", "保存截图");
    screenshotButton.type = "button";
    screenshotButton.disabled = true;
    screenshotButton.onclick = () => {
      if (!renderer || !scene || !camera) return;
      renderer.render(scene, camera);
      canvas.toBlob((blob) => {
        if (!blob) return;
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = config.downloadName || "fdm-model.png";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      }, "image/png");
    };
    // Only the design workspace owns editing controls. Leave report viewers alone.
    const tools = make("div", "viewer-button-row");
    if (config.interact) {
      const disclosure = (label, panel) => {
        const trigger = make("button", "viewer-button", label);
        trigger.type = "button";
        const expand = open => {
          panel.hidden = !open;
          trigger.setAttribute("aria-expanded", String(open));
        };
        expand(false);
        trigger.onclick = () => {
          const open = panel.hidden;
          collapse();
          expand(open);
        };
        return {trigger, close: () => expand(false)};
      };
      const views = disclosure("视角", viewButtons);
      const extra = disclosure("更多", actionButtons);
      function collapse() { views.close(); extra.close(); }
      actionButtons.append(wireButton, screenshotButton);
      toolbar.replaceChildren(tools, views.trigger, fullscreenButton, extra.trigger, viewButtons, actionButtons);
      toolbar.classList.add("model-toolbar");
      toolbar.addEventListener("click", event => {
        if (event.target.closest("button") && !event.target.hasAttribute("aria-expanded")) collapse();
      });
      toolbar.addEventListener("keydown", event => {
        if (event.key !== "Escape") return;
        if (!viewButtons.hidden) views.trigger.focus();
        if (!actionButtons.hidden) extra.trigger.focus();
        collapse();
      });
    } else {
      actionButtons.append(wireButton, fullscreenButton, screenshotButton);
    }

    function setLoading(text, percent) {
      loadingText.textContent = text;
      if (Number.isFinite(percent)) {
        loadingBar.style.width = Math.max(0, Math.min(100, percent)) + "%";
      } else {
        loadingBar.style.width = "35%";
      }
    }

    function setActiveView(key) {
      for (const [name, button] of Object.entries(viewButtonsByKey)) {
        button.classList.toggle("active", name === key);
      }
    }

    function showFallback(reason) {
      if (disposed) return;
      stop();
      disposeScene();
      toolbar.classList.add("is-hidden");
      legend.classList.add("is-hidden");
      loading.classList.add("is-hidden");
      status.classList.add("viewer-status-error");
      status.textContent = "3D 预览不可用，已切换为静态四视图：" + reason;
      fallbackHost.classList.remove("is-hidden");
      fallbackHost.replaceChildren();
      try {
        const fallback = config.fallback ? config.fallback(reason) : null;
        if (fallback) fallbackHost.append(fallback);
      } catch (err) {
        fallbackHost.append(make("div", "hint warning", "静态预览也未能加载：" + err.message));
      }
    }

    function stop() {
      running = false;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      if (abort) {
        try { abort.abort(); } catch (err) { /* ignore */ }
        abort = null;
      }
    }

    function disposeScene() {
      if (scene) {
        scene.traverse((item) => {
          if (!item.isMesh) return;
          if (item.geometry) item.geometry.dispose();
          const list = Array.isArray(item.material) ? item.material : [item.material];
          for (const material of list) {
            if (!material) continue;
            for (const value of Object.values(material)) {
              if (value && value.isTexture) value.dispose();
            }
            material.dispose();
          }
        });
        scene.clear();
      }
      materials.clear();
      groups.length = 0;
      if (controls) controls.dispose();
      controls = null;
      if (envTarget) envTarget.dispose();
      envTarget = null;
      if (pmrem) pmrem.dispose();
      pmrem = null;
      if (renderer) {
        try { renderer.dispose(); } catch (err) { /* ignore */ }
        try { renderer.forceContextLoss(); } catch (err) { /* ignore */ }
      }
      renderer = null;
      scene = null;
      camera = null;
      bounds = null;
    }

    function initScene() {
      if (!lib || !lib.THREE) throw new Error("3D 查看器脚本尚未加载");
      const THREE = lib.THREE;
      renderer = new THREE.WebGLRenderer({
        canvas,
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
      renderer.outputColorSpace = THREE.SRGBColorSpace;
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.0;
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.setClearColor(0x1c2531, 0);
      scene = new THREE.Scene();
      pmrem = new THREE.PMREMGenerator(renderer);
      const room = new lib.RoomEnvironment();
      envTarget = pmrem.fromScene(room, 0.04);
      scene.environment = envTarget.texture;
      if ("environmentIntensity" in scene) scene.environmentIntensity = 0.45;
      const keyLight = new THREE.DirectionalLight(0xffffff, 0.85);
      keyLight.position.set(3.5, 5.5, 4.5);
      scene.add(keyLight);
      const fillLight = new THREE.DirectionalLight(0xd7e6ff, 0.25);
      fillLight.position.set(-4.5, 2.5, -3);
      scene.add(fillLight);
      camera = new THREE.PerspectiveCamera(38, 1, 0.001, 10000);
      controls = new lib.OrbitControls(camera, canvas);
      controls.enableDamping = true;
      controls.dampingFactor = 0.08;
      controls.screenSpacePanning = true;
      controls.rotateSpeed = 0.8;
      controls.zoomSpeed = 0.8;
      controls.addEventListener("start", () => setActiveView(""));
      resize();
      if (window.ResizeObserver) {
        resizeObserver = new ResizeObserver(resize);
        resizeObserver.observe(stage);
      } else {
        window.addEventListener("resize", resize);
      }
      canvas.addEventListener("dblclick", () => setView([0.38, 0.28, 1], "home"));
      canvas.addEventListener("webglcontextlost", (event) => {
        event.preventDefault();
        showFallback("WebGL 上下文丢失");
      });
    }

    function resize() {
      if (!renderer || !camera) return;
      const width = Math.max(stage.clientWidth || host.clientWidth || 640, 240);
      const height = Math.max(stage.clientHeight || 480, 240);
      renderer.setSize(width, height, false);
      camera.aspect = width / Math.max(height, 1);
      camera.updateProjectionMatrix();
    }

    function fitBounds() {
      if (!bounds || !camera || !controls) return;
      const THREE = lib.THREE;
      const fov = THREE.MathUtils.degToRad(camera.fov);
      const distance = bounds.radius / Math.sin(fov / 2) * 1.12;
      bounds.distance = Math.max(distance, 1e-5);
      controls.minDistance = bounds.distance * 0.15;
      controls.maxDistance = bounds.distance * 8;
      camera.near = Math.max(bounds.distance * 0.001, 0.0001);
      camera.far = bounds.distance * 100;
      camera.updateProjectionMatrix();
    }

    function setView(direction, key) {
      if (!bounds || !camera || !controls) return;
      const THREE = lib.THREE;
      const vector = new THREE.Vector3(direction[0], direction[1], direction[2]).normalize();
      camera.position.copy(bounds.center).addScaledVector(vector, bounds.distance);
      camera.up.set(0, 1, 0);
      controls.target.copy(bounds.center);
      controls.update();
      setActiveView(key || "");
    }

    function renderFrame() {
      if (!running) return;
      raf = requestAnimationFrame(renderFrame);
      if (!renderer || !scene || !camera) return;
      controls.update();
      renderer.render(scene, camera);
    }

    async function fetchModel(model, signal) {
      const response = await fetch(model.url, { signal });
      if (!response.ok) {
        let detail = "HTTP " + response.status;
        try { detail = (await response.json()).error || detail; } catch (err) { /* not JSON */ }
        throw new Error(detail);
      }
      const header = Number(response.headers.get("Content-Length"));
      const total = Number.isFinite(header) && header > 0 ? header : 0;
      const label = model.label || model.name || "模型";
      let received = 0;
      let lastPaint = 0;
      const paint = (force) => {
        const now = Date.now();
        if (!force && now - lastPaint < 80) return;
        lastPaint = now;
        const percent = total ? received / total * 100 : null;
        setLoading("正在读取 " + label + " · " + formatBytes(received) +
          (total ? " / " + formatBytes(total) : "") +
          (percent === null ? "…" : " · " + percent.toFixed(0) + "%"), percent);
      };
      paint(true);
      if (!response.body || !response.body.getReader) {
        const buffer = await response.arrayBuffer();
        received = buffer.byteLength;
        paint(true);
        return buffer;
      }
      const reader = response.body.getReader();
      const chunks = [];
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        chunks.push(value);
        received += value.byteLength;
        paint(false);
      }
      paint(true);
      const merged = new Uint8Array(received);
      let offset = 0;
      for (const chunk of chunks) {
        merged.set(chunk, offset);
        offset += chunk.byteLength;
      }
      return merged.buffer;
    }

    function parseModel(buffer, label, signal) {
      return new Promise((resolve, reject) => {
        if (signal.aborted) {
          reject(new DOMException("aborted", "AbortError"));
          return;
        }
        setLoading("正在解析模型 " + label + "…", null);
        let settled = false;
        const done = (gltf) => {
          if (settled) return;
          settled = true;
          resolve(gltf);
        };
        const failed = (error) => {
          if (settled) return;
          settled = true;
          reject(error instanceof Error ? error : new Error(String(error || "模型解析失败")));
        };
        try {
          const loader = new lib.GLTFLoader();
          loader.parse(buffer, "", done, failed);
        } catch (error) {
          failed(error);
        }
      });
    }

    function setupSceneGraph() {
      const THREE = lib.THREE;
      let totalTriangles = 0;
      for (const entry of groups) {
        entry.group.visible = entry.visible;
        entry.group.traverse((item) => {
          if (!item.isMesh) return;
          const list = Array.isArray(item.material) ? item.material : [item.material];
          for (const material of list) {
            if (!material) continue;
            materials.add(material);
            if ("envMapIntensity" in material) material.envMapIntensity = 1.0;
          }
          const geometry = item.geometry;
          if (geometry) {
            const count = geometry.index ? geometry.index.count : (geometry.attributes.position ? geometry.attributes.position.count : 0);
            totalTriangles += Math.floor(count / 3);
          }
        });
      }
      const box = new THREE.Box3();
      const visible = groups.filter((entry) => entry.visible && entry.group.children.length);
      for (const entry of (visible.length ? visible : groups)) box.expandByObject(entry.group);
      if (box.isEmpty()) throw new Error("模型没有可显示的几何体");
      const sphere = box.getBoundingSphere(new THREE.Sphere());
      if (!Number.isFinite(sphere.radius) || sphere.radius <= 0) throw new Error("模型包围盒无效");
      bounds = { center: sphere.center.clone(), radius: sphere.radius, distance: 1 };
      fitBounds();
      setView([0.38, 0.28, 1], "home");
      for (const button of Object.values(viewButtonsByKey)) button.disabled = false;
      wireButton.disabled = false;
      screenshotButton.disabled = false;
      loading.classList.add("is-hidden");
      const names = models.map((item) => item.label || item.name || "模型").join("、");
      status.textContent = "已加载 " + models.length + " 个模型 · " + formatBytes(loadedBytes) +
        " · " + totalTriangles.toLocaleString("zh-CN") + " 面 · 拖动旋转 / 滚轮缩放 / 右键平移";
      status.title = names;
    }

    function buildLegend() {
      legend.replaceChildren();
      if (!models.length) return;
      const list = make("div", "viewer-legend-list");
      for (let index = 0; index < models.length; index += 1) {
        const model = models[index];
        const color = /^#[0-9a-fA-F]{6}$/.test(String(model.color || "")) ? model.color : "#9fb3c8";
        const item = make("label", "viewer-legend-item");
        if (models.length > 1) {
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = model.visible !== false;
          checkbox.addEventListener("change", () => {
            const group = groups[index];
            if (group) {
              group.visible = checkbox.checked;
              const visible = groups.filter((entry) => entry.visible && entry.group.children.length);
              const box = new lib.THREE.Box3();
              for (const entry of (visible.length ? visible : groups)) box.expandByObject(entry.group);
              if (!box.isEmpty()) {
                const sphere = box.getBoundingSphere(new lib.THREE.Sphere());
                if (Number.isFinite(sphere.radius) && sphere.radius > 0) {
                  bounds = { center: sphere.center.clone(), radius: sphere.radius, distance: bounds.distance };
                  fitBounds();
                  setView([0.38, 0.28, 1], "home");
                }
              }
            }
          });
          item.append(checkbox);
        }
        const swatch = make("span", "viewer-swatch");
        swatch.style.background = color;
        item.append(swatch, make("span", "viewer-legend-label", model.label || model.name || "模型"));
        list.append(item);
      }
      legend.append(list);
    }

    function installPicker(picker) {
      const meshes = [];
      groups[0].group.traverse(item => { if (item.isMesh) meshes.push(item); });
      const geometry = meshes[0]?.geometry;
      const colors = geometry?.attributes.color;
      if (meshes.length !== 1 || geometry.index || colors?.count !== picker.count * 3) {
        throw new Error("预览面序与源工程不符");
      }
      const original = colors.array.slice();
      picker.repaint = () => {
        colors.array.set(original);
        for (const face of picker.protected || []) {
          for (let i = 0; i < 3; i++) colors.setXYZ(face * 3 + i, 0.02, 0.25, 1);
        }
        for (const face of picker.faces) {
          for (let i = 0; i < 3; i++) colors.setXYZ(face * 3 + i, 1, 0.2, 0.02);
        }
        colors.needsUpdate = true;
      };
      picker.repaint();
      const ray = new lib.THREE.Raycaster();
      let start;
      canvas.addEventListener("pointerdown", e => { start = e; });
      canvas.addEventListener("pointerup", e => {
        if (!running || start?.pointerId !== e.pointerId || e.button !== 0 ||
            Math.hypot(start.clientX - e.clientX, start.clientY - e.clientY) > 4) return;
        const rect = canvas.getBoundingClientRect();
        ray.setFromCamera(new lib.THREE.Vector2(
          2 * (e.clientX - rect.left) / rect.width - 1,
          1 - 2 * (e.clientY - rect.top) / rect.height), camera);
        const hit = ray.intersectObject(meshes[0], false)[0];
        if (hit) picker.pick(hit.faceIndex);
      });
    }

    async function loadAll() {
      if (!models.length) {
        showFallback("没有可加载的 GLB 模型");
        return;
      }
      abort = new AbortController();
      setLoading("初始化 3D 查看器…", null);
      try {
        initScene();
        for (const model of models) {
          const buffer = await fetchModel(model, abort.signal);
          loadedBytes += buffer.byteLength;
          const gltf = await parseModel(buffer, model.label || model.name || "模型", abort.signal);
          if (disposed || abort.signal.aborted) return;
          const group = new lib.THREE.Group();
          group.name = model.name || model.label || "model";
          group.add(gltf.scene);
          scene.add(group);
          groups.push({ group, model, visible: model.visible !== false });
        }
        if (disposed || abort.signal.aborted) return;
        setupSceneGraph();
        if (config.picker) installPicker(config.picker);
        if (config.interact) config.interact({tools,toolbar,group:groups[0].group,canvas,stage,camera,renderer,controls,scene,THREE:lib.THREE});
        running = true;
        renderFrame();
      } catch (error) {
        if (disposed || (error && error.name === "AbortError")) return;
        showFallback(error && error.message ? error.message : String(error));
      }
    }

    buildLegend();
    loadAll();

    return {
      dispose() {
        if (disposed) return;
        disposed = true;
        if (config.picker) config.picker.repaint = null;
        stop();
        if (resizeObserver) resizeObserver.disconnect();
        else window.removeEventListener("resize", resize);
        disposeScene();
        shell.remove();
      },
      setView(direction) {
        setView(direction, "");
      },
    };
  }

  window.FdmViewer = { mount, library: "three@0.187.0" };
})();
