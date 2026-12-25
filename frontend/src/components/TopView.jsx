import { useEffect, useMemo, useRef, useState } from 'react';
import { fmtCentimeter, lookupColor, mixHex } from '../constants.js';
import { Icon } from './Icons.jsx';
import { EmptyState } from './ui.jsx';

/**
 * 分层俯视图：纯 SVG 实现。
 * 坐标：X 从柜尾→柜门（向右），Y 从左侧→右侧（图中从上到下），单位保持 cm 语义。
 */
export default function TopView({ container, items, selectedStep, onSelectStep, colorLookup }) {
  const wrapRef = useRef(null);
  const [layerNo, setLayerNo] = useState(null);
  const [hover, setHover] = useState(null);

  const layers = useMemo(() => {
    const nums = new Set();
    items.forEach((item) => {
      const n = Number(item.layer_no);
      if (Number.isFinite(n)) nums.add(n);
    });
    return Array.from(nums).sort((a, b) => a - b);
  }, [items]);

  useEffect(() => {
    setHover(null);
    setLayerNo((prev) => (prev != null && layers.includes(prev) ? prev : layers[0] ?? null));
  }, [layers]);

  // 在 3D/顺序表/播放中选中某一步时，自动切到它所在的层
  useEffect(() => {
    if (selectedStep == null) return;
    const item = items.find((candidate) => candidate.step_no === selectedStep);
    if (item) setLayerNo(Number(item.layer_no));
  }, [selectedStep, items]);

  const activeLayer = layerNo != null && layers.includes(layerNo) ? layerNo : layers[0] ?? null;
  const layerItems = useMemo(
    () =>
      (activeLayer == null ? [] : items.filter((item) => Number(item.layer_no) === activeLayer)).sort(
        (a, b) => a.step_no - b.step_no,
      ),
    [items, activeLayer],
  );

  const legendItems = useMemo(() => {
    const map = new Map();
    layerItems.forEach((item) => {
      const key = item.supplier_id ?? item.supplier_name ?? 'unknown';
      if (!map.has(key)) {
        map.set(key, {
          key,
          name: item.supplier_name || '未知供应商',
          color: lookupColor(colorLookup, item.supplier_id, item.supplier_name),
          count: 0,
        });
      }
      map.get(key).count += 1;
    });
    return Array.from(map.values());
  }, [layerItems, colorLookup]);

  if (!items.length) {
    return (
      <div className="topview">
        <EmptyState icon="layers" title="该柜没有已装入的箱体">
          没有可绘制的俯视层。
        </EmptyState>
      </div>
    );
  }

  const L = Math.max(1, Number(container.inner_length_cm) || 1);
  const W = Math.max(1, Number(container.inner_width_cm) || 1);
  const drawW = 1000;
  const drawH = Math.max(130, (drawW * W) / L);
  const margin = { left: 56, top: 34, right: 24, bottom: 40 };
  const svgW = margin.left + drawW + margin.right;
  const svgH = margin.top + drawH + margin.bottom;
  const sx = drawW / L;
  const sy = drawH / W;
  const px = (x) => margin.left + x * sx;
  const py = (y) => margin.top + y * sy;

  // X 轴刻度
  const xStep = L > 900 ? 200 : L > 450 ? 100 : 50;
  const xTicks = [];
  for (let x = 0; x <= L + 1e-6; x += xStep) xTicks.push(Math.min(x, L));
  if (!xTicks.length || L - xTicks[xTicks.length - 1] > xStep * 0.35) xTicks.push(L);
  else xTicks[xTicks.length - 1] = L;

  // Y 轴刻度
  const yStep = W > 260 ? 100 : 50;
  const yTicks = [];
  for (let y = 0; y <= W + 1e-6; y += yStep) yTicks.push(Math.min(y, W));
  if (!yTicks.length || W - yTicks[yTicks.length - 1] > yStep * 0.35) yTicks.push(W);
  else yTicks[yTicks.length - 1] = W;

  const clampX = (rawX) => Math.max(margin.left, Math.min(margin.left + drawW, rawX));
  const clampY = (rawY) => Math.max(margin.top, Math.min(margin.top + drawH, rawY));

  const handleHover = (event, item) => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const rect = wrap.getBoundingClientRect();
    setHover({ item, x: event.clientX - rect.left, y: event.clientY - rect.top });
  };

  const tooltipLeft = hover
    ? Math.max(8, Math.min(hover.x + 16, (wrapRef.current?.clientWidth || 800) - 300))
    : 0;

  return (
    <div className="topview">
      <div className="topview-head">
        <div>
          <div className="mini-label">分层俯视图</div>
          <p className="topview-desc">
            X 从柜尾（车头端，远离柜门）到柜门（向右），Y 从左侧到右侧（向下）；当前显示第 <strong>{activeLayer}</strong> 层共{' '}
            <strong>{layerItems.length}</strong> 箱。点击箱体可与 3D / 顺序表联动选中；俯视图按层显示全部箱体，不受 3D 播放进度限制。
          </p>
        </div>
        <div className="layer-picker" role="group" aria-label="选择层号">
          {layers.map((layer) => {
            const count = items.filter((item) => Number(item.layer_no) === layer).length;
            return (
              <button
                key={layer}
                type="button"
                className={`layer-chip ${activeLayer === layer ? 'active' : ''}`}
                onClick={() => {
                  setLayerNo(layer);
                  setHover(null);
                }}
              >
                第 {layer} 层
                <span>{count}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="topview-wrap" ref={wrapRef}>
        <div className="topview-scroll">
          <svg
            className="topview-svg"
            viewBox={`0 0 ${svgW} ${svgH}`}
            style={{ minWidth: Math.min(820, svgW) }}
            role="img"
            aria-label={`集装箱 ${container.container_no} 第 ${activeLayer} 层俯视图，共 ${layerItems.length} 箱`}
          >
            <defs>
              <pattern id="topview-hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="8" stroke="#D8CFBE" strokeWidth="1.2" />
              </pattern>
            </defs>

            {/* 标题 / 车头（柜尾）与柜门标记 */}
            <text x={margin.left} y={margin.top - 12} className="tv-axis-tag tv-tail-tag">
              车头侧 · 柜尾
            </text>
            <text x={margin.left + drawW} y={margin.top - 12} textAnchor="end" className="tv-axis-tag tv-door-tag">
              柜门（车尾）
            </text>
            <text x={margin.left + drawW / 2} y={margin.top - 12} textAnchor="middle" className="tv-axis-title">
              距柜尾（车头端）X（cm）→ 柜门
            </text>
            <text
              x={15}
              y={margin.top + drawH / 2}
              textAnchor="middle"
              className="tv-axis-title"
              transform={`rotate(-90 15 ${margin.top + drawH / 2})`}
            >
              距左侧 Y（cm）
            </text>

            {/* 柜体底板 */}
            <rect
              x={margin.left}
              y={margin.top}
              width={drawW}
              height={drawH}
              fill="#F7F3EA"
              stroke="#C9BFAE"
              strokeWidth="1.4"
              rx="2"
            />

            {/* 网格与刻度 */}
            {xTicks.map((tick) => (
              <g key={`x-${tick}`}>
                <line
                  x1={px(tick)}
                  y1={margin.top}
                  x2={px(tick)}
                  y2={margin.top + drawH}
                  stroke="#E3DCCF"
                  strokeWidth="1"
                  strokeDasharray={tick === 0 || tick === L ? undefined : '4 4'}
                />
                <line
                  x1={px(tick)}
                  y1={margin.top + drawH}
                  x2={px(tick)}
                  y2={margin.top + drawH + 6}
                  stroke="#8B8172"
                  strokeWidth="1.2"
                />
                <text x={px(tick)} y={margin.top + drawH + 22} textAnchor="middle" className="tv-tick-label">
                  {Number(tick.toFixed(2))}
                </text>
              </g>
            ))}
            {yTicks.map((tick) => (
              <g key={`y-${tick}`}>
                <line
                  x1={margin.left}
                  y1={py(tick)}
                  x2={margin.left + drawW}
                  y2={py(tick)}
                  stroke="#E3DCCF"
                  strokeWidth="1"
                  strokeDasharray={tick === 0 || tick === W ? undefined : '4 4'}
                />
                <line
                  x1={margin.left - 6}
                  y1={py(tick)}
                  x2={margin.left}
                  y2={py(tick)}
                  stroke="#8B8172"
                  strokeWidth="1.2"
                />
                <text x={margin.left - 10} y={py(tick) + 4} textAnchor="end" className="tv-tick-label">
                  {Number(tick.toFixed(2))}
                </text>
              </g>
            ))}

            {/* 柜尾（海军蓝）/ 柜门（铜色）加强边 */}
            <line x1={margin.left} y1={margin.top} x2={margin.left} y2={margin.top + drawH} stroke="#122A44" strokeWidth="4" />
            <line
              x1={margin.left + drawW}
              y1={margin.top}
              x2={margin.left + drawW}
              y2={margin.top + drawH}
              stroke="#A46B2A"
              strokeWidth="4"
            />
            <line
              x1={margin.left + drawW - 14}
              y1={margin.top}
              x2={margin.left + drawW - 14}
              y2={margin.top + drawH}
              stroke="#A46B2A"
              strokeWidth="1.8"
              strokeDasharray="12 7"
              opacity="0.55"
            />

            {/* 本层箱子 */}
            {layerItems.map((item) => {
              const color = lookupColor(colorLookup, item.supplier_id, item.supplier_name);
              const x = clampX(px(Number(item.x_cm) || 0));
              const y = clampY(py(Number(item.y_cm) || 0));
              const w = Math.max(2, (Number(item.length_cm) || 0) * sx);
              const h = Math.max(2, (Number(item.width_cm) || 0) * sy);
              const selected = item.step_no === selectedStep;
              const minSide = Math.min(w, h);
              const fontSize = Math.max(8.5, Math.min(15, minSide * 0.5));
              return (
                <g
                  key={item.id ?? `${item.step_no}-${item.carton_index}`}
                  className={`tv-box ${selected ? 'is-selected' : ''}`}
                  onClick={() => onSelectStep?.(item.step_no)}
                  onMouseEnter={(event) => handleHover(event, item)}
                  onMouseMove={(event) => handleHover(event, item)}
                  onMouseLeave={() => setHover(null)}
                  role="button"
                  tabIndex={0}
                  aria-label={`第 ${item.step_no} 步，${item.product_name || '货箱'}，${item.supplier_name || ''}`}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectStep?.(item.step_no);
                    }
                  }}
                >
                  <rect
                    x={x}
                    y={y}
                    width={w}
                    height={h}
                    rx="2"
                    fill={mixHex(color, '#FFFFFF', selected ? 0.28 : 0.5)}
                    stroke={selected ? '#C2740E' : color}
                    strokeWidth={selected ? 3.2 : 1.2}
                  />
                  {selected ? (
                    <rect
                      x={x - 3}
                      y={y - 3}
                      width={w + 6}
                      height={h + 6}
                      rx="4"
                      fill="none"
                      stroke="#E9A23B"
                      strokeWidth="1.2"
                      opacity="0.8"
                    />
                  ) : null}
                  <text
                    x={x + w / 2}
                    y={y + h / 2}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fontSize={fontSize}
                    fontWeight="700"
                    fill="#122A44"
                    style={{ pointerEvents: 'none', fontFamily: '"Times New Roman", "Songti SC", "SimSun", serif' }}
                  >
                    {item.step_no}
                  </text>
                  <title>{`第 ${item.step_no} 步 · ${item.product_name || '货箱'} · ${item.supplier_name || ''}`}</title>
                </g>
              );
            })}
          </svg>
        </div>

        {hover ? (
          <div
            className="topview-tooltip"
            style={{ left: `${tooltipLeft}px`, top: `${Math.max(4, hover.y + 16)}px` }}
            role="tooltip"
          >
            <div className="tv-tip-head">
              <span
                className="supplier-dot"
                style={{ backgroundColor: lookupColor(colorLookup, hover.item.supplier_id, hover.item.supplier_name) }}
              />
              <strong>{hover.item.product_name || '货箱'}</strong>
              <span className="badge badge-manual">第 {hover.item.step_no} 步</span>
            </div>
            <div className="tv-tip-grid">
              <span>供应商</span>
              <b>{hover.item.supplier_name || '—'}</b>
              <span>位置（距柜尾 / 左侧 / 底面）</span>
              <b>
                {fmtCentimeter(hover.item.x_cm)} / {fmtCentimeter(hover.item.y_cm)} / {fmtCentimeter(hover.item.z_cm)} cm
              </b>
              <span>放置尺寸（长 × 宽 × 高）</span>
              <b>
                {fmtCentimeter(hover.item.length_cm)} × {fmtCentimeter(hover.item.width_cm)} ×{' '}
                {fmtCentimeter(hover.item.height_cm)} cm
              </b>
              <span>旋转 / 层号</span>
              <b>
                {hover.item.rotation_label || '—'} · 第 {hover.item.layer_no} 层
              </b>
              {hover.item.stack_confirm ? (
                <>
                  <span>堆码</span>
                  <b className="tv-tip-warn">需确认堆码强度{hover.item.stack_note ? `：${hover.item.stack_note}` : ''}</b>
                </>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>

      <div className="topview-legend">
        {legendItems.map((item) => (
          <span key={item.key} className="legend-item">
            <span className="supplier-dot" style={{ backgroundColor: item.color }} />
            {item.name}
            <small>{item.count} 箱</small>
          </span>
        ))}
        <span className="legend-item legend-selected">
          <span className="tv-gold-swatch" />
          金色描边 = 当前选中
        </span>
        <span className="legend-note">
          <Icon name="info" size={13} /> 悬停查看完整信息，点击箱子联动高亮
        </span>
      </div>
    </div>
  );
}
