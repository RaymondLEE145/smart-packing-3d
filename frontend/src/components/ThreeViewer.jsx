import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { lookupColor, mixHex, relativeLuminance, supplierShortName } from '../constants.js';
import { Icon } from './Icons.jsx';

const VIEW_BUTTONS = [
  { key: 'iso', label: '等轴（车头侧）' },
  { key: 'top', label: '俯视' },
  { key: 'tail', label: '车头视' },
  { key: 'door', label: '柜门视' },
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

  // Big, plain step number on the top face. Supplier identity is carried by the box
  // colour + legend (the tiny supplier caption was unreadable on dense loads).
  // Viewed from the truck-head side (default iso / top / side), canvas +X is screen right.
  const label = String(item.step_no);
  const numberFont = label.length >= 3 ? 62 : 86;
  ctx.fillStyle = textColor;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = `700 ${numberFont}px "Times New Roman", Georgia, "Songti SC", "SimSun", serif`;
  ctx.fillText(label, size / 2, size / 2 + 3);

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.ClampToEdgeWrapping;
  texture.wrapT = THREE.ClampToEdgeWrapping;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  texture.anisotropy = 4;
  // 让正方形文字纹理在任意长宽比的顶面上保持比例，背景色延伸到整个顶面。
  const dx = Math.max(0.01, Number(item.length_cm) / 100);
  const dy = Math.max(0.01, Number(item.width_cm) / 100);
  const patch = Math.min(dx, dy) * 0.82;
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

/** A readable pill-shaped 3D sign (always faces the camera) for the truck-head and door ends. */
function makeSignSprite(lines, {
  bg = '#122A44', fg = '#FFFFFF', width = 512, height = 176, scaleX = 1.8, scaleY = 0.62, border = '#FFFFFF',
} = {}) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  const r = height * 0.24;
  const drawRound = (x, y, w, h, radius) => {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  };
  ctx.clearRect(0, 0, width, height);
  drawRound(4, 4, width - 8, height - 8, r);
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.lineWidth = 6;
  ctx.strokeStyle = border;
  ctx.globalAlpha = 0.9;
  ctx.stroke();
  ctx.globalAlpha = 1;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  const rows = lines.length >= 2
    ? [
        { text: lines[0], y: height * 0.37, font: `700 ${Math.round(height * 0.34)}px "Microsoft YaHei", "PingFang SC", "SimHei", sans-serif`, alpha: 1 },
        { text: lines[1], y: height * 0.73, font: `600 ${Math.round(height * 0.2)}px "Microsoft YaHei", "PingFang SC", "SimHei", sans-serif`, alpha: 0.88 },
      ]
    : [{ text: lines[0], y: height * 0.52, font: `700 ${Math.round(height * 0.4)}px "Microsoft YaHei", "PingFang SC", "SimHei", sans-serif`, alpha: 1 }];
  for (const row of rows) {
    ctx.globalAlpha = row.alpha;
    ctx.font = row.font;
    ctx.fillStyle = fg;
    const textWidth = ctx.measureText(row.text).width;
    const maxWidth = width - 44;
    if (textWidth > maxWidth) {
      const factor = maxWidth / textWidth;
      ctx.save();
      ctx.translate(width / 2, row.y);
      ctx.scale(factor, 1);
      ctx.fillText(row.text, 0, 0);
      ctx.restore();
    } else {
      ctx.fillText(row.text, width / 2, row.y);
    }
  }
  ctx.globalAlpha = 1;
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  const material = new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false, depthTest: false });
  const sprite = new THREE.Sprite(material);
  sprite.scale.set(scaleX, scaleY, 1);
  sprite.renderOrder = 30;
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

    // Scene bounds include the truck cab in front of X=0 and the doors at X=L.
    const sceneMinX = -3.55;
    const sceneMaxX = L + 0.45;
    // The truck cab is nearer the default camera and projects larger, so bias the framing
    // a little toward the cab to keep the whole rig (cab + container + door) on screen.
    const centerX = (sceneMinX + sceneMaxX) / 2 - 0.4;
    const spanX = sceneMaxX - sceneMinX;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.085;
    controls.rotateSpeed = 0.85;
    controls.zoomSpeed = 0.95;
    controls.panSpeed = 0.85;
    controls.screenSpacePanning = false;
    controls.minPolarAngle = 0.012;
    controls.maxPolarAngle = Math.PI / 2 - 0.012;
    controls.minDistance = Math.max(1.2, Math.min(L, W, H) * 0.35);
    controls.maxDistance = Math.max(48, Math.sqrt(spanX * spanX + (W + 3) * (W + 3) + (H + 3) * (H + 3)) * 4.5);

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

    // ------------------------------------------------------------------
    // Realistic context: road surface + trailer chassis + wheels + truck head (tractor)
    // Coordinate reminder: X=0 is the closed container head (truck cab side, farthest
    // from the doors); X=L is the door end (rear of the trailer).
    // ------------------------------------------------------------------
    const GROUND_Z = -0.72;
    const axleY = [-0.1, W + 0.1];
    const roadMat = new THREE.MeshStandardMaterial({ color: 0xe9e6df, roughness: 1, metalness: 0 });
    const road = new THREE.Mesh(new THREE.PlaneGeometry(L + 13, W + 8), roadMat);
    road.position.set((L - 1.3) / 2, W / 2, GROUND_Z - 0.012);
    road.renderOrder = -9;
    scene.add(road);

    const laneMat = new THREE.MeshStandardMaterial({ color: 0xdedad0, roughness: 1, metalness: 0 });
    const lane = new THREE.Mesh(new THREE.PlaneGeometry(L + 7.0, W + 2.5), laneMat);
    lane.position.set((L - 1.3) / 2, W / 2, GROUND_Z - 0.008);
    lane.renderOrder = -8;
    scene.add(lane);

    // soft contact shadow under the whole vehicle
    const shadowMat = new THREE.MeshBasicMaterial({ color: 0x1b2a3a, transparent: true, opacity: 0.085, depthWrite: false });
    const shadow = new THREE.Mesh(new THREE.PlaneGeometry(L + 4.4, W + 2.0), shadowMat);
    shadow.position.set((L - 2.2) / 2, W / 2, GROUND_Z - 0.004);
    shadow.renderOrder = -7;
    scene.add(shadow);

    // dashed lane markings outside the vehicle
    const dashMat = new THREE.MeshBasicMaterial({ color: 0xfbfaf6 });
    for (let dx = -4.4; dx < L + 1.0; dx += 1.25) {
      for (const sideY of [-1.05, W + 1.05]) {
        const dash = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.075, 0.012), dashMat);
        dash.position.set(dx, sideY, GROUND_Z + 0.002);
        scene.add(dash);
      }
    }

    // trailer flatbed frame under the container
    const chassisMat = new THREE.MeshStandardMaterial({ color: 0x283747, roughness: 0.56, metalness: 0.32 });
    const trailerFrame = new THREE.Mesh(new THREE.BoxGeometry(L + 0.16, W + 0.1, 0.16), chassisMat);
    trailerFrame.position.set(L / 2, W / 2, -0.1);
    scene.add(trailerFrame);
    const railMat = new THREE.MeshStandardMaterial({ color: 0xc4ccd4, roughness: 0.4, metalness: 0.5 });
    for (const sideY of [-0.055, W + 0.055]) {
      const guard = new THREE.Mesh(new THREE.BoxGeometry(L * 0.4, 0.035, 0.075), railMat);
      guard.position.set(L * 0.71, sideY, -0.34);
      scene.add(guard);
      const guard2 = new THREE.Mesh(new THREE.BoxGeometry(L * 0.17, 0.035, 0.075), railMat);
      guard2.position.set(L * 0.17, sideY, -0.34);
      scene.add(guard2);
    }
    const rearBar = new THREE.Mesh(new THREE.BoxGeometry(0.13, W + 0.05, 0.12), chassisMat);
    rearBar.position.set(L + 0.16, W / 2, -0.3);
    scene.add(rearBar);
    // mud flaps behind the rear trailer axle
    const flapMat = new THREE.MeshStandardMaterial({ color: 0x1c242d, roughness: 0.9, metalness: 0 });
    for (const sideY of [-0.13, W + 0.13]) {
      const flap = new THREE.Mesh(new THREE.BoxGeometry(0.035, 0.42, 0.46), flapMat);
      flap.position.set(L + 0.09, sideY, -0.34);
      scene.add(flap);
    }

    // wheels (cylinders with their axis along Y) and hubs
    const tireMat = new THREE.MeshStandardMaterial({ color: 0x20242a, roughness: 0.94, metalness: 0.02 });
    const hubMat = new THREE.MeshStandardMaterial({ color: 0xd8d2c5, roughness: 0.42, metalness: 0.5 });
    const wheelGeo = new THREE.CylinderGeometry(0.365, 0.365, 0.28, 28);
    const hubGeo = new THREE.CylinderGeometry(0.2, 0.2, 0.3, 20);
    const axleXs = [-2.18, -1.18, L * 0.7, L * 0.845, L * 0.97];
    for (const ax of axleXs) {
      for (const wy of axleY) {
        const tire = new THREE.Mesh(wheelGeo, tireMat);
        tire.position.set(ax, wy, GROUND_Z + 0.365);
        scene.add(tire);
        const hub = new THREE.Mesh(hubGeo, hubMat);
        hub.position.set(ax, wy, GROUND_Z + 0.365);
        scene.add(hub);
      }
    }
    // rear underrun & tail lamp bar (very end of the trailer, marking the door/rear end)
    const tailLampMat = new THREE.MeshStandardMaterial({ color: 0xb3432f, emissive: 0x3a0b06, emissiveIntensity: 0.4, roughness: 0.5 });
    for (const lampY of [0.06, W - 0.06]) {
      const lamp = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.3, 0.12), tailLampMat);
      lamp.position.set(L + 0.24, lampY, -0.3);
      scene.add(lamp);
    }

    // truck head (tractor): cab, hood, windscreen, grille, lights, mirrors and copper belt line
    const cabGroup = new THREE.Group();
    const cabBodyMat = new THREE.MeshStandardMaterial({ color: 0x1f3a5a, roughness: 0.5, metalness: 0.2 });
    const cabRoofMat = new THREE.MeshStandardMaterial({ color: 0x294c70, roughness: 0.55, metalness: 0.16 });
    const glassMat = new THREE.MeshStandardMaterial({ color: 0xb7d2e6, roughness: 0.16, metalness: 0.22 });
    const trimMat = new THREE.MeshStandardMaterial({ color: 0x18222d, roughness: 0.55, metalness: 0.3 });
    const copperMat = new THREE.MeshStandardMaterial({ color: 0xa46b2a, roughness: 0.46, metalness: 0.32 });
    const headlampMat = new THREE.MeshStandardMaterial({ color: 0xfff4cc, emissive: 0xffd887, emissiveIntensity: 0.7, roughness: 0.35 });
    const stackMat = new THREE.MeshStandardMaterial({ color: 0xb9c2ca, roughness: 0.3, metalness: 0.7 });
    const cabW = W * 0.86;
    const cy = W / 2;
    const addCabBox = (w, h, d, mat, x, y, z) => {
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
      mesh.position.set(x, y, z);
      cabGroup.add(mesh);
      return mesh;
    };
    // chassis of the tractor
    addCabBox(2.95, cabW * 0.78, 0.24, trimMat, -1.72, cy, -0.02);
    // sleeper (rear) + main cab + hood
    addCabBox(0.82, cabW * 0.98, 1.9, cabBodyMat, -0.98, cy, 1.05);
    addCabBox(1.5, cabW, 1.62, cabBodyMat, -2.02, cy, 0.9);
    addCabBox(0.72, cabW * 0.9, 0.98, cabBodyMat, -2.99, cy, 0.5);
    // roof deflector and sleeper roof
    addCabBox(1.2, cabW * 0.9, 0.24, cabRoofMat, -1.62, cy, 1.82);
    addCabBox(0.92, cabW * 0.94, 0.16, cabRoofMat, -0.98, cy, 2.08);
    // sun visor
    addCabBox(0.06, cabW * 0.78, 0.3, trimMat, -2.52, cy, 1.76);
    // windscreen on the front of the main cab + side windows and copper belt line
    addCabBox(0.05, cabW * 0.8, 0.58, glassMat, -2.78, cy, 1.38);
    for (const sideY of [cy - cabW / 2 - 0.012, cy + cabW / 2 + 0.012]) {
      addCabBox(0.82, 0.03, 0.46, glassMat, -2.18, sideY, 1.34);
      addCabBox(1.26, 0.03, 0.15, copperMat, -1.92, sideY, 0.75);
      addCabBox(0.62, 0.03, 0.13, copperMat, -0.98, sideY, 0.7);
      // side mirrors
      addCabBox(0.07, 0.08, 0.3, trimMat, -2.52, sideY + (sideY < cy ? -0.12 : 0.12), 1.46);
      addCabBox(0.1, 0.2, 0.36, trimMat, -2.57, sideY + (sideY < cy ? -0.18 : 0.18), 1.38);
    }
    // grille, front bumper, head lamps and cab marker lights
    addCabBox(0.04, cabW * 0.55, 0.36, trimMat, -3.36, cy, 0.58);
    addCabBox(0.17, cabW * 0.99, 0.2, trimMat, -3.37, cy, 0.16);
    addCabBox(0.05, 0.34, 0.15, headlampMat, -3.36, cy - cabW * 0.36, 0.56);
    addCabBox(0.05, 0.34, 0.15, headlampMat, -3.36, cy + cabW * 0.36, 0.56);
    for (const dy of [-cabW * 0.28, 0, cabW * 0.28]) {
      addCabBox(0.06, 0.12, 0.05, headlampMat, -2.7, cy + dy, 1.81);
    }
    // exhaust stack behind the cab
    const stack = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.055, 1.72, 12), stackMat);
    stack.position.set(-0.56, cy + cabW / 2 - 0.08, 1.38);
    cabGroup.add(stack);
    // fifth-wheel connection to the trailer
    addCabBox(0.56, 0.96, 0.13, trimMat, -0.36, cy, 0.0);
    scene.add(cabGroup);

    // container floor and a light 1m placement grid
    const floorMat = new THREE.MeshStandardMaterial({ color: 0xf4eee2, roughness: 1, metalness: 0 });
    const floorMesh = new THREE.Mesh(new THREE.PlaneGeometry(L, W), floorMat);
    floorMesh.position.set(L / 2, W / 2, 0);
    floorMesh.renderOrder = -4;
    scene.add(floorMesh);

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
      new THREE.LineBasicMaterial({ color: 0xbcc8d5, transparent: true, opacity: 0.72, depthWrite: false }),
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

    // Solid copper door frame + lock rods so the door end is unmistakable in every view.
    const doorFrameMat = new THREE.MeshStandardMaterial({ color: 0xa46b2a, roughness: 0.45, metalness: 0.35 });
    const doorGlassMat = new THREE.MeshStandardMaterial({
      color: 0xc9a577, transparent: true, opacity: 0.17, roughness: 0.7, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide,
    });
    const doorPanel = new THREE.Mesh(new THREE.PlaneGeometry(H - 0.1, W - 0.1), doorGlassMat);
    doorPanel.rotation.y = Math.PI / 2;
    doorPanel.position.set(L + 0.004, W / 2, H / 2);
    scene.add(doorPanel);
    const frameThickness = 0.075;
    for (const [fw, fh, fy, fz] of [
      [0.07, H, 0.03, H / 2], [0.07, H, W - 0.03, H / 2],
    ]) {
      const bar = new THREE.Mesh(new THREE.BoxGeometry(0.075, fw, fh), doorFrameMat);
      bar.position.set(L + 0.045, fy, fz);
      scene.add(bar);
    }
    for (const fz of [0.035, H - 0.035]) {
      const bar = new THREE.Mesh(new THREE.BoxGeometry(0.075, W, frameThickness), doorFrameMat);
      bar.position.set(L + 0.045, W / 2, fz);
      scene.add(bar);
    }
    for (const rodF of [0.26, 0.41, 0.59, 0.74]) {
      const rod = new THREE.Mesh(new THREE.BoxGeometry(0.065, 0.045, H - 0.16), doorFrameMat);
      rod.position.set(L + 0.075, W * rodF, H / 2);
      scene.add(rod);
    }
    const centerSeam = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.035, H - 0.12), chassisMat);
    centerSeam.position.set(L + 0.08, W / 2, H / 2);
    scene.add(centerSeam);
    // door handles
    for (const handleY of [W * 0.43, W * 0.57]) {
      const handle = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.25, 0.045), copperMat);
      handle.position.set(L + 0.12, handleY, H * 0.47);
      scene.add(handle);
    }

    // distance ticks along the left side of the trailer (float just above the road)
    const tickPositions = [];
    for (let t = 0; t <= L + 1e-6; t += 2) tickPositions.push(t);
    if (tickPositions.length === 0) tickPositions.push(0);
    if (L - tickPositions[tickPositions.length - 1] > 0.35) tickPositions.push(L);
    tickPositions.forEach((t) => {
      const label = t === 0 ? '0m' : `${Number(t.toFixed(2))}m`;
      const sprite = makeLabelSprite(label, { color: '#4f6277', scaleX: 0.54, scaleY: 0.17 });
      if (sprite) {
        sprite.position.set(Math.min(Math.max(t, 0.25), Math.max(0.25, L - 0.25)), -0.52, GROUND_Z + 0.1);
        scene.add(sprite);
      }
    });

    // clear 3D signs: truck-head end (X=0, far from doors) vs. container door end (X=L, rear of trailer)
    const headSign = makeSignSprite(['车头 / 柜头', 'X=0 · 远离柜门'], {
      bg: '#122A44', fg: '#FFFFFF', border: 'rgba(255,255,255,0.85)', scaleX: 1.95, scaleY: 0.66,
    });
    if (headSign) {
      headSign.position.set(-1.9, W / 2, 2.95);
      scene.add(headSign);
    }
    const doorSign = makeSignSprite(['柜门（车尾）', 'X=L · 装卸门'], {
      bg: '#A46B2A', fg: '#FFFFFF', border: 'rgba(255,255,255,0.9)', scaleX: 1.85, scaleY: 0.64,
    });
    if (doorSign) {
      doorSign.position.set(L + 0.12, W / 2, H + 0.56);
      scene.add(doorSign);
    }
    // small chevrons on the road reinforce which end is which
    for (let i = 0; i < 3; i += 1) {
      const chevron = makeLabelSprite('›', { color: '#A46B2A', scaleX: 0.3, scaleY: 0.3, weight: 700 });
      if (chevron) {
        chevron.position.set(L + 0.55 + i * 0.28, W / 2, GROUND_Z + 0.22);
        scene.add(chevron);
      }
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
      // A truck/container is a long horizontal object. On wide canvases, fit it by the
      // horizontal field of view so the truck head and door end stay large and legible
      // instead of being shrunk by the (much narrower) vertical FOV.
      const fov = camera.aspect > 1.35 ? hFov : Math.min(vFov, hFov);
      return Math.max(1.2, (radius / Math.sin(fov / 2)) * 1.06);
    };
    const views = {
      // Camera sits on the truck-head / left side so the truck cab is in front and step labels read upright.
      iso: {
        dir: new THREE.Vector3(-1.02, -1.22, 0.8).normalize(),
        target: new THREE.Vector3(centerX, W / 2, Math.max(1.0, H * 0.35)),
        radius: 0.5 * Math.sqrt(spanX * spanX + (W + 2.3) * (W + 2.3) + (H + 2.6) * (H + 2.6)) * 1.12,
      },
      top: {
        dir: new THREE.Vector3(0, -0.055, 1).normalize(),
        target: new THREE.Vector3(centerX, W / 2, 0),
        radius: 0.5 * Math.sqrt((spanX + 0.4) * (spanX + 0.4) + (W + 1.8) * (W + 1.8)) * 1.03,
      },
      tail: {
        // looking from in front of the truck toward the truck head
        dir: new THREE.Vector3(-1, 0.02, 0.25).normalize(),
        target: new THREE.Vector3(-1.5, W / 2, 1.12),
        radius: 2.35,
      },
      door: {
        // looking straight at the copper container doors (rear of the trailer)
        dir: new THREE.Vector3(1, 0.02, 0.28).normalize(),
        target: new THREE.Vector3(L - 0.1, W / 2, H * 0.46),
        radius: 0.5 * Math.sqrt(W * W + H * H) * 1.5,
      },
      side: {
        dir: new THREE.Vector3(0.0001, -1, 0.2).normalize(),
        target: new THREE.Vector3(centerX, W / 2, Math.max(1.0, H * 0.36)),
        radius: 0.5 * Math.sqrt(spanX * spanX + (H + 2.6) * (H + 2.6)) * 1.08,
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
        <div className="three-endstrip" aria-hidden="true">
          <span className="end-pill end-pill-head">◀ 车头 / 柜头 · 远离柜门（X=0）</span>
          <span className="end-pill end-pill-door">柜门 / 车尾（X={Number(dims.L).toFixed(2)}m）▶</span>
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
