import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { lookupColor, mixHex, relativeLuminance, supplierShortName } from '../constants.js';
import { Icon } from './Icons.jsx';

const VIEW_BUTTONS = [
  { key: 'iso', label: '等轴' },
  { key: 'top', label: '俯视' },
  { key: 'tail', label: '尾视' },
  { key: 'door', label: '门视' },
  { key: 'side', label: '侧视' },
  { key: 'reset', label: '重置' },
];

const SPEED_OPTIONS = [0.5, 1, 2];

function resolveColor(item, colorLookup) {
  return lookupColor(colorLookup, item.supplier_id, item.supplier_name);
}

function makeStepTexture(item, color) {
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;

  const textColor = relativeLuminance(color) > 0.62 ? '#10263F' : '#FFFFFF';
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, size, size);
  ctx.strokeStyle = textColor === '#FFFFFF' ? 'rgba(255,255,255,0.4)' : 'rgba(16,38,63,0.28)';
  ctx.lineWidth = 5;
  ctx.strokeRect(6, 6, size - 12, size - 12);

  const label = String(item.step_no);
  const numberFont = label.length >= 3 ? 52 : 68;
  ctx.fillStyle = textColor;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = `700 ${numberFont}px "Times New Roman", Georgia, "Songti SC", "SimSun", serif`;
  ctx.fillText(label, size / 2, label.length >= 3 ? 54 : 55);

  ctx.globalAlpha = 0.9;
  ctx.font = '600 21px "Microsoft YaHei", "PingFang SC", sans-serif';
  ctx.fillText(supplierShortName(item.supplier_name), size / 2, 104);
  ctx.globalAlpha = 1;

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.ClampToEdgeWrapping;
  texture.wrapT = THREE.ClampToEdgeWrapping;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  // 让正方形文字纹理在任意长宽比的顶面上保持比例，背景色延伸到整个顶面。
  const dx = Math.max(0.01, Number(item.length_cm) / 100);
  const dy = Math.max(0.01, Number(item.width_cm) / 100);
  const patch = Math.min(dx, dy) * 0.74;
  const repX = Math.min(1, patch / dx);
  const repY = Math.min(1, patch / dy);
  texture.repeat.set(repX, repY);
  texture.offset.set((1 - repX) / 2, (1 - repY) / 2);
  texture.needsUpdate = true;
  return texture;
}

function makeLabelSprite(text, { color = '#42566B', scaleX = 0.58, scaleY = 0.18, weight = 600 } = {}) {
  const canvas = document.createElement('canvas');
  canvas.width = 256;
  canvas.height = 80;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.font = `${weight} 50px "Times New Roman", "Microsoft YaHei", "PingFang SC", "SimSun", serif`;
  ctx.fillStyle = color;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, canvas.width / 2, canvas.height / 2 + 2);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  const material = new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(scaleX, scaleY, 1);
  return sprite;
}

function framePoints(x, W, H, door = false) {
  const pts = [
    [x, 0, 0], [x, W, 0],
    [x, W, 0], [x, W, H],
    [x, W, H], [x, 0, H],
    [x, 0, H], [x, 0, 0],
  ];
  if (door) {
    const yMid = W / 2;
    pts.push([x, yMid, 0.04], [x, yMid, H - 0.04]);
    [0.26, 0.41, 0.59, 0.74].forEach((f) => {
      pts.push([x, W * f, 0.1], [x, W * f, H - 0.11]);
    });
    pts.push([x, 0.035, H * 0.5], [x, W - 0.035, H * 0.5]);
  }
  return pts.flat();
}

function ViewToolbar({ activeView, onSetView }) {
  return (
    <div className="three-toolbar">
      <div className="view-switch" role="group" aria-label="标准视角">
        {VIEW_BUTTONS.map((button) => (
          <button
            key={button.key}
            type="button"
            className={`view-btn ${activeView === (button.key === 'reset' ? 'iso' : button.key) && button.key !== 'reset' ? 'active' : ''}`}
            onClick={() => onSetView(button.key === 'reset' ? 'iso' : button.key)}
          >
            {button.label}
          </button>
        ))}
      </div>
      <span className="view-hint">左键拖拽旋转 · 滚轮缩放 · 右键拖拽平移 · 点击箱体选中</span>
    </div>
  );
}

/**
 * Three.js 3D 装柜视图。
 * 世界坐标：X 从柜尾(0)到柜门(L)，Y 为柜宽(0→W)，Z 为高度(0→H)，单位米（后端数据为 cm，除以 100）。
 */
export default function ThreeViewer({
  container,
  items,
  colorLookup,
  currentStep,
  selectedStep,
  onSelectStep,
  playing,
  speed,
  onTogglePlay,
  onPrev,
  onNext,
  onReset,
  onShowAll,
  onSpeedChange,
  onScrub,
}) {
  const mountRef = useRef(null);
  const apiRef = useRef(null);
  const currentStepRef = useRef(currentStep);
  const selectedStepRef = useRef(selectedStep);
  const onSelectRef = useRef(onSelectStep);
  const [activeView, setActiveView] = useState('iso');
  const [renderError, setRenderError] = useState('');

  currentStepRef.current = currentStep;
  selectedStepRef.current = selectedStep;
  onSelectRef.current = onSelectStep;

  const minStep = items.length ? items[0].step_no : 0;
  const maxStep = items.length ? items[items.length - 1].step_no : 0;
  const visibleCount = useMemo(() => items.filter((item) => item.step_no <= currentStep).length, [items, currentStep]);
  const readoutStep = selectedStep ?? (items.length && currentStep >= minStep && currentStep <= maxStep ? currentStep : null);
  const sliderMin = items.length ? Math.max(0, minStep - 1) : 0;
  const sliderMax = items.length ? Math.max(maxStep, sliderMin + 1) : 1;
  const sliderValue = Math.min(Math.max(currentStep, sliderMin), sliderMax);

  const dims = useMemo(
    () => ({
      L: Math.max(0.1, Number(container.inner_length_cm) / 100),
      W: Math.max(0.1, Number(container.inner_width_cm) / 100),
      H: Math.max(0.1, Number(container.inner_height_cm) / 100),
    }),
    [container.inner_length_cm, container.inner_width_cm, container.inner_height_cm],
  );

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return undefined;
    const { L, W, H } = dims;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    } catch {
      setRenderError('当前浏览器无法初始化 WebGL。请使用较新版本的 Chrome / Edge，或开启硬件加速后重试。');
      return undefined;
    }
    setRenderError('');

    const rect = mount.getBoundingClientRect();
    const initWidth = Math.max(320, Math.round(rect.width || mount.clientWidth || 800));
    const initHeight = Math.max(260, Math.round(rect.height || mount.clientHeight || 480));
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(initWidth, initHeight, false);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.setClearColor(0x000000, 0);
    renderer.domElement.style.display = 'block';
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    renderer.domElement.setAttribute('aria-label', '集装箱 3D 视图，拖拽旋转，滚轮缩放，右键平移，点击箱体选中');
    mount.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(40, initWidth / initHeight, 0.05, 500);
    camera.up.set(0, 0, 1);
    camera.position.set(L * 1.8, -W * 3.0, H * 2.5 + 3);
    camera.lookAt(L / 2, W / 2, H * 0.36);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.085;
    controls.rotateSpeed = 0.85;
    controls.zoomSpeed = 0.95;
    controls.panSpeed = 0.85;
    controls.screenSpacePanning = false;
    controls.minPolarAngle = 0.012;
    controls.maxPolarAngle = Math.PI / 2 - 0.012;
    controls.minDistance = Math.max(0.8, Math.min(L, W, H) * 0.35);
    controls.maxDistance = Math.max(40, Math.sqrt(L * L + W * W + H * H) * 4.5);

    // 柔和、明亮的灯光
    const hemi = new THREE.HemisphereLight(0xffffff, 0xd0dbe7, 1.25);
    scene.add(hemi);
    const key = new THREE.DirectionalLight(0xfff4e2, 1.9);
    key.position.set(L * 0.25, -W * 1.4, H * 3.0 + 5);
    key.target.position.set(L / 2, W / 2, 0);
    scene.add(key);
    scene.add(key.target);
    const fill = new THREE.DirectionalLight(0xdbe8fb, 0.8);
    fill.position.set(L * 1.25, W * 2.3, H * 1.6 + 3);
    fill.target.position.set(L / 2, W / 2, 0);
    scene.add(fill);
    scene.add(fill.target);

    // 底座与柜内地板
    const baseMat = new THREE.MeshStandardMaterial({ color: 0xe8e2d4, roughness: 1, metalness: 0 });
    const baseMesh = new THREE.Mesh(new THREE.PlaneGeometry(L + 0.9, W + 0.9), baseMat);
    baseMesh.position.set(L / 2, W / 2, -0.02);
    baseMesh.renderOrder = -5;
    scene.add(baseMesh);

    const floorMat = new THREE.MeshStandardMaterial({ color: 0xf9f5ec, roughness: 1, metalness: 0 });
    const floorMesh = new THREE.Mesh(new THREE.PlaneGeometry(L, W), floorMat);
    floorMesh.position.set(L / 2, W / 2, 0);
    floorMesh.renderOrder = -4;
    scene.add(floorMesh);

    // 地面网格
    const gridPoints = [];
    for (let x = 0; x <= L + 1e-6; x += 1) {
      gridPoints.push(x, 0, 0.004, x, W, 0.004);
    }
    gridPoints.push(0, W / 2, 0.004, L, W / 2, 0.004);
    gridPoints.push(0, 0, 0.004, L, 0, 0.004);
    gridPoints.push(0, W, 0.004, L, W, 0.004);
    const gridGeo = new THREE.BufferGeometry();
    gridGeo.setAttribute('position', new THREE.Float32BufferAttribute(gridPoints, 3));
    const grid = new THREE.LineSegments(
      gridGeo,
      new THREE.LineBasicMaterial({ color: 0xc9d2dd, transparent: true, opacity: 0.8, depthWrite: false }),
    );
    grid.renderOrder = -3;
    scene.add(grid);

    // 半透明侧壁 / 柜尾 / 顶面
    const wallMat = new THREE.MeshBasicMaterial({
      color: 0xd4e2f1,
      transparent: true,
      opacity: 0.075,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const ceilingMat = new THREE.MeshBasicMaterial({
      color: 0xdce7f3,
      transparent: true,
      opacity: 0.035,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const wallLeft = new THREE.Mesh(new THREE.PlaneGeometry(L, H), wallMat);
    wallLeft.rotation.x = Math.PI / 2;
    wallLeft.position.set(L / 2, 0, H / 2);
    wallLeft.renderOrder = -2;
    scene.add(wallLeft);

    const wallRight = new THREE.Mesh(new THREE.PlaneGeometry(L, H), wallMat);
    wallRight.rotation.x = Math.PI / 2;
    wallRight.position.set(L / 2, W, H / 2);
    wallRight.renderOrder = -2;
    scene.add(wallRight);

    const wallBack = new THREE.Mesh(new THREE.PlaneGeometry(W, H), wallMat);
    wallBack.rotation.y = Math.PI / 2;
    wallBack.position.set(0, W / 2, H / 2);
    wallBack.renderOrder = -2;
    scene.add(wallBack);

    const ceiling = new THREE.Mesh(new THREE.PlaneGeometry(L, W), ceilingMat);
    ceiling.position.set(L / 2, W / 2, H);
    ceiling.renderOrder = -2;
    scene.add(ceiling);

    // 外框线
    const shellGeo = new THREE.BoxGeometry(L, W, H);
    const shellEdgesGeo = new THREE.EdgesGeometry(shellGeo);
    shellGeo.dispose();
    const shellEdges = new THREE.LineSegments(
      shellEdgesGeo,
      new THREE.LineBasicMaterial({ color: 0x708397, transparent: true, opacity: 0.6 }),
    );
    shellEdges.position.set(L / 2, W / 2, H / 2);
    scene.add(shellEdges);

    // 柜尾（深海军蓝）与柜门（铜色）轮廓
    const tailGeo = new THREE.BufferGeometry();
    tailGeo.setAttribute('position', new THREE.Float32BufferAttribute(framePoints(-0.012, W, H, false), 3));
    scene.add(
      new THREE.LineSegments(
        tailGeo,
        new THREE.LineBasicMaterial({ color: 0x122a44, transparent: true, opacity: 0.85, depthWrite: false }),
      ),
    );
    const doorGeo = new THREE.BufferGeometry();
    doorGeo.setAttribute('position', new THREE.Float32BufferAttribute(framePoints(L + 0.012, W, H, true), 3));
    scene.add(
      new THREE.LineSegments(
        doorGeo,
        new THREE.LineBasicMaterial({ color: 0xa46b2a, transparent: true, opacity: 0.98, depthWrite: false }),
      ),
    );

    // 刻度与柜尾/柜门文字（CanvasTexture Sprite）
    const tickPositions = [];
    for (let t = 0; t <= L + 1e-6; t += 2) tickPositions.push(t);
    if (tickPositions.length === 0) tickPositions.push(0);
    if (L - tickPositions[tickPositions.length - 1] > 0.35) tickPositions.push(L);
    tickPositions.forEach((t) => {
      const label = t === 0 ? '0' : `${Number(t.toFixed(2))}m`;
      const sprite = makeLabelSprite(label, { color: '#4f6277', scaleX: 0.52, scaleY: 0.16 });
      if (sprite) {
        sprite.position.set(Math.min(Math.max(t, 0.25), Math.max(0.25, L - 0.25)), -0.34, 0.03);
        scene.add(sprite);
      }
    });
    const tailLabel = makeLabelSprite('柜尾', { color: '#122A44', scaleX: 0.5, scaleY: 0.2, weight: 700 });
    if (tailLabel) {
      tailLabel.position.set(0.32, W + 0.34, 0.1);
      scene.add(tailLabel);
    }
    const doorLabel = makeLabelSprite('柜门', { color: '#A46B2A', scaleX: 0.5, scaleY: 0.2, weight: 700 });
    if (doorLabel) {
      doorLabel.position.set(Math.max(0.4, L - 0.32), W + 0.34, 0.1);
      scene.add(doorLabel);
    }

    // 箱子
    const boxesRoot = new THREE.Group();
    scene.add(boxesRoot);
    const records = [];
    const meshes = [];
    const meshRecord = new Map();
    const sideMats = new Map();
    const edgeMats = new Map();

    const getSideMat = (color) => {
      if (!sideMats.has(color)) {
        sideMats.set(
          color,
          new THREE.MeshStandardMaterial({
            color: new THREE.Color(mixHex(color, '#FFFFFF', 0.42)),
            roughness: 0.7,
            metalness: 0.02,
          }),
        );
      }
      return sideMats.get(color);
    };
    const getEdgeMat = (color) => {
      if (!edgeMats.has(color)) {
        edgeMats.set(
          color,
          new THREE.LineBasicMaterial({
            color: new THREE.Color(mixHex(color, '#122A44', 0.25)),
            transparent: true,
            opacity: 0.85,
          }),
        );
      }
      return edgeMats.get(color);
    };

    items.forEach((item) => {
      const dx = Math.max(0.01, Number(item.length_cm) / 100);
      const dy = Math.max(0.01, Number(item.width_cm) / 100);
      const dz = Math.max(0.01, Number(item.height_cm) / 100);
      const cx = (Number(item.x_cm) + Number(item.length_cm) / 2) / 100;
      const cy = (Number(item.y_cm) + Number(item.width_cm) / 2) / 100;
      const cz = (Number(item.z_cm) + Number(item.height_cm) / 2) / 100;
      const color = resolveColor(item, colorLookup);
      const sideMat = getSideMat(color);
      const edgeMat = getEdgeMat(color);
      const topTexture = makeStepTexture(item, color);
      const topMat = new THREE.MeshStandardMaterial({
        map: topTexture,
        color: 0xffffff,
        roughness: 0.8,
        metalness: 0.0,
      });

      const geometry = new THREE.BoxGeometry(dx, dy, dz);
      const mesh = new THREE.Mesh(geometry, [sideMat, sideMat, sideMat, sideMat, topMat, sideMat]);
      mesh.position.set(cx, cy, cz);
      mesh.userData.stepNo = item.step_no;
      const edge = new THREE.LineSegments(new THREE.EdgesGeometry(geometry), edgeMat);
      edge.position.set(cx, cy, cz);
      edge.renderOrder = 1;

      const group = new THREE.Group();
      group.add(mesh);
      group.add(edge);
      boxesRoot.add(group);

      const record = {
        stepNo: item.step_no,
        group,
        mesh,
        topMat,
        center: new THREE.Vector3(cx, cy, cz),
        size: new THREE.Vector3(dx, dy, dz),
      };
      records.push(record);
      meshes.push(mesh);
      meshRecord.set(mesh, record);
    });

    // 高亮：半透明金色罩 + 铜色边框
    const highlightGeo = new THREE.BoxGeometry(1, 1, 1);
    const highlightMesh = new THREE.Mesh(
      highlightGeo,
      new THREE.MeshBasicMaterial({ color: 0xffc861, transparent: true, opacity: 0.22, depthWrite: false }),
    );
    highlightMesh.renderOrder = 6;
    const highlightEdges = new THREE.LineSegments(
      new THREE.EdgesGeometry(highlightGeo),
      new THREE.LineBasicMaterial({ color: 0xd27a12, transparent: true, opacity: 1 }),
    );
    highlightEdges.renderOrder = 7;
    const highlightRoot = new THREE.Group();
    highlightRoot.add(highlightMesh);
    highlightRoot.add(highlightEdges);
    highlightRoot.visible = false;
    scene.add(highlightRoot);

    const applyVisibility = (step) => {
      for (let i = 0; i < records.length; i += 1) {
        records[i].group.visible = records[i].stepNo <= step;
      }
    };

    const applyHighlight = (selected, current) => {
      const record = records.find((r) => r.stepNo === selected && r.stepNo <= current);
      if (!record) {
        highlightRoot.visible = false;
        return;
      }
      highlightRoot.visible = true;
      highlightRoot.position.copy(record.center);
      highlightRoot.scale.set(record.size.x * 1.018, record.size.y * 1.018, record.size.z * 1.018);
    };

    applyVisibility(currentStepRef.current);
    applyHighlight(selectedStepRef.current, currentStepRef.current);

    // 相机视角：根据相机 FOV 与当前宽高比计算合适距离，适配桌面与窄屏
    const fitDistance = (radius) => {
      const vFov = THREE.MathUtils.degToRad(camera.fov);
      const hFov = 2 * Math.atan(Math.tan(vFov / 2) * camera.aspect);
      const fov = Math.min(vFov, hFov);
      return Math.max(1.2, (radius / Math.sin(fov / 2)) * 1.06);
    };
    const views = {
      iso: {
        dir: new THREE.Vector3(1.15, -1.0, 0.86).normalize(),
        target: new THREE.Vector3(L / 2, W / 2, H * 0.36),
        radius: 0.5 * Math.sqrt(L * L + W * W + H * H) * 1.02,
      },
      top: {
        dir: new THREE.Vector3(0, -0.025, 1).normalize(),
        target: new THREE.Vector3(L / 2, W / 2, 0),
        radius: 0.5 * Math.sqrt(L * L + W * W) * 1.06,
      },
      tail: {
        dir: new THREE.Vector3(-1, -0.02, 0.22).normalize(),
        target: new THREE.Vector3(L / 2, W / 2, H * 0.42),
        radius: 0.5 * Math.sqrt(W * W + H * H) * 1.28,
      },
      door: {
        dir: new THREE.Vector3(1, 0.02, 0.24).normalize(),
        target: new THREE.Vector3(L / 2, W / 2, H * 0.42),
        radius: 0.5 * Math.sqrt(W * W + H * H) * 1.28,
      },
      side: {
        dir: new THREE.Vector3(0.0001, -1, 0.16).normalize(),
        target: new THREE.Vector3(L / 2, W / 2, H * 0.42),
        radius: 0.5 * Math.sqrt(L * L + H * H) * 1.06,
      },
    };
    let currentView = 'iso';
    let effectActive = true;

    const setView = (name, updateState = true) => {
      const view = views[name] || views.iso;
      const dist = fitDistance(view.radius);
      camera.position.copy(view.target).addScaledVector(view.dir, dist);
      controls.target.copy(view.target);
      controls.update();
      currentView = views[name] ? name : 'iso';
      if (updateState) setActiveView(views[name] ? name : 'iso');
    };

    setView('iso', true);

    const onControlsStart = () => {
      currentView = null;
      setActiveView(null);
    };
    controls.addEventListener('start', onControlsStart);

    // 点击选择（区分 OrbitControls 的拖拽与点击）
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let downPoint = null;
    const onPointerDown = (event) => {
      if (event.button === 0) downPoint = { x: event.clientX, y: event.clientY };
      else downPoint = null;
    };
    const onPointerUp = (event) => {
      if (!downPoint || event.button !== 0) {
        downPoint = null;
        return;
      }
      const moved = Math.hypot(event.clientX - downPoint.x, event.clientY - downPoint.y);
      downPoint = null;
      if (moved > 5) return;
      const box = renderer.domElement.getBoundingClientRect();
      if (!box.width || !box.height) return;
      pointer.x = ((event.clientX - box.left) / box.width) * 2 - 1;
      pointer.y = -((event.clientY - box.top) / box.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hits = raycaster.intersectObjects(meshes, false);
      for (let i = 0; i < hits.length; i += 1) {
        const rec = meshRecord.get(hits[i].object);
        if (rec && rec.stepNo <= currentStepRef.current) {
          onSelectRef.current?.(rec.stepNo);
          break;
        }
      }
    };
    renderer.domElement.addEventListener('pointerdown', onPointerDown);
    renderer.domElement.addEventListener('pointerup', onPointerUp);

    // 自适应尺寸
    const resize = () => {
      if (!effectActive) return;
      const width = mount.clientWidth;
      const height = mount.clientHeight;
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (currentView) setView(currentView, false);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(mount);
    resize();

    let rafId = 0;
    const animate = () => {
      rafId = window.requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    apiRef.current = {
      setView: (name) => setView(name === 'reset' ? 'iso' : name, true),
      applyState: (current, selected) => {
        applyVisibility(current);
        applyHighlight(selected, current);
      },
    };

    return () => {
      effectActive = false;
      apiRef.current = null;
      window.cancelAnimationFrame(rafId);
      ro.disconnect();
      controls.removeEventListener('start', onControlsStart);
      renderer.domElement.removeEventListener('pointerdown', onPointerDown);
      renderer.domElement.removeEventListener('pointerup', onPointerUp);
      controls.dispose();
      scene.traverse((obj) => {
        if (obj.geometry) obj.geometry.dispose();
        const materials = Array.isArray(obj.material) ? obj.material : obj.material ? [obj.material] : [];
        materials.forEach((mat) => {
          if (mat.map) mat.map.dispose();
          mat.dispose();
        });
      });
      renderer.renderLists?.dispose?.();
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
    };
  }, [container.container_no, dims.L, dims.W, dims.H, items, colorLookup]);

  useEffect(() => {
    apiRef.current?.applyState(currentStep, selectedStep);
  }, [currentStep, selectedStep, items]);

  const hasItems = items.length > 0;
  const baseStepForMove = selectedStep ?? currentStep;
  const canPrev = hasItems && baseStepForMove > sliderMin;
  const canNext = hasItems && baseStepForMove < maxStep;

  return (
    <div className="three-viewer">
      <ViewToolbar activeView={activeView} onSetView={(name) => apiRef.current?.setView(name)} />

      <div className="three-canvas-wrap">
        <div className="three-mount" ref={mountRef} />
        <div className="three-hud three-hud-left">
          <span className="badge badge-neutral">
            {container.container_no} · {container.code}
          </span>
          <span className="hud-text">
            内尺寸 {Number(container.inner_length_cm) / 100} × {Number(container.inner_width_cm) / 100} ×{' '}
            {Number(container.inner_height_cm) / 100} m
          </span>
        </div>
        <div className="three-hud three-hud-right">
          <span className="hud-text">
            显示 {visibleCount} / {items.length} 箱
          </span>
          <span className="hud-divider" />
          <span className="hud-text">高亮：{selectedStep != null ? `第 ${selectedStep} 步` : '无'}</span>
        </div>
        {renderError ? (
          <div className="three-overlay-message three-webgl-error" role="alert">
            <Icon name="alert" size={22} />
            <span>{renderError}</span>
          </div>
        ) : null}
        {!renderError && !hasItems ? (
          <div className="three-overlay-message">
            <Icon name="box" size={22} />
            <span>该柜没有已装入的箱体，无法播放装柜顺序。</span>
          </div>
        ) : null}
        <div className="three-legend-hint">
          <span className="legend-gold" aria-hidden="true" /> 金色描边/罩层 = 当前高亮箱体
        </div>
      </div>

      <div className="playback-bar">
        <div className="playback-buttons">
          <button type="button" className="btn btn-primary btn-sm" onClick={onTogglePlay} disabled={!hasItems}>
            <Icon name={playing ? 'pause' : 'play'} size={15} />
            {playing ? '暂停' : '播放'}
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onPrev} disabled={!canPrev}>
            <Icon name="prev" size={15} />
            上一步
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onNext} disabled={!canNext}>
            下一步
            <Icon name="next" size={15} />
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onReset} disabled={!hasItems}>
            <Icon name="reset" size={15} />
            重置
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onShowAll} disabled={!hasItems}>
            <Icon name="eye" size={15} />
            显示全部
          </button>
        </div>
        <div className="scrubber">
          <input
            type="range"
            min={sliderMin}
            max={sliderMax}
            step="1"
            value={sliderValue}
            onChange={(event) => onScrub?.(Number(event.target.value))}
            disabled={!hasItems}
            aria-label="装柜步骤进度"
          />
          <span className="step-readout">
            步骤 <strong>{readoutStep != null ? `#${readoutStep}` : '—'}</strong> / 共 {items.length} 箱
            <span className="readout-sub">
              （本柜第 {readoutStep != null ? Math.max(1, readoutStep - minStep + 1) : 0} 箱，显示 {visibleCount} 箱）
            </span>
          </span>
        </div>
        <label className="speed-select">
          <span>速度</span>
          <select
            className="select select-sm"
            value={speed}
            onChange={(event) => onSpeedChange?.(Number(event.target.value))}
            aria-label="播放速度"
          >
            {SPEED_OPTIONS.map((value) => (
              <option key={value} value={value}>
                {value}x
              </option>
            ))}
          </select>
        </label>
      </div>
    </div>
  );
}
