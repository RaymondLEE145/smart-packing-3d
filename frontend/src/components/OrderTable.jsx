import { useMemo, useState } from 'react';
import { lookupColor } from '../constants.js';
import { Icon } from './Icons.jsx';

function fmtCm(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '—';
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

function plainPosture(item) {
  switch (String(item?.rotation_code || '')) {
    case '0':
      return '正放';
    case '90':
      return '正放，水平转90°';
    case 'flip_l':
    case 'flip_hl':
      return '横着侧放';
    case 'flip_w':
    case 'flip_hw':
      return '竖着放';
    default:
      return item?.rotation_label || '按尺寸放';
  }
}

export default function OrderTable({ containers, items, containerNo, selectedStep, onSelectItem, colorLookup }) {
  const [scope, setScope] = useState('current');

  const sortedAll = useMemo(() => [...(items || [])].sort((a, b) => a.step_no - b.step_no), [items]);
  const currentCount = useMemo(
    () => sortedAll.filter((item) => item.container_no === containerNo).length,
    [sortedAll, containerNo],
  );
  const rows = scope === 'all' ? sortedAll : sortedAll.filter((item) => item.container_no === containerNo);
  const containerByNo = useMemo(() => {
    const map = {};
    (containers || []).forEach((container) => {
      map[container.container_no] = container;
    });
    return map;
  }, [containers]);

  return (
    <div className="order-panel">
      <div className="order-head">
        <div>
          <div className="mini-label">装柜顺序表</div>
          <p className="order-desc">
            步骤序号为<strong>全局 step_no</strong>（跨柜连续编号）；点击任意行可在 3D / 俯视图中联动选中并高亮该箱。当前显示{' '}
            <strong>{rows.length}</strong> 箱{scope === 'current' ? `（当前柜 ${containerNo || '—'}）` : '（全部柜）'}。
          </p>
        </div>
        <div className="segmented order-scope" role="group" aria-label="顺序表范围">
          <button
            type="button"
            className={scope === 'current' ? 'active' : ''}
            onClick={() => setScope('current')}
            aria-pressed={scope === 'current'}
          >
            当前柜 {containerNo || ''}（{currentCount}）
          </button>
          <button
            type="button"
            className={scope === 'all' ? 'active' : ''}
            onClick={() => setScope('all')}
            aria-pressed={scope === 'all'}
          >
            全部柜（{sortedAll.length}）
          </button>
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="order-empty">
          <Icon name="list" size={20} />
          <span>当前范围内没有已装入的箱体。</span>
        </div>
      ) : (
        <div className="table-scroll order-table-wrap">
          <table className="data-table order-table">
            <thead>
              <tr>
                <th>步骤序号</th>
                <th>层</th>
                <th>产品 / 供应商</th>
                <th>位置 x / y / z（cm）</th>
                <th>旋转</th>
                <th>摆法</th>
                <th>堆码</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => {
                const color = lookupColor(colorLookup, item.supplier_id, item.supplier_name);
                const selected = item.step_no === selectedStep;
                const container = containerByNo[item.container_no];
                return (
                  <tr
                    key={item.id ?? `${item.container_no}-${item.step_no}`}
                    className={`order-row ${selected ? 'is-selected' : ''}`.trim()}
                    onClick={() => onSelectItem?.(item)}
                    tabIndex={0}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault();
                        onSelectItem?.(item);
                      }
                    }}
                    aria-selected={selected}
                  >
                    <td>
                      <div className="order-step">
                        <span className="step-no">#{item.step_no}</span>
                        {scope === 'all' || item.container_no !== containerNo ? (
                          <span className="badge badge-neutral">
                            {item.container_no} · {container?.code || ''}
                          </span>
                        ) : null}
                      </div>
                      <div className="sub">本柜第 {item.local_step_no ?? '—'} 箱</div>
                    </td>
                    <td>
                      <span className="layer-tag">第 {item.layer_no ?? '—'} 层</span>
                    </td>
                    <td>
                      <div className="order-product">
                        <span className="supplier-dot" style={{ backgroundColor: color }} />
                        <div>
                          <strong>{item.product_name || '未命名产品'}</strong>
                          <span>
                            {item.supplier_name || '—'}
                            {item.item_no ? ` · ${item.item_no}` : ''}
                            {item.carton_no ? ` · 箱号 ${item.carton_no}` : ''}
                          </span>
                        </div>
                      </div>
                    </td>
                    <td>
                      <div className="coord-stack">
                        <span>
                          <em>x</em> {fmtCm(item.x_cm)}
                        </span>
                        <span>
                          <em>y</em> {fmtCm(item.y_cm)}
                        </span>
                        <span>
                          <em>z</em> {fmtCm(item.z_cm)}
                        </span>
                      </div>
                      <div className="sub">距柜尾 / 左侧 / 底面</div>
                    </td>
                    <td>
                      <span className="rotation-tag">{item.rotation_label || '—'}</span>
                    </td>
                    <td>
                      <span className="rotation-tag" title="详细的大白话朝向和逐箱装法，请下载装柜 Excel 查看“装柜顺序指令（大白话）”">
                        {plainPosture(item)}
                      </span>
                      <div className="sub">
                        支撑 {item.layer_no > 1 ? `${Math.round(Number(item.support_ratio || 0) * 100)}%` : '柜底'}
                        {' · '}上方共 {item.boxes_above || 0} 箱（含高层）
                      </div>
                    </td>
                    <td>
                      <div className="stack-cell">
                        {item.stackable ? (
                          <span className="badge badge-soft">可堆叠</span>
                        ) : (
                          <span className="badge badge-neutral">不可堆叠</span>
                        )}
                        {item.stack_confirm ? (
                          <span className="badge badge-warn" title={item.stack_note || '需要确认堆码强度'}>
                            <Icon name="alert" size={12} />
                            需确认堆码强度
                          </span>
                        ) : null}
                      </div>
                      {item.stack_confirm && item.stack_note ? <div className="stack-note">{item.stack_note}</div> : null}
                    </td>
                    <td className="order-notes">{item.notes || <span className="muted">—</span>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="order-foot">
        <span>
          <Icon name="info" size={14} />
          点击行后，3D 视图会显示到该步骤并高亮选中箱体；在 3D 中点击箱体也会选中对应行。
        </span>
      </div>
    </div>
  );
}
