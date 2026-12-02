<script setup>
import { computed, inject, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import { isFundCode, mergeHoldings, normalizeSectorText, parseHoldingsText, resolveSector } from '../utils/holdingsImport.js';
import FundFlowSpark from './FundFlowSpark.vue';
import FundFlowDrawer from './FundFlowDrawer.vue';
import RealProfitDrawer from './RealProfitDrawer.vue';

const PORTFOLIO_API = '/api/portfolio';
const IMPORT_PLACEHOLDER = '证券代码\t证券名称\t股票余额\t成本价\t现价\n600519\t贵州茅台\t100\t1500.00\t1680.00';

// 后端统一异常处理器把 detail 包成了 message，两者都兜一下
function readApiError(payload, fallback) {
  if (!payload || typeof payload !== 'object') return fallback;
  return payload.message || payload.detail || fallback;
}

const defaultTableData = [
  {
    id: 1,
    code: '603288',
    name: '海天味业',
    sector: '调味发酵品',
    costPrice: 54.948,
    quantity: 480,
    currentPrice: 40.34,
    totalCost: 26375.04,
    marketValue: 19363.2,
    profitAmount: -7011.84,
    profitRatio: '-26.59%',
    positionRatio: '15.67%',
    pb: 5.47,
    pe: 31.57,
    roe: '15.46%',
    avgPe: '-',
    eps: '-',
    eps3y: '-',
    g: '-',
    peg: '-',
    expectedReturn: '-',
  },
  {
    id: 2,
    code: '600298',
    name: '安琪酵母',
    sector: '调味发酵品',
    costPrice: 37.295,
    quantity: 200,
    currentPrice: 41.56,
    totalCost: 7459,
    marketValue: 8312,
    profitAmount: 853,
    profitRatio: '11.44%',
    positionRatio: '6.73%',
    pb: 3.07,
    pe: 23.92,
    roe: '9.90%',
    avgPe: '-',
    eps: '-',
    eps3y: '-',
    g: '-',
    peg: '-',
    expectedReturn: '-',
  },
  {
    id: 4,
    code: '002507',
    name: '涪陵榨菜',
    sector: '调味发酵品',
    costPrice: 18.595,
    quantity: 390,
    currentPrice: 12.46,
    totalCost: 7252.05,
    marketValue: 4859.4,
    profitAmount: -2392.65,
    profitRatio: '-32.99%',
    positionRatio: '3.93%',
    pb: 1.69,
    pe: 18.77,
    roe: '7.58%',
    avgPe: '-',
    eps: '-',
    eps3y: '-',
    g: '-',
    peg: '-',
    expectedReturn: '-',
  },
  {
    id: 7,
    code: '600929',
    name: '雪天盐业',
    sector: '化学原料',
    costPrice: 7.618,
    quantity: 200,
    currentPrice: 6.03,
    totalCost: 1523.6,
    marketValue: 1206,
    profitAmount: -317.6,
    profitRatio: '-20.85%',
    positionRatio: '0.98%',
    pb: 1.28,
    pe: '亏损',
    roe: '0.43%',
    avgPe: '-',
    eps: '-',
    eps3y: '-',
    g: '-',
    peg: '-',
    expectedReturn: '-',
  },
  {
    id: 10,
    code: '000423',
    name: '东阿阿胶',
    sector: '中药',
    costPrice: 44.982,
    quantity: 100,
    currentPrice: 57.5,
    totalCost: 4498.2,
    marketValue: 5750,
    profitAmount: 1251.8,
    profitRatio: '27.83%',
    positionRatio: '4.65%',
    pb: 3.06,
    pe: 18.14,
    roe: '12.14%',
    avgPe: '-',
    eps: '-',
    eps3y: '-',
    g: '-',
    peg: '-',
    expectedReturn: '-',
  },
];

const tableData = ref([...defaultTableData]);

const addDialogVisible = ref(false);
const editDialogVisible = ref(false);
const importDialogVisible = ref(false);
const importText = ref('');
const importPreview = ref(null);
const importMessage = ref('');
const importMode = ref('merge');
const editingRowId = ref(null);
const refreshingPrice = ref(false);
const refreshingFundamental = ref(false);
const syncingFundFlow = ref(false);
const fundSummary = ref({});
const drawerVisible = ref(false);
const drawerCode = ref('');
const drawerName = ref('');
const drawerValuation = ref(null);
const addingStock = ref(false);
const pieTipSector = ref({ visible: false, left: 0, top: 0, text: '' });
const pieTipStock = ref({ visible: false, left: 0, top: 0, text: '' });
// 浮窗宿主元素（Teleport 到 body，避免被卡片 / overflow 裁切）
const sectorTipRef = ref(null);
const stockTipRef = ref(null);
// 当前悬停的切片：只做「聚焦高亮」，绝不位移/缩放切片本身
const hoverSlice = ref(null);
let pieTipRaf = 0;

const PIE_TIP_GAP = 14;
const PIE_TIP_MARGIN = 8;

// 视口坐标定位：默认光标右下，右侧放不下翻到左侧，上下同理；四周 8px 安全边距
function placePieTip(clientX, clientY, tipW, tipH) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  // 元素尚未渲染/被隐藏时 offsetWidth 为 0，用兜底尺寸，避免按 0 宽计算导致定位到视口外
  const w = tipW > 0 ? tipW : 140;
  const h = tipH > 0 ? tipH : 26;

  let left = clientX + PIE_TIP_GAP;
  if (left + w > vw - PIE_TIP_MARGIN) {
    const flipped = clientX - PIE_TIP_GAP - w;
    left = flipped >= PIE_TIP_MARGIN ? flipped : vw - PIE_TIP_MARGIN - w;
  }
  left = Math.min(Math.max(left, PIE_TIP_MARGIN), Math.max(vw - PIE_TIP_MARGIN - w, PIE_TIP_MARGIN));

  let top = clientY + PIE_TIP_GAP;
  if (top + h > vh - PIE_TIP_MARGIN) {
    const flipped = clientY - PIE_TIP_GAP - h;
    top = flipped >= PIE_TIP_MARGIN ? flipped : vh - PIE_TIP_MARGIN - h;
  }
  top = Math.min(Math.max(top, PIE_TIP_MARGIN), Math.max(vh - PIE_TIP_MARGIN - h, PIE_TIP_MARGIN));

  return { left, top };
}

// 高亮类：当前切片保持原色，同图其余切片压到 0.35（不再用 brightness，避免灰片被提亮到接近白底）
function sliceClass(item, type) {
  const hovered = hoverSlice.value;
  if (!hovered || hovered.type !== type) return '';
  return hovered.label === item.label ? 'is-active' : 'is-dimmed';
}

// 是否当前悬停切片
function isSliceActive(item, type) {
  const hovered = hoverSlice.value;
  return !!hovered && hovered.type === type && hovered.label === item.label;
}

// 悬停时外半径 +5px（内半径/圆心/角度不变 → 侧边仍与邻片严格共线，零重叠零白缝）
const SLICE_POP_OUT = 5;

function sliceOuterRadius(item, type) {
  return PIE_OUTER_R + (isSliceActive(item, type) ? SLICE_POP_OUT : 0);
}

// 灰色「其他」切片悬停时加深为高对比深石板灰；其余切片维持本色
function sliceFill(item, type) {
  if (item.isOther && isSliceActive(item, type)) return OTHER_SLICE_HOVER_COLOR;
  return item.color;
}

const addForm = ref({ code: '', costPrice: 0, quantity: 0 });
const editForm = ref({
  id: 0,
  code: '',
  name: '',
  sector: '',
  costPrice: 0,
  quantity: 0,
  realizedProfit: 0,
  dividendAmount: 0,
  avgPe: '-',
  eps: '-',
  eps3y: '-',
});
// 分红除权成本试算

// 黄底行悬停说明
const riskTip = ref({ visible: false, x: 0, y: 0, name: '', reasons: [] });
let riskTipRowIndex = -1;

const redColumnsWhenProfitPositive = new Set(['code', 'name', 'sector', 'costPrice', 'quantity', 'currentPrice', 'totalCost', 'marketValue', 'positionRatio']);

const tableCellClassName = ({ row, column }) => {
  // ⑤ 盈亏额 / 盈亏% 按 A 股习惯：盈利红、亏损绿、零值中性（不再跟随「整行变红」的老样式）
  if (column.property === 'profitAmount' || column.property === 'profitRatio') {
    const profit = Number(row.profitAmount) || 0;
    if (profit > 0) return 'cell-up';
    if (profit < 0) return 'cell-down';
    return '';
  }
  if (row.profitAmount > 0 && redColumnsWhenProfitPositive.has(column.property)) {
    return 'profit-positive-cell';
  }
  return '';
};

// ---- 风险行（黄底）：3年EPS复合增速 < 10% 或 持有3年预期年化 <= 0 ----
const RISK_GROWTH_THRESHOLD = 10;
const RISK_TIP_WIDTH = 252;
const RISK_TIP_HEIGHT = 104;

// 显式判空：'-' / '' / null 一律返回 null，避免 Number('') === 0 把缺失值误判成「零增长」
function parsePercent(value) {
  if (value === null || value === undefined) return null;
  const text = String(value).replace('%', '').trim();
  if (!text || text.startsWith('-')) {
    // 纯占位符 '-'/'--' 视为缺失；'-5.20' 这类负数继续走数值解析
    if (!/\d/.test(text)) return null;
  }
  const num = Number(text);
  return Number.isFinite(num) ? num : null;
}

function evaluateRisk(row) {
  const growth = parsePercent(row?.g);
  const expected = parsePercent(row?.expectedReturn);
  const reasons = [];
  if (growth !== null && growth < RISK_GROWTH_THRESHOLD) {
    reasons.push({
      key: 'g',
      label: '3年EPS复合增速',
      value: `${growth.toFixed(2)}%`,
      rule: `告警线 < ${RISK_GROWTH_THRESHOLD}%`,
    });
  }
  if (expected !== null && expected <= 0) {
    reasons.push({
      key: 'er',
      label: '持有3年预期年化',
      value: `${expected.toFixed(2)}%`,
      rule: '告警线 ≤ 0%',
    });
  }
  return reasons.length ? { reasons } : null;
}

// ---- 两级排序：空仓（quantity<=0）永远沉底，组内再按当前列排序 ----
const sortState = ref({ prop: '', order: '' });
const TEXT_SORT_PROPS = new Set(['code', 'name', 'sector']);

function sortValueOf(row, prop) {
  if (prop === 'updatedAt') return row?.updatedAt ? new Date(row.updatedAt).getTime() : 0;
  if (TEXT_SORT_PROPS.has(prop)) return String(row?.[prop] ?? '');
  const num = Number(String(row?.[prop] ?? '').replace('%', '').trim());
  return Number.isFinite(num) ? num : 0;
}

const displayData = computed(() => {
  const rows = Array.isArray(tableData.value) ? tableData.value : [];
  const holding = rows.filter(row => Number(row.quantity) > 0);
  const empty = rows.filter(row => Number(row.quantity) <= 0);
  const { prop, order } = sortState.value;
  if (prop && order) {
    const dir = order === 'ascending' ? 1 : -1;
    const cmp = (a, b) => {
      const va = sortValueOf(a, prop);
      const vb = sortValueOf(b, prop);
      if (typeof va === 'string' || typeof vb === 'string') {
        return String(va).localeCompare(String(vb), 'zh-CN') * dir;
      }
      return (va - vb) * dir;
    };
    holding.sort(cmp);
    empty.sort(cmp);
  }
  return [...holding, ...empty];
});

function handleSortChange({ prop, order }) {
  sortState.value = { prop: prop || '', order: order || '' };
}

// 第一条空仓行的下标（displayData 内）——用于只给「首条」空仓行画分隔线
const firstEmptyIndex = computed(() => displayData.value.findIndex(row => Number(row.quantity) <= 0));

const tableRowClassName = ({ row, rowIndex }) => {
  const classes = [];
  const empty = isEmptyRow(row);
  // 空仓行不参与风险黄底（避免与灰显叠加、也不再弹风险说明）
  if (!empty && evaluateRisk(row)) classes.push('risk-row');
  if (empty) {
    classes.push('is-empty-position');
    // 上方还有在持股时，仅第一条空仓行顶部画虚线做分区
    if (rowIndex === firstEmptyIndex.value && rowIndex > 0) classes.push('is-first-empty-position');
  }
  return classes.join(' ');
};

function hideRiskTip() {
  riskTipRowIndex = -1;
  if (riskTip.value.visible) riskTip.value.visible = false;
}

// 黄底行悬停说明：按 tbody 的行序回取数据行，避免依赖 el-table 内部 row-key
function handleRiskTipMove(event) {
  const tr = event.target instanceof Element ? event.target.closest('tr') : null;
  const parent = tr && tr.parentElement;
  if (!tr || !parent || !tr.classList.contains('risk-row')) {
    hideRiskTip();
    return;
  }

  // 只数主行（附属行不参与行序），保证与 tableData 一一对应
  const mainRows = Array.prototype.filter.call(parent.children, el => el.nodeName === 'TR' && !el.classList.contains('actual-sub-row'));
  const rowIndex = mainRows.indexOf(tr);
  const row = tableData.value[rowIndex];
  const risk = row ? evaluateRisk(row) : null;
  if (!risk) {
    hideRiskTip();
    return;
  }

  let x = event.clientX + 16;
  let y = event.clientY + 16;
  if (x + RISK_TIP_WIDTH > window.innerWidth - 8) x = event.clientX - RISK_TIP_WIDTH - 14;
  if (y + RISK_TIP_HEIGHT > window.innerHeight - 8) y = event.clientY - RISK_TIP_HEIGHT - 14;

  if (riskTipRowIndex !== rowIndex) {
    riskTipRowIndex = rowIndex;
    riskTip.value = {
      visible: true,
      x,
      y,
      name: `${row.name || ''}${row.code ? ` ${row.code}` : ''}`.trim(),
      reasons: risk.reasons,
    };
    return;
  }
  riskTip.value.x = x;
  riskTip.value.y = y;
}

const formatMoney = n => Number(n).toFixed(2);
const formatPercent = n => `${n.toFixed(2)}%`;
// ④ 金额类（成本金额 / 市值 / 盈亏额）统一 2 位小数
// 空仓（持仓 <= 0）：与在持股共用同一行结构，但账面列统一显示 --
const isEmptyRow = row => Number(row?.quantity) <= 0;

const formatMoney2Cell = (row, _col, value) => {
  if (isEmptyRow(row)) return '--';
  const num = Number(value);
  return Number.isFinite(num) ? num.toFixed(2) : value;
};
// ④ 现价：A 股 2 位、场内 ETF/LOF（51/15/56/58）3 位
const formatPriceCell = (row, _col, value) => {
  const num = Number(value);
  if (!Number.isFinite(num)) return value;
  return num.toFixed(isFundCode(row?.code) ? 3 : 2);
};
// ④ 成本价统一 3 位，保证小数点纵向对齐
const formatCostPriceCell = (row, _col, value) => {
  if (isEmptyRow(row)) return '--';
  const num = Number(value);
  return Number.isFinite(num) ? num.toFixed(3) : value;
};
// ⑤ 盈亏额：正数补 +（红），零值中性
const formatSignedMoneyCell = (row, _col, value) => {
  if (isEmptyRow(row)) return '--';
  const num = Number(value);
  if (!Number.isFinite(num)) return value;
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}`;
};
// ⑤ 盈亏%：接口给的是 "-8.36%" 字符串
const formatRatioCell = (row, _col, value) => (isEmptyRow(row) ? '--' : value);

const formatSignedPctCell = (row, _col, value) => {
  if (isEmptyRow(row)) return '--';
  const num = Number(
    String(value ?? '')
      .replace('%', '')
      .trim(),
  );
  if (!Number.isFinite(num)) return value;
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}%`;
};
// 板块列展示：脏后缀 / 占位符统一收敛为「未分类」
const sectorCellText = (_, __, value) => normalizeSectorLabel(value);

// ---------------------------------------------------------------------------
// 已落袋（做T/分红）→ 主行下方「实际持仓还原」附属行
//   已落袋       = realizedProfit + dividendAmount
//   实际成本金额 = 主行成本金额 + 已落袋
//   实际成本价   = 实际成本金额 / 持仓量
//   当前实际获利 = 主行市值 - 实际成本金额
//   当前实际盈亏% = 当前实际获利 / 实际成本金额 * 100
// 主行与「汇总」行完全不参与本段计算，数据源仍是后端返回的摊薄成本/盈亏。
// ---------------------------------------------------------------------------
// ---- 买卖流水抽屉：纯买价来源标签点击后补录/核对买卖流水 ----
const costDrawer = ref({ visible: false, code: '', name: '' });

function openCostDrawer(row) {
  costDrawer.value = {
    visible: true,
    code: String(row?.code ?? ''),
    name: String(row?.name ?? ''),
  };
}

async function onCostTradesUpdated() {
  // 流水变更会改变 pureCost（后端实时核算），重新拉一次持仓让副行同步
  await loadTableDataFromFile();
  refreshDerivedFields(false);
  scheduleActualSubRows();
}

const ACTUAL_SUBROW_CLASS = 'actual-sub-row';
const portfolioTableRef = ref(null);
let actualSubRowObserver = null;
let actualSubRowSyncing = false;

const toFiniteNumber = value => {
  const num = Number(value);
  return Number.isFinite(num) ? num : 0;
};

// 纯买价副行：是否展示由后端 pureCost.showSubRow 决定（场景 1 隐藏）
const hasActualAdjustment = row => Number(row?.quantity) > 0 && Boolean(row?.pureCost?.showSubRow);

function formatSigned(value, digits, suffix = '') {
  const rounded = Number(Number(value).toFixed(digits));
  if (!Number.isFinite(rounded)) return '--';
  const sign = rounded > 0 ? '+' : rounded < 0 ? '-' : '';
  return `${sign}${Math.abs(rounded).toFixed(digits)}${suffix}`;
}

// 与主表 formatMoney2Cell / formatSignedMoneyCell 完全同口径：纯 toFixed，不加千分位
function formatAmount2(value) {
  return Number(toFiniteNumber(value)).toFixed(2);
}

function formatSignedAmount2(value) {
  const num = Number(toFiniteNumber(value));
  const sign = num > 0 ? '+' : num < 0 ? '-' : '';
  return `${sign}${Math.abs(num).toFixed(2)}`;
}

function buildActualSubRowCells(row) {
  const pc = row?.pureCost;
  if (!pc || !pc.showSubRow) return null;

  const qty = toFiniteNumber(pc.currentQuantity);
  const purePrice = toFiniteNumber(pc.pureCostPrice);
  const pureAmount = toFiniteNumber(pc.pureCostAmount);
  const holdingPnl = toFiniteNumber(pc.holdingPnl);
  const holdingPct = toFiniteNumber(pc.holdingPnlPct);
  const dividend = toFiniteNumber(pc.dividendAmount);
  const sellPnl = toFiniteNumber(pc.sellPnl);
  const fallback = Boolean(pc.isFallback);

  const tone = holdingPnl > 0 ? 'is-up' : holdingPnl < 0 ? 'is-down' : '';
  const pctTone = holdingPct > 0 ? 'is-up' : holdingPct < 0 ? 'is-down' : '';
  const priceTip = fallback
    ? '除息口径，补录买卖流水后切换为纯买价'
    : '不含分红和做T盈亏的纯买价基准';

  // 盈亏额上行：只列非零项；兜底态给出提示，避免把「未拆分」误读成 0
  const upperParts = [];
  if (!fallback) {
    if (Math.abs(dividend) > 0.005) upperParts.push(`分红 ${formatAmount2(dividend)}`);
    if (Math.abs(sellPnl) > 0.005) upperParts.push(`卖出 ${formatSignedAmount2(sellPnl)}`);
  }
  const upperText = fallback
    ? '暂未拆分'
    : upperParts.length
      ? upperParts.join(' | ')
      : '无分红/卖出';

  const tag = fallback
    ? { kind: 'pending', label: '待补流水', clickable: true }
    : pc.source === 'trades'
      ? { kind: 'trades', label: '流水核算', clickable: true }
      : { kind: 'formula', label: '公式推导', clickable: false };

  // 流水结余股数 ≠ 当前持仓：在来源标签下方亮橙色告警徽章，点击直接补录
  const balanceQty = toFiniteNumber(pc.tradeBalanceQty);
  const holdQty = toFiniteNumber(row?.quantity);
  const qtyDiff = balanceQty - holdQty;
  const mismatchBadge =
    pc.source === 'trades' && pc.qtyMismatch
      ? {
          text: qtyDiff < 0 ? `流水少记 ${Math.abs(qtyDiff)} 股` : `流水多记 ${qtyDiff} 股`,
          tag: 'warn',
          clickable: true,
          onClick: () => openCostDrawer(row),
          title: `流水结余 ${balanceQty} 股 ≠ 当前持仓 ${holdQty} 股，点击补录最新买卖记录`,
        }
      : null;

  // 与主表列顺序一一对应：序号/代码/名称/板块/成本价/持仓量/现价/成本金额/市值/
  // 盈亏额/盈亏%/仓位%/5日主力/修改时间/操作（无关列留空）
  return [
    { align: 'center' },
    { align: 'center' },
    { align: 'center' },
    {
      align: 'center',
      // 行业列只有 ~86px：说明与来源标签分两行，避免被截断
      lines: [
        [{ text: '↳ 纯买价还原', className: 'pure-caption' }],
        [{ text: tag.label, tag: tag.kind, clickable: tag.clickable, onClick: () => openCostDrawer(row) }],
        ...(mismatchBadge ? [[mismatchBadge]] : []),
      ],
    },
    {
      // 兜底态用「除息」前缀，避免把除息口径误读成纯买价
      text: qty > 0 ? `${fallback ? '除息' : '纯买'} ${purePrice.toFixed(3)}` : `${fallback ? '除息' : '纯买'} --`,
      align: 'right',
      className: 'is-strong',
      title: priceTip,
    },
    { align: 'right' },
    { align: 'right' },
    {
      text: `${fallback ? '除息本' : '纯本'} ${formatAmount2(pureAmount)}`,
      align: 'right',
      className: 'is-strong',
      title: fallback ? '除息口径成本额（摊薄成本 + 卖出盈亏），补录流水后切换为纯买' : '纯买均价 × 当前持仓股数',
    },
    {
      // 市值 + 盈亏额 合并借宽：上行「分红 / 卖出」向左借用市值列空间，
      // 下行「现卖价差」精准落在主行总盈亏数字下方；colspan=2 保证总列数不变。
      colspan: 2,
      align: 'right',
      lines: [
        [{ text: upperText, className: 'is-muted subrow-mini' }],
        [{ text: '现卖价差 ' }, { text: formatSignedAmount2(holdingPnl), className: tone }],
      ],
    },
    {
      align: 'right',
      segments: [{ text: '价差 ' }, { text: formatSigned(holdingPct, 2, '%'), className: pctTone }],
    },
    { align: 'right' },
    { align: 'center' },
    { align: 'center' },
    { align: 'center' },
  ];
}

function buildActualSubRowElement(cells, signature, risk) {
  const tr = document.createElement('tr');
  tr.className = `${ACTUAL_SUBROW_CLASS}${risk ? ' actual-sub-row--risk' : ''}`;
  tr.dataset.signature = signature;

  // 纯买价来源标签：可点击时打开买卖流水抽屉
  const makeSegment = segment => {
    if (segment.tag) {
      const tagEl = document.createElement('span');
      tagEl.className = `pure-tag pure-tag--${segment.tag}${segment.clickable ? ' is-clickable' : ''}`;
      tagEl.textContent = segment.text;
      tagEl.title = segment.title || (segment.clickable ? '点击管理买卖流水' : '');
      if (segment.clickable && typeof segment.onClick === 'function') {
        tagEl.addEventListener('click', event => {
          event.stopPropagation();
          segment.onClick();
        });
      }
      return tagEl;
    }
    const span = document.createElement('span');
    span.textContent = segment.text;
    if (segment.className) span.className = segment.className;
    return span;
  };

  cells.forEach(cell => {
    const td = document.createElement('td');
    if (cell.colspan && cell.colspan > 1) td.colSpan = cell.colspan;
    const align = cell.align === 'right' ? 'c-right' : cell.align === 'center' ? 'c-center' : '';
    td.className = ['el-table__cell', 'actual-sub-cell', align, cell.className || ''].filter(Boolean).join(' ');
    if (cell.title) td.title = cell.title;
    if (cell.lines) {
      cell.lines.forEach(line => {
        const lineEl = document.createElement('span');
        lineEl.className = 'subrow-line';
        line.forEach(segment => {
          if (!segment.text) return;
          lineEl.appendChild(makeSegment(segment));
        });
        td.appendChild(lineEl);
      });
    } else if (cell.segments) {
      cell.segments.forEach(segment => {
        if (!segment.text) return;
        td.appendChild(makeSegment(segment));
      });
    } else if (cell.text) {
      td.textContent = cell.text;
    }
    tr.appendChild(td);
  });

  return tr;
}

function getPortfolioTbody() {
  const root = portfolioTableRef.value?.$el;
  if (!root) return null;
  return root.querySelector('.el-table__body-wrapper tbody');
}

/**
 * 把附属行贴着主行插入（el-table 不支持额外行，只能托管到 DOM）。
 * 行数据按「代码」回查，不依赖行序，因此排序 / 刷新现价 / 局部重渲染都不会错位。
 */
function syncActualSubRows() {
  if (actualSubRowSyncing) return;
  const tbody = getPortfolioTbody();
  if (!tbody) return;

  actualSubRowSyncing = true;
  actualSubRowObserver?.disconnect();
  try {
    const rowByCode = new Map();
    tableData.value.forEach(row => {
      const code = String(row?.code ?? '').trim();
      if (code) rowByCode.set(code, row);
    });

    const mainRows = Array.from(tbody.children).filter(el => el.tagName === 'TR' && el.classList.contains('el-table__row'));

    mainRows.forEach(tr => {
      const code = String(tr.children[1]?.textContent ?? '').trim();
      const row = rowByCode.get(code);
      const next = tr.nextElementSibling;
      const current = next && next.classList.contains(ACTUAL_SUBROW_CLASS) ? next : null;

      if (!row || !hasActualAdjustment(row)) {
        if (current) current.remove();
        return;
      }

      const cells = buildActualSubRowCells(row);
      const signature = JSON.stringify(cells);
      if (current && current.dataset.signature === signature) return;
      if (current) current.remove();
      tr.after(buildActualSubRowElement(cells, signature, Boolean(evaluateRisk(row))));
    });

    // 清掉重排后落单的附属行（前一个兄弟节点不再是主行）
    Array.from(tbody.querySelectorAll(`tr.${ACTUAL_SUBROW_CLASS}`)).forEach(tr => {
      const prev = tr.previousElementSibling;
      if (!prev || !prev.classList.contains('el-table__row')) tr.remove();
    });
  } finally {
    actualSubRowSyncing = false;
    if (!actualSubRowObserver) {
      actualSubRowObserver = new MutationObserver(() => {
        if (!actualSubRowSyncing) syncActualSubRows();
      });
    }
    actualSubRowObserver.observe(tbody, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  }
}

const scheduleActualSubRows = () => {
  void nextTick(syncActualSubRows);
};

// 影响附属行数值的字段变化 → 重算（排序/重渲染由 MutationObserver 兜底）
// 表底「全仓纯买真实水位」：有副行的按 pureCostAmount 计，否则用主行成本金额
const pureCostSummary = computed(() => {
  let totalPureCost = 0;
  let totalMarketValue = 0;
  let sumDividend = 0;
  let totalMainPnl = 0;
  let pendingCount = 0;

  tableData.value.forEach(raw => {
    // 空仓沉底行不计入真实水位（避免残余成本/分红干扰总本金与已落袋拆分）
    if (Number(raw?.quantity) <= 0) return;
    const row = raw;
    const pc = row?.pureCost;
    const marketValue = toFiniteNumber(row?.marketValue);
    totalMarketValue += marketValue;
    totalMainPnl += toFiniteNumber(row?.profitAmount);
    sumDividend += toFiniteNumber(row?.dividendAmount);
    if (pc && pc.showSubRow) totalPureCost += toFiniteNumber(pc.pureCostAmount);
    else totalPureCost += toFiniteNumber(row?.totalCost);
    if (pc?.source === 'pending') pendingCount += 1;
  });

  const totalHoldingPnl = Number((totalMarketValue - totalPureCost).toFixed(2));
  const totalHoldingPnlPct = totalPureCost > 0 ? Number(((totalHoldingPnl / totalPureCost) * 100).toFixed(2)) : 0;
  // 已落袋合计 = 主表总盈亏 - 现卖价差；用反推消除浮点尾差
  const landedTotal = Number((totalMainPnl - totalHoldingPnl).toFixed(2));
  const sumSellPnl = Number((totalMainPnl - sumDividend - totalHoldingPnl).toFixed(2));

  return {
    totalPureCost: Number(totalPureCost.toFixed(2)),
    totalMarketValue: Number(totalMarketValue.toFixed(2)),
    totalHoldingPnl,
    totalHoldingPnlPct,
    sumDividend: Number(sumDividend.toFixed(2)),
    sumSellPnl,
    landedTotal,
    totalMainPnl: Number(totalMainPnl.toFixed(2)),
    pendingCount,
  };
});

const pureCostSummaryTone = computed(() =>
  pureCostSummary.value.totalHoldingPnl > 0 ? 'is-up' : pureCostSummary.value.totalHoldingPnl < 0 ? 'is-down' : '',
);

const actualSubRowSignature = computed(() =>
  tableData.value
    .map(row => {
      const pc = row?.pureCost || {};
      return [
        row?.code ?? '',
        pc.scenario ?? '',
        pc.source ?? '',
        toFiniteNumber(pc.pureCostAmount),
        toFiniteNumber(pc.holdingPnl),
        toFiniteNumber(pc.holdingPnlPct),
        toFiniteNumber(pc.sellPnl),
        toFiniteNumber(pc.dividendAmount),
        toFiniteNumber(pc.currentQuantity),
      ].join('|');
    })
    .join(';'),
);

watch(actualSubRowSignature, scheduleActualSubRows);

onUnmounted(() => {
  actualSubRowObserver?.disconnect();
  actualSubRowObserver = null;
});

// ---- 最近修改时间 ----
function formatUpdatedAt(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// 列宽很窄，日期/时间分两行显示
function formatUpdatedDate(iso) {
  const text = formatUpdatedAt(iso);
  return text === '—' ? '—' : text.slice(0, 10);
}

function formatUpdatedClock(iso) {
  const text = formatUpdatedAt(iso);
  return text === '—' ? '' : text.slice(11);
}

function sortByUpdatedAt(a, b) {
  const ta = a.updatedAt ? new Date(a.updatedAt).getTime() : 0;
  const tb = b.updatedAt ? new Date(b.updatedAt).getTime() : 0;
  return ta - tb;
}
const STRATEGY_EPS_YEARS = 3;
const STRATEGY_HOLD_YEARS = 3;
// ③ 高区分度调色板：相邻切片刻意错开色相，13 个板块也不撞色
const piePalette = ['#3b82f6', '#22c55e', '#eab308', '#ef4444', '#a855f7', '#14b8a6', '#f97316', '#0891b2', '#ec4899', '#84cc16', '#8b5cf6', '#b45309', '#4f46e5', '#f43f5e', '#65a30d', '#0d9488'];
// 「其他」统一用中性灰，和任何色相都不冲突；悬停时加深为深石板灰提高选中感
const OTHER_SLICE_COLOR = '#cbd5e1';
const OTHER_SLICE_HOVER_COLOR = '#64748b';
// 环图几何：外半径 82 / 内半径 48 / viewBox 220 → 圆心 110，悬停外扩 5px 后仍留 23px 画布余量
const PIE_OUTER_R = 82;
const PIE_INNER_R = 48;
// 板块占比低于该阈值（%）折叠进「其他」，避免环图出现大量发丝切片
const SECTOR_FOLD_RATIO = 2;

// ③ 环心紧凑金额（亿/万），避免四位数挤爆内圆
const formatCompactMoney = value => {
  const num = Number(value) || 0;
  if (Math.abs(num) >= 1e8) return `${(num / 1e8).toFixed(2)}亿`;
  if (Math.abs(num) >= 1e4) return `${(num / 1e4).toFixed(2)}万`;
  return num.toFixed(2);
};

const totalMarketValueNum = computed(() => tableData.value.reduce((sum, row) => sum + (Number(row.marketValue) || 0), 0));

// 板块展示/聚合统一口径：剥掉 II/Ⅱ 等分级后缀，占位符与空值统一为「未分类」，
// 避免同一行业因脏数据（中药 / 中药Ⅱ / '-'）在饼图和汇总表里裂成多块。
const normalizeSectorLabel = value => normalizeSectorText(value) || '未分类';

const sectorBreakdown = computed(() => {
  const groups = new Map();
  tableData.value.forEach(row => {
    const sector = normalizeSectorLabel(row.sector);
    if (!groups.has(sector)) {
      groups.set(sector, {
        sector,
        totalQty: 0,
        totalMarketValue: 0,
        stocks: [],
      });
    }
    const group = groups.get(sector);
    const qty = Number(row.quantity) || 0;
    const mv = Number(row.marketValue) || 0;
    group.totalQty += qty;
    group.totalMarketValue += mv;
    group.stocks.push({
      name: row.name || '-',
      quantity: qty,
      marketValue: mv,
      ratio: totalMarketValueNum.value > 0 ? (mv / totalMarketValueNum.value) * 100 : 0,
    });
  });

  const result = Array.from(groups.values()).map(group => ({
    ...group,
    ratio: totalMarketValueNum.value > 0 ? (group.totalMarketValue / totalMarketValueNum.value) * 100 : 0,
  }));
  result.sort((a, b) => b.ratio - a.ratio);
  return result;
});

const stockBreakdown = computed(() => {
  const rows = tableData.value.map(row => {
    const mv = Number(row.marketValue) || 0;
    const ratio = totalMarketValueNum.value > 0 ? (mv / totalMarketValueNum.value) * 100 : 0;
    return {
      name: row.name || row.code || '-',
      ratio,
      sector: normalizeSectorLabel(row.sector),
    };
  });
  rows.sort((a, b) => b.ratio - a.ratio);
  return rows;
});

const grandTotals = computed(() => ({
  totalQty: tableData.value.reduce((sum, row) => sum + (Number(row.quantity) || 0), 0),
  totalMarketValue: tableData.value.reduce((sum, row) => sum + (Number(row.marketValue) || 0), 0),
  totalRatio: sectorBreakdown.value.reduce((sum, item) => sum + item.ratio, 0),
}));

function toPolar(cx, cy, r, angleDeg) {
  const rad = ((angleDeg - 90) * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy + r * Math.sin(rad),
  };
}

function describeDonutArc(startAngle, endAngle, outerR = 82, innerR = 48) {
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  const outerStart = toPolar(0, 0, outerR, startAngle);
  const outerEnd = toPolar(0, 0, outerR, endAngle);
  const innerStart = toPolar(0, 0, innerR, endAngle);
  const innerEnd = toPolar(0, 0, innerR, startAngle);
  return [`M ${outerStart.x} ${outerStart.y}`, `A ${outerR} ${outerR} 0 ${largeArc} 1 ${outerEnd.x} ${outerEnd.y}`, `L ${innerStart.x} ${innerStart.y}`, `A ${innerR} ${innerR} 0 ${largeArc} 0 ${innerEnd.x} ${innerEnd.y}`, 'Z'].join(' ');
}

function buildPieSlices(items) {
  if (!items.length) return [];
  const total = items.reduce((sum, item) => sum + Number(item.ratio || 0), 0);
  if (total <= 0) return [];

  let cursor = 0;
  return items.map((item, index) => {
    const safeRatio = Number(item.ratio || 0);
    const angle = index === items.length - 1 ? 360 - cursor : (safeRatio / total) * 360;
    const startAngle = cursor;
    const endAngle = cursor + angle;
    cursor = endAngle;
    return {
      ...item,
      startAngle,
      endAngle,
    };
  });
}

function handlePieMove(event, item, type) {
  const target = type === 'sector' ? pieTipSector : pieTipStock;
  const tipRef = type === 'sector' ? sectorTipRef : stockTipRef;
  // 折叠的「其他」切片：浮窗里展开被折叠的板块明细
  const lines = [`${item.label}: ${item.ratio.toFixed(2)}%`];
  if (Array.isArray(item.detail) && item.detail.length) lines.push(...item.detail);
  const text = lines.join('\n');
  const { clientX, clientY } = event;

  // 只改高亮，不动切片几何
  hoverSlice.value = { type, label: item.label };

  // 首帧按估算尺寸先落位（避免闪到左上角），下一帧再按真实尺寸校正
  const estW = Math.min(240, Math.max(132, text.length * 7));
  const estH = 26 + lines.length * 18;
  target.value = { visible: true, text, ...placePieTip(clientX, clientY, estW, estH) };

  if (pieTipRaf) cancelAnimationFrame(pieTipRaf);
  pieTipRaf = requestAnimationFrame(() => {
    pieTipRaf = 0;
    const el = tipRef.value;
    if (!el) return;
    target.value = {
      visible: true,
      text,
      ...placePieTip(clientX, clientY, el.offsetWidth, el.offsetHeight),
    };
  });
}

function handlePieLeave(type) {
  const target = type === 'sector' ? pieTipSector : pieTipStock;
  target.value.visible = false;
  hoverSlice.value = null;
}

const sectorPieData = computed(() => {
  const rows = sectorBreakdown.value.filter(item => item.ratio > 0);
  const major = rows.filter(item => item.ratio >= SECTOR_FOLD_RATIO);
  const minor = rows.filter(item => item.ratio < SECTOR_FOLD_RATIO);

  const rawItems = major.map((item, index) => ({
    label: item.sector,
    ratio: Number(item.ratio.toFixed(2)),
    color: piePalette[index % piePalette.length],
  }));

  // ③ 尾部小板块折叠成一块灰色「其他」：保证切片总数可控、颜色不重复，
  //    百分比用 100 - 已展示切片之和 求得，避免浮点误差导致不足 100.00%
  if (minor.length) {
    const shown = rawItems.reduce((sum, item) => sum + item.ratio, 0);
    rawItems.push({
      label: `其他（${minor.length} 个板块）`,
      ratio: Number((100 - shown).toFixed(2)),
      color: OTHER_SLICE_COLOR,
      isOther: true,
      // 悬停浮窗展示被折叠的明细
      detail: minor.map(item => `${item.sector} ${item.ratio.toFixed(2)}%`),
    });
  }

  return { items: buildPieSlices(rawItems) };
});

const stockPieData = computed(() => {
  const rows = stockBreakdown.value.filter(item => item.ratio > 0);
  const topStocks = rows.slice(0, 10);
  const rawItems = topStocks.map((item, index) => ({
    label: item.name,
    ratio: Number(item.ratio.toFixed(2)),
    color: piePalette[index % piePalette.length],
  }));

  // ① 补「其他（剩余标的）」灰色切片：Top10 只占部分市值，
  //    不补的话 buildPieSlices 会把 Top10 归一化铺满整圆，面积被放大
  const restCount = rows.length - topStocks.length;
  if (restCount > 0) {
    const shown = rawItems.reduce((sum, item) => sum + item.ratio, 0);
    rawItems.push({
      label: `其他（剩余 ${restCount} 只）`,
      ratio: Number((100 - shown).toFixed(2)),
      color: OTHER_SLICE_COLOR,
      isOther: true,
    });
  }

  return { items: buildPieSlices(rawItems) };
});

function recalcRow(row) {
  const quantity = Number(row.quantity) || 0;
  const costPrice = Number(row.costPrice) || 0;
  // 现价保留原始精度（ETF 常见 3 位小数，如 4.058）：先截成 2 位再乘 4000 股会多算 8 元
  const currentPrice = Number(row.currentPrice) || 0;
  const totalCostRaw = costPrice * quantity;
  const marketValueRaw = currentPrice * quantity;
  const profitAmountRaw = marketValueRaw - totalCostRaw;
  const profitRatio = totalCostRaw > 0 ? (profitAmountRaw / totalCostRaw) * 100 : 0;

  // 只在「展示 / 落盘」这一步收敛到 2 位小数，中间计算一律用原始精度
  row.totalCost = Number(formatMoney(totalCostRaw));
  row.marketValue = Number(formatMoney(marketValueRaw));
  row.profitAmount = Number(formatMoney(profitAmountRaw));
  row.profitRatio = formatPercent(profitRatio);
}

function toNumberOrNull(value) {
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

function recalcStrategyMetrics(row) {
  const peTtm = toNumberOrNull(row.pe);
  const avgPe = toNumberOrNull(row.avgPe);
  const eps = toNumberOrNull(row.eps);
  const eps3y = toNumberOrNull(row.eps3y);

  let gDecimal = null;
  if (eps !== null && eps3y !== null && eps > 0 && eps3y > 0) {
    gDecimal = Math.pow(eps3y / eps, 1 / STRATEGY_EPS_YEARS) - 1;
    row.g = `${(gDecimal * 100).toFixed(2)}%`;
  } else {
    row.g = '-';
  }

  const gPercent = gDecimal === null ? null : gDecimal * 100;
  if (peTtm !== null && peTtm > 0 && gPercent !== null && gPercent > 0) {
    row.peg = (peTtm / gPercent).toFixed(2);
  } else {
    row.peg = '-';
  }

  if (peTtm !== null && peTtm > 0 && avgPe !== null && avgPe > 0 && gDecimal !== null && gDecimal > -1) {
    const annualizedReturn = Math.pow(avgPe / peTtm, 1 / STRATEGY_HOLD_YEARS) * (1 + gDecimal) - 1;
    row.expectedReturn = `${(annualizedReturn * 100).toFixed(2)}%`;
  } else {
    row.expectedReturn = '-';
  }
}

function recalcAllPositionRatios() {
  const totalMarketValue = tableData.value.reduce((sum, row) => sum + (Number(row.marketValue) || 0), 0);
  tableData.value.forEach(row => {
    const ratio = totalMarketValue > 0 ? (Number(row.marketValue) / totalMarketValue) * 100 : 0;
    row.positionRatio = formatPercent(ratio);
  });
}

function refreshDerivedFields(shouldSave = true) {
  tableData.value.forEach(row => {
    if (row.avgPe === undefined || row.avgPe === null || row.avgPe === '') row.avgPe = '-';
    if (row.eps === undefined || row.eps === null || row.eps === '') row.eps = '-';
    if (row.eps3y === undefined || row.eps3y === null || row.eps3y === '') row.eps3y = '-';
    recalcStrategyMetrics(row);
    recalcRow(row);
  });
  recalcAllPositionRatios();
  if (shouldSave) {
    void saveTableData();
  }
}

async function saveTableData() {
  try {
    const resp = await fetch(PORTFOLIO_API, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tableData.value),
    });
    if (!resp.ok) {
      // 后端对「骤减式全量覆盖」会 400 熔断，这里把原因透出去（含改用 PATCH 的提示）
      const err = await resp.json().catch(() => ({}));
      throw new Error(readApiError(err, `HTTP ${resp.status}`));
    }
  } catch (error) {
    console.error('保存到文件失败:', error);
    const detail = String(error?.message || '');
    const reason = detail && !/failed to fetch|networkerror/i.test(detail) ? detail : '持仓数据没有写入数据库，请确认开发服务仍在运行';
    ElMessage.error(`保存失败：${reason}`);
  }
}

async function loadTableDataFromFile() {
  try {
    const resp = await fetch(PORTFOLIO_API, { method: 'GET' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    if (Array.isArray(data) && data.length > 0) {
      tableData.value = data;
    } else {
      tableData.value = [...defaultTableData];
      await saveTableData();
    }
  } catch (error) {
    console.error('读取文件失败，回退默认数据:', error);
    tableData.value = [...defaultTableData];
  }
}

function parseCode(rawCode) {
  const value = String(rawCode || '')
    .trim()
    .toUpperCase();
  const match = value.match(/(\d{6})/);
  if (!match) return null;
  const code = match[1];
  const suffix = value.replace(code, '').replace('.', '');
  let market = '';
  if (suffix.includes('SH')) market = '1';
  if (suffix.includes('SZ')) market = '0';
  if (!market) {
    market = code.startsWith('6') || code.startsWith('5') || code.startsWith('9') ? '1' : '0';
  }
  return {
    pureCode: code,
    secid: `${market}.${code}`,
    market,
  };
}

function getPriceFromQuoteItem(item, code) {
  const priceRaw = Number(item.f2);
  if (!Number.isFinite(priceRaw) || priceRaw <= 0) return null;
  // ETF/LOF 价格常有 3 位小数（4.058）：截成 2 位会让 4000 股多算 8 元，与后端账面不一致
  return Number(priceRaw.toFixed(isFundCode(code) ? 3 : 2));
}

function buildRoeCodes(rows) {
  return Array.from(
    new Set(
      rows
        .map(row => {
          const parsed = parseCode(row.code);
          if (!parsed) return null;
          return `${parsed.market === '1' ? 'SH' : 'SZ'}${parsed.pureCode}`;
        })
        .filter(Boolean),
    ),
  );
}

async function fetchQuoteByCodes(rows) {
  const secids = Array.from(new Set(rows.map(row => parseCode(row.code)?.secid).filter(Boolean)));
  if (!secids.length) return { quoteMap: new Map(), stale: false, message: '' };

  // 统一走服务端 /api/quote：由它做缓存与节流，避免浏览器直连被风控
  const resp = await fetch(`/api/quote?secids=${encodeURIComponent(secids.join(','))}`, { method: 'GET' });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(json?.message || `行情请求失败：HTTP ${resp.status}`);

  const diff = Array.isArray(json?.diff) ? json.diff : [];
  if (!diff.length) throw new Error(json?.message || '行情数据为空');

  const quoteMap = new Map();
  diff.forEach(item => {
    const code = String(item.f12 || '').trim();
    if (code) quoteMap.set(code, item);
  });
  return { quoteMap, stale: Boolean(json?.stale), message: String(json?.message || '') };
}

async function fetchRoeBatch(rows) {
  const codes = buildRoeCodes(rows);
  if (!codes.length) return { roeMap: new Map(), message: '' };

  // 服务端按 500ms 间隔逐只拉取并缓存 7 天，重复刷新不会再打上游
  const resp = await fetch(`/api/roe?codes=${encodeURIComponent(codes.join(','))}`, { method: 'GET' });
  const json = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(json?.message || `ROE 请求失败：HTTP ${resp.status}`);

  const roeMap = new Map();
  Object.entries(json?.items || {}).forEach(([secCode, info]) => {
    const pureCode = secCode.replace(/^(SH|SZ)/, '');
    const roeNum = Number(info?.roe);
    if (Number.isFinite(roeNum)) roeMap.set(pureCode, `${roeNum.toFixed(2)}%`);
  });
  return { roeMap, message: String(json?.message || '') };
}

async function refreshCurrentPrices() {
  if (!tableData.value.length) {
    ElMessage.warning('当前没有可刷新的股票');
    return;
  }

  refreshingPrice.value = true;
  try {
    const { quoteMap, stale, message } = await fetchQuoteByCodes(tableData.value);
    let updatedCount = 0;

    tableData.value.forEach(row => {
      const pureCode = parseCode(row.code)?.pureCode;
      const quote = pureCode ? quoteMap.get(pureCode) : null;
      if (!quote) return;

      // 名称 / 板块 / PB 缺失时顺带补全（批量导入进来的股票就靠这一步补齐）
      const quoteName = String(quote.f14 || '').trim();
      if (quoteName && (!row.name || row.name === row.code)) row.name = quoteName;

      const quoteSector = normalizeSectorText(quote.f100);
      // 只在「本地没有有效板块」时补全；用户自定义板块（如给 ETF 设的「黄金」）不会被覆盖
      if (quoteSector && !normalizeSectorText(row.sector)) row.sector = quoteSector;

      if (row.pb === '-' || row.pb === undefined || row.pb === null || row.pb === '') {
        const pbNum = Number(quote.f23);
        if (Number.isFinite(pbNum)) row.pb = Number(pbNum.toFixed(2));
      }

      // 绿色按钮同步刷新 PE(TTM)：与现价同源于行情接口
      if (Number.isFinite(Number(quote.f115))) {
        row.pe = Number(Number(quote.f115).toFixed(2));
      } else {
        row.pe = '亏损';
      }

      const price = getPriceFromQuoteItem(quote, row.code);
      if (price === null) return;
      row.currentPrice = price;
      updatedCount += 1;
    });

    refreshDerivedFields();
    if (message) ElMessage.warning(message);
    else if (stale) ElMessage.warning('行情接口暂时不可用，已使用本地缓存');
    else if (updatedCount > 0) ElMessage.success(`现价刷新完成：已更新 ${updatedCount} 只`);
    else ElMessage.warning('未匹配到可更新的现价数据');
  } catch (error) {
    ElMessage.error(`刷新失败：${error.message || '请稍后重试'}`);
  } finally {
    refreshingPrice.value = false;
  }
}

async function refreshFundamentals() {
  if (!tableData.value.length) {
    ElMessage.warning('当前没有可刷新的股票');
    return;
  }

  refreshingFundamental.value = true;
  try {
    // 只刷新财报口径的 ROE；PE(TTM) 与现价同源于行情接口，由「刷新现价」一并更新。
    // 一次性把所有代码发给服务端，由它按 500ms 间隔逐只拉取（缓存 7 天内的直接返回）。
    const { roeMap, message } = await fetchRoeBatch(tableData.value);
    let updatedCount = 0;
    tableData.value.forEach(row => {
      const pureCode = parseCode(row.code)?.pureCode;
      const roe = pureCode ? roeMap.get(pureCode) : null;
      if (roe) {
        row.roe = roe;
        updatedCount += 1;
      }
    });

    refreshDerivedFields();
    if (message) ElMessage.warning(message);
    else if (updatedCount > 0) ElMessage.success(`ROE 刷新完成：已更新 ${updatedCount} 只`);
    else ElMessage.warning('未获取到可更新的财报数据');
  } catch (error) {
    ElMessage.error(`刷新失败：${error.message || '请稍后重试'}`);
  } finally {
    refreshingFundamental.value = false;
  }
}

// ---------- 主力资金流（内嵌微图 + 详情抽屉） ----------
async function loadFundSummary() {
  const codes = tableData.value.map(row => String(row.code || '').trim()).filter(Boolean);
  if (!codes.length) {
    fundSummary.value = {};
    return;
  }
  try {
    const resp = await fetch(`/api/fund-flow/mini-summary?codes=${encodeURIComponent(codes.join(','))}`);
    if (!resp.ok) return;
    const data = await resp.json();
    fundSummary.value = data?.items || {};
  } catch {
    // 忽略
  }
}

async function syncFundFlow() {
  syncingFundFlow.value = true;
  try {
    const resp = await fetch('/api/fund-flow/sync-portfolio', { method: 'POST' });
    const json = await resp.json().catch(() => ({}));
    if (resp.status === 409) {
      ElMessage.warning(json?.message || '资金流同步正在进行中');
      return;
    }
    if (!resp.ok) throw new Error(json?.message || `HTTP ${resp.status}`);
    ElMessage.success('主力资金同步已启动，约 30 秒后自动刷新');
    for (let i = 0; i < 120; i++) {
      await new Promise(r => setTimeout(r, 1500));
      try {
        const pr = await fetch('/api/fund-flow/sync-progress');
        const pd = await pr.json();
        if (!pd?.job?.running) {
          if (pd?.job?.phase === 'error') ElMessage.error(pd.job.error || '同步失败');
          break;
        }
      } catch {
        break;
      }
    }
    await loadFundSummary();
  } catch (error) {
    ElMessage.error(`同步失败：${error.message || '请稍后重试'}`);
  } finally {
    syncingFundFlow.value = false;
  }
}

function openDrawer(row) {
  if (!row || !row.code) return;
  drawerCode.value = String(row.code || '').trim();
  drawerName.value = row.name || '';
  drawerValuation.value = {
    pb: row.pb,
    pe: row.pe,
    roe: row.roe,
    avgPe: row.avgPe,
    eps: row.eps,
    eps3y: row.eps3y,
    g: row.g,
    peg: row.peg,
    expectedReturn: row.expectedReturn,
  };
  drawerVisible.value = true;
}

function openImportDialog() {
  importDialogVisible.value = true;
  importText.value = '';
  importPreview.value = null;
  importMessage.value = '';
}

function parseImportText() {
  const result = parseHoldingsText(importText.value);
  importMessage.value = result.message;
  importPreview.value = result.ok ? result.rows : null;
  if (!result.ok) {
    ElMessage.warning(result.message);
    return;
  }
  const valid = result.rows.filter(row => !row.error).length;
  ElMessage.success(`解析到 ${result.rows.length} 行，其中 ${valid} 行可导入`);
}

async function confirmImport() {
  if (!importPreview.value) {
    ElMessage.warning('请先点击「解析预览」');
    return;
  }
  const validRows = importPreview.value.filter(row => !row.error);
  if (!validRows.length) {
    ElMessage.warning('没有可导入的有效行');
    return;
  }

  if (importMode.value === 'overwrite') {
    try {
      await ElMessageBox.confirm(`将用这 ${validRows.length} 只股票替换当前全部 ${tableData.value.length} 条持仓，确定吗？`, '覆盖导入', { confirmButtonText: '覆盖', cancelButtonText: '取消', type: 'warning' });
    } catch {
      return;
    }
  }

  const baseRows = importMode.value === 'overwrite' ? [] : tableData.value;
  const { data, added, updated, ignored } = mergeHoldings(validRows, baseRows);
  tableData.value = data;
  refreshDerivedFields();
  importDialogVisible.value = false;
  ElMessage.success(`导入完成：新增 ${added} 只，更新 ${updated} 只${ignored ? `，忽略 ${ignored} 行` : ''}`);

  // 名称 / 板块 / 现价 / PE 用行情接口补齐
  void refreshCurrentPrices();
}

function openAddDialog() {
  addForm.value = { code: '', costPrice: 0, quantity: 0 };
  addDialogVisible.value = true;
}

async function confirmAdd() {
  const parsed = parseCode(addForm.value.code);
  if (!parsed) {
    ElMessage.warning('请输入正确的 6 位股票代码');
    return;
  }
  if (!(Number(addForm.value.costPrice) > 0) || !(Number(addForm.value.quantity) > 0)) {
    ElMessage.warning('请填写有效的成本价和持仓数量');
    return;
  }

  addingStock.value = true;
  try {
    const { quoteMap } = await fetchQuoteByCodes([{ code: parsed.pureCode }]);
    const quote = quoteMap.get(parsed.pureCode);
    if (!quote) {
      ElMessage.warning('未查到该股票行情，请检查代码');
      return;
    }

    const currentPrice = getPriceFromQuoteItem(quote, parsed.pureCode) ?? 0;
    const name = String(quote.f14 || parsed.pureCode);
    // ETF/LOF 行情源常不给行业（f100 为空或 '-'），统一兜底为「基金」，避免落进「未分类」
    const sector = resolveSector(parsed.pureCode, quote.f100);
    const pb = Number.isFinite(Number(quote.f23)) ? Number(Number(quote.f23).toFixed(2)) : '-';
    let pe = '亏损';
    if (Number.isFinite(Number(quote.f115))) pe = Number(Number(quote.f115).toFixed(2));

    let roe = '-';
    const { roeMap } = await fetchRoeBatch([{ code: parsed.pureCode }]);
    const latestRoe = roeMap.get(parsed.pureCode);
    if (latestRoe) roe = latestRoe;

    // 走单条接口新增，后端会刷新 updated_at（作为「最近整理时间」），
    // 并异步触发 auto_onboard_stock 拉日线 + 财报体检。
    const payload = {
      code: parsed.pureCode,
      name,
      sector,
      costPrice: Number(addForm.value.costPrice),
      quantity: Number(addForm.value.quantity),
      currentPrice,
      pb,
      pe,
      roe,
      avgPe: '-',
      eps: '-',
      eps3y: '-',
    };
    const resp = await fetch(`${PORTFOLIO_API}/positions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(readApiError(err, `HTTP ${resp.status}`));
    }
    const saved = await resp.json();
    const existIdx = tableData.value.findIndex(item => item.code === saved.code);
    if (existIdx >= 0) tableData.value[existIdx] = saved;
    else tableData.value.push(saved);

    refreshDerivedFields(false);
    addDialogVisible.value = false;
    ElMessage.success('新增成功，已自动获取行情与财报数据');
  } catch (error) {
    ElMessage.error(`新增失败：${error.message || '请稍后重试'}`);
  } finally {
    addingStock.value = false;
  }
}

function openEditDialog(row) {
  editingRowId.value = row.id;
  editForm.value = {
    id: row.id,
    code: row.code,
    name: row.name,
    // 脏后缀不要带进编辑框，避免用户「什么都没改」又把 Ⅱ 存回去
    sector: normalizeSectorText(row.sector),
    costPrice: Number(row.costPrice) || 0,
    quantity: Number(row.quantity) || 0,
    realizedProfit: Number(row.realizedProfit) || 0,
    dividendAmount: Number(row.dividendAmount) || 0,
    avgPe: String(row.avgPe ?? '-'),
    eps: String(row.eps ?? '-'),
    eps3y: String(row.eps3y ?? '-'),
  };
  editDialogVisible.value = true;
}

async function confirmEdit() {
  const idx = tableData.value.findIndex(item => item.id === editingRowId.value);
  if (idx < 0) return;
  const row = tableData.value[idx];
  const prevQuantity = Number(row.quantity) || 0;

  // 清仓（>0 → 0）且仍有分红/做T/流水：询问是否重置本轮账目
  const nextQuantity = Number(editForm.value.quantity) || 0;
  const hasLedger =
    Math.abs(Number(row.dividendAmount) || 0) > 0.005 ||
    Math.abs(Number(row.realizedProfit) || 0) > 0.005 ||
    row?.pureCost?.source === 'trades';
  let clearLedger = false;
  if (prevQuantity > 0 && nextQuantity === 0 && hasLedger) {
    try {
      await ElMessageBox.confirm(
        `已将「${row.name}」持仓清零。是否同步清空本轮累计分红、卖出/做T盈亏及买卖流水，避免下次重新建仓时新旧账目混淆？`,
        '清仓账目重置',
        {
          confirmButtonText: '同步清空',
          cancelButtonText: '仅改股数为 0',
          type: 'warning',
          distinguishCancelAndClose: true,
        },
      );
      clearLedger = true;
    } catch {
      clearLedger = false;
    }
  }

  // 走 PATCH 单条局部更新：只提交弹窗里能改的字段，后端只有 UPDATE、
  // 不含任何 DELETE，绝不可能波及别的持仓行（POST /api/portfolio 是全量覆盖语义）。
  const payload = {
    sector: normalizeSectorText(editForm.value.sector) || null,
    costPrice: Number(editForm.value.costPrice) || 0,
    quantity: Number(editForm.value.quantity) || 0,
    avgPe: String(editForm.value.avgPe || '').trim() || '-',
    eps: String(editForm.value.eps || '').trim() || '-',
    eps3y: String(editForm.value.eps3y || '').trim() || '-',
  };
  if (clearLedger) {
    payload.dividendAmount = 0;
    payload.realizedProfit = 0;
  }
  try {
    const resp = await fetch(`${PORTFOLIO_API}/${encodeURIComponent(row.code)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(readApiError(err, `HTTP ${resp.status}`));
    }
    const saved = await resp.json();
    tableData.value[idx] = saved;
    // 后端已回传 pureCost；万一老接口/异常场景没带，重新拉一次列表兜底，
    // 保证副行与表底汇总条不会因为「整行替换后 pureCost 缺失」而消失。
    if (!saved?.pureCost) {
      await loadTableDataFromFile();
    }
    refreshDerivedFields(false);
    scheduleActualSubRows();
    editDialogVisible.value = false;
    ElMessage.success('修改成功');
    if (clearLedger) {
      await clearCostTrades(row.code);
      await loadTableDataFromFile();
      refreshDerivedFields(false);
      scheduleActualSubRows();
      ElMessage.success('已同步清空分红、卖出/做T盈亏与买卖流水');
    }
    // 该股已按流水核算且本次改了股数：旧流水与新持仓必然对不上，提醒去「核算」补录
    const usesTrades = saved?.pureCost?.source === 'trades' || row?.pureCost?.source === 'trades';
    if (usesTrades && prevQuantity !== Number(payload.quantity) && Number(payload.quantity) > 0) {
      ElMessage.warning('持仓数量已变更，请点「核算」补录最新买卖流水，否则纯买价仍按旧流水核算');
    }
  } catch (error) {
    ElMessage.error(`修改失败：${error.message || '请稍后重试'}`);
  }
}

// 清仓「同步清空」：逐条删除该股买卖流水（复用既有接口，无新增后端）
async function clearCostTrades(code) {
  try {
    const resp = await fetch(`${PORTFOLIO_API}/${encodeURIComponent(code)}/cost-trades`);
    if (!resp.ok) return;
    const data = await resp.json();
    for (const trade of data?.trades || []) {
      await fetch(`${PORTFOLIO_API}/${encodeURIComponent(code)}/cost-trades/${trade.id}`, {
        method: 'DELETE',
      });
    }
  } catch {
    // 流水删除失败不阻塞主流程（持仓已保存）
  }
}

async function deleteRow(row) {
  try {
    await ElMessageBox.confirm(`确定删除 ${row.name}（${row.code}）吗？`, '删除确认', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    });
    tableData.value = tableData.value.filter(item => item.id !== row.id);
    refreshDerivedFields();
    ElMessage.success('删除成功');
  } catch {
    // 用户取消
  }
}

const getSummaries = ({ columns, data }) => {
  const sums = [];
  // 空仓行的残余字段不参与任何合计
  const holdingRows = (data || []).filter(row => Number(row.quantity) > 0);
  const totalCost = holdingRows.reduce((sum, row) => sum + (Number(row.totalCost) || 0), 0);
  const totalMarketValue = holdingRows.reduce((sum, row) => sum + (Number(row.marketValue) || 0), 0);
  const totalProfit = holdingRows.reduce((sum, row) => sum + (Number(row.profitAmount) || 0), 0);
  const totalProfitRatio = totalCost > 0 ? (totalProfit / totalCost) * 100 : 0;

  columns.forEach((column, index) => {
    if (index === 0) {
      sums[index] = '汇总';
      return;
    }

    switch (column.property) {
      case 'quantity':
        // ② 股与份量纲不同，汇总行不再相加
        sums[index] = '-';
        break;
      case 'totalCost':
        sums[index] = formatMoney(totalCost);
        break;
      case 'marketValue':
        sums[index] = formatMoney(totalMarketValue);
        break;
      case 'profitAmount':
        sums[index] = formatMoney(totalProfit);
        break;
      case 'profitRatio':
        sums[index] = formatPercent(totalProfitRatio);
        break;
      case 'positionRatio':
        sums[index] = '100.00%';
        break;
      default:
        sums[index] = '-';
    }
  });

  return sums;
};

onMounted(() => {
  void (async () => {
    await loadTableDataFromFile();
    refreshDerivedFields(false);
    scheduleActualSubRows();
    void loadFundSummary();
  })();
});

// 收盘一键更新完成后自动刷新
const appRefreshSignal = inject('appRefreshSignal', ref(0));
const openAnalysisReport = inject('openAnalysisReport', () => {});
watch(appRefreshSignal, () => {
  void loadTableDataFromFile().then(() => {
    refreshDerivedFields(false);
    scheduleActualSubRows();
    void loadFundSummary();
  });
});
</script>

<template>
  <div class="portfolio-container" @mousemove="handleRiskTipMove" @mouseleave="hideRiskTip" @scroll.capture="hideRiskTip">
    <div class="toolbar">
      <el-button type="primary" @click="openAddDialog">新增股票</el-button>
      <el-button @click="openImportDialog">批量导入</el-button>
      <el-button type="success" :loading="refreshingPrice" @click="refreshCurrentPrices">刷新当前股票现价</el-button>
      <el-button type="warning" :loading="refreshingFundamental" @click="refreshFundamentals">刷新 ROE（财报）</el-button>
      <el-button type="danger" plain :loading="syncingFundFlow" @click="syncFundFlow">同步主力资金</el-button>
    </div>

    <el-table ref="portfolioTableRef" class="portfolio-table" :data="displayData" border style="width: 100%" max-height="620" :cell-class-name="tableCellClassName" :row-class-name="tableRowClassName" show-summary :summary-method="getSummaries" size="small" @row-click="openDrawer" @sort-change="handleSortChange">
      <el-table-column type="index" label="序号" min-width="38" align="center" />
      <el-table-column prop="code" label="代码" min-width="62" align="center" />
      <el-table-column prop="name" label="名称" min-width="84" align="center">
        <template #default="scope">
          <span class="name-cell" @click="openAnalysisReport(scope.row.code)" title="点击查看财报透视"> {{ scope.row.name }}<span class="name-report-icon">📊</span> </span>
          <span v-if="fundSummary[scope.row.code]?.lhb" class="lhb-badge" :title="`近期龙虎榜 (${fundSummary[scope.row.code]?.lhbDate || '—'})`">🔥</span>
          <span v-if="isEmptyRow(scope.row)" class="empty-position-tag">空仓</span>
        </template>
      </el-table-column>
      <el-table-column prop="sector" label="行业" min-width="96" align="center" show-overflow-tooltip :formatter="sectorCellText" />
      <el-table-column prop="costPrice" label="成本价" min-width="76" align="right" sortable="custom" :formatter="formatCostPriceCell" />
      <el-table-column prop="quantity" label="持仓量" min-width="58" align="right" sortable="custom" />
      <el-table-column prop="currentPrice" label="现价" min-width="56" align="right" sortable="custom" :formatter="formatPriceCell" />
      <el-table-column prop="totalCost" label="成本金额" min-width="96" align="right" sortable="custom" :formatter="formatMoney2Cell" />
      <el-table-column prop="marketValue" label="市值" min-width="80" align="right" sortable="custom" :formatter="formatMoney2Cell" />
      <el-table-column prop="profitAmount" label="盈亏额" width="120" align="right" sortable="custom" :formatter="formatSignedMoneyCell" />
      <el-table-column prop="profitRatio" label="盈亏%" min-width="88" align="right" sortable="custom" :formatter="formatSignedPctCell" />
      <el-table-column prop="positionRatio" label="仓位%" min-width="58" align="right" sortable="custom" :formatter="formatRatioCell" />

      <el-table-column label="5日主力" min-width="74" align="center">
        <template #default="scope">
          <FundFlowSpark compact :values="fundSummary[scope.row.code]?.mainNetInflow5 || []" :sum="fundSummary[scope.row.code]?.sum5 || 0" />
        </template>
      </el-table-column>

      <el-table-column prop="updatedAt" label="修改时间" min-width="76" align="center" sortable="custom">
        <template #default="scope">
          <div class="updated-at-cell">
            <span class="updated-at-time">{{ formatUpdatedDate(scope.row.updatedAt) }}</span>
            <span class="updated-at-clock">{{ formatUpdatedClock(scope.row.updatedAt) }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="操作" min-width="112" align="center">
        <template #default="scope">
          <div class="op-actions">
            <el-button link type="primary" @click.stop="openEditDialog(scope.row)">修改</el-button>
            <el-button
              link
              type="primary"
              title="真实收益核算（分红 / 买卖流水）"
              @click.stop="openCostDrawer(scope.row)"
              >核算</el-button
            >
            <el-button link type="danger" @click.stop="deleteRow(scope.row)">删除</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <!-- 全仓纯买真实水位：与主表同宽的紧凑汇总条 -->
    <div class="pure-watermark">
      <span class="pw-title">全仓纯买真实水位</span>
      <span class="pw-item">真实纯买总本 <b>{{ pureCostSummary.totalPureCost.toFixed(2) }}</b></span>
      <span class="pw-item">当前总市值 <b>{{ pureCostSummary.totalMarketValue.toFixed(2) }}</b></span>
      <span class="pw-item">
        全仓现卖价差
        <b :class="pureCostSummaryTone">
          {{ formatSignedAmount2(pureCostSummary.totalHoldingPnl) }}
          ({{ formatSignedAmount2(pureCostSummary.totalHoldingPnlPct) }}%)
        </b>
      </span>
      <template v-if="pureCostSummary.pendingCount === 0">
        <span class="pw-item">累计分红 <b>{{ pureCostSummary.sumDividend.toFixed(2) }}</b></span>
        <span class="pw-item">历史卖出 <b>{{ formatSignedAmount2(pureCostSummary.sumSellPnl) }}</b></span>
      </template>
      <template v-else>
        <span class="pw-item">已落袋合计 <b>{{ formatSignedAmount2(pureCostSummary.landedTotal) }}</b></span>
        <span class="pw-warn" title="补录完成后自动精确拆分分红与卖出">
          含 {{ pureCostSummary.pendingCount }} 只待补流水（按除息兜底）
        </span>
      </template>
    </div>

    <!-- 买卖流水补录抽屉 -->
    <RealProfitDrawer
      v-model="costDrawer.visible"
      :code="costDrawer.code"
      :name="costDrawer.name"
      @updated="onCostTradesUpdated"
    />

    <section class="allocation-card">
      <h3>仓位分类</h3>
      <div class="allocation-grid">
        <div class="allocation-table-wrap">
          <table class="allocation-table">
            <thead>
              <tr>
                <th>所属板块</th>
                <th>股票名称</th>
                <th>持仓市值</th>
                <th>仓位占比（%）</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="sector in sectorBreakdown" :key="sector.sector">
                <tr v-for="(stock, idx) in sector.stocks" :key="`${sector.sector}-${stock.name}-${idx}`">
                  <td>{{ idx === 0 ? sector.sector : '' }}</td>
                  <td>{{ stock.name }}</td>
                  <td class="num">{{ stock.marketValue.toFixed(2) }}</td>
                  <td class="num">{{ stock.ratio.toFixed(2) }}%</td>
                </tr>
                <!-- ② 单只标的的板块不再重复渲染汇总行 -->
                <tr v-if="sector.stocks.length >= 2" class="subtotal">
                  <td>{{ sector.sector }} 汇总</td>
                  <td>-</td>
                  <td class="num">{{ sector.totalMarketValue.toFixed(2) }}</td>
                  <td class="num">{{ sector.ratio.toFixed(2) }}%</td>
                </tr>
              </template>
              <tr class="grand-total">
                <td>总计</td>
                <td>-</td>
                <td class="num">{{ grandTotals.totalMarketValue.toFixed(2) }}</td>
                <td class="num">{{ grandTotals.totalRatio.toFixed(2) }}%</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="pie-panel">
          <div class="pie-card">
            <h4>板块占比</h4>
            <svg class="pie-svg" viewBox="0 0 220 220" aria-label="板块占比饼图" shape-rendering="geometricPrecision">
              <g transform="translate(110,110)">
                <path
                  v-for="item in sectorPieData.items"
                  :key="`sector-slice-${item.label}`"
                  :class="sliceClass(item, 'sector')"
                  :d="describeDonutArc(item.startAngle, item.endAngle, sliceOuterRadius(item, 'sector'), PIE_INNER_R)"
                  :fill="sliceFill(item, 'sector')"
                  :stroke="sliceFill(item, 'sector')"
                  stroke-width="0.6"
                  stroke-linejoin="round"
                  @mousemove="handlePieMove($event, item, 'sector')"
                  @mouseleave="handlePieLeave('sector')"
                />
                <!-- ③ 环心信息：总市值 + 持仓总只数 -->
                <g class="pie-center">
                  <text x="0" y="-12" text-anchor="middle" class="pie-center-label">总市值</text>
                  <text x="0" y="4" text-anchor="middle" class="pie-center-value">{{ formatCompactMoney(totalMarketValueNum) }}</text>
                  <text x="0" y="21" text-anchor="middle" class="pie-center-label">{{ tableData.length }} 只</text>
                </g>
              </g>
            </svg>
            <Teleport to="body">
              <div v-if="pieTipSector.visible" ref="sectorTipRef" class="pie-tip" :style="{ left: `${pieTipSector.left}px`, top: `${pieTipSector.top}px` }">
                {{ pieTipSector.text }}
              </div>
            </Teleport>
            <ul class="legend">
              <li v-for="item in sectorPieData.items" :key="`sector-${item.label}`">
                <i :style="{ backgroundColor: item.color }"></i>
                <span>{{ item.label }}</span>
                <strong>{{ item.ratio.toFixed(2) }}%</strong>
              </li>
            </ul>
          </div>
          <div class="pie-card">
            <h4>股票占比（Top10）</h4>
            <svg class="pie-svg" viewBox="0 0 220 220" aria-label="股票占比饼图" shape-rendering="geometricPrecision">
              <g transform="translate(110,110)">
                <path
                  v-for="item in stockPieData.items"
                  :key="`stock-slice-${item.label}`"
                  :class="sliceClass(item, 'stock')"
                  :d="describeDonutArc(item.startAngle, item.endAngle, sliceOuterRadius(item, 'stock'), PIE_INNER_R)"
                  :fill="sliceFill(item, 'stock')"
                  :stroke="sliceFill(item, 'stock')"
                  stroke-width="0.6"
                  stroke-linejoin="round"
                  @mousemove="handlePieMove($event, item, 'stock')"
                  @mouseleave="handlePieLeave('stock')"
                />
              </g>
            </svg>
            <Teleport to="body">
              <div v-if="pieTipStock.visible" ref="stockTipRef" class="pie-tip" :style="{ left: `${pieTipStock.left}px`, top: `${pieTipStock.top}px` }">
                {{ pieTipStock.text }}
              </div>
            </Teleport>
            <ul class="legend">
              <li v-for="item in stockPieData.items" :key="`stock-${item.label}`">
                <i :style="{ backgroundColor: item.color }"></i>
                <span>{{ item.label }}</span>
                <strong>{{ item.ratio.toFixed(2) }}%</strong>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <div v-if="riskTip.visible" class="risk-tip" :style="{ left: `${riskTip.x}px`, top: `${riskTip.y}px` }">
      <div class="risk-tip-head">⚠️ 黄底行原因 · {{ riskTip.name }}</div>
      <div v-for="item in riskTip.reasons" :key="item.key" class="risk-tip-line">
        {{ item.label }} <b>{{ item.value }}</b
        >（{{ item.rule }}）
      </div>
    </div>
  </div>

  <el-dialog v-model="addDialogVisible" title="新增股票" width="420px">
    <el-form :model="addForm" label-width="110px">
      <el-form-item label="股票代码">
        <el-input v-model.trim="addForm.code" placeholder="例如 600519 或 600519.SH" />
      </el-form-item>
      <el-form-item label="成本价">
        <el-input-number v-model="addForm.costPrice" :min="0" :step="0.001" :precision="3" :controls="false" />
      </el-form-item>
      <el-form-item label="持仓数量">
        <el-input-number v-model="addForm.quantity" :min="100" :step="10" :controls="false" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="addDialogVisible = false">取消</el-button>
      <el-button type="primary" :loading="addingStock" @click="confirmAdd">确定</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="editDialogVisible" title="修改持仓" width="420px">
    <el-form :model="editForm" label-width="110px">
      <el-form-item label="股票代码">
        <el-input v-model="editForm.code" disabled />
      </el-form-item>
      <el-form-item label="股票名称">
        <el-input v-model="editForm.name" disabled />
      </el-form-item>
      <el-form-item label="板块">
        <el-input v-model.trim="editForm.sector" placeholder="个股行业或自定义板块，留空即「未分类」" clearable />
      </el-form-item>
      <el-form-item label="成本价">
        <el-input-number v-model="editForm.costPrice" :min="0" :step="0.001" :precision="3" :controls="false" />
      </el-form-item>
      <el-form-item label="持仓数量">
        <el-input-number v-model="editForm.quantity" :min="0" :step="10" :controls="false" />
      </el-form-item>

      <el-form-item label="平均pe">
        <el-input v-model.trim="editForm.avgPe" />
      </el-form-item>
      <el-form-item label="eps">
        <el-input v-model.trim="editForm.eps" />
      </el-form-item>
      <el-form-item label="eps（3年）">
        <el-input v-model.trim="editForm.eps3y" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="editDialogVisible = false">取消</el-button>
      <el-button type="primary" @click="confirmEdit">保存</el-button>
    </template>
  </el-dialog>
  <el-dialog v-model="importDialogVisible" title="批量导入持仓" width="780px">
    <el-alert type="info" :closable="false" show-icon title="把同花顺 / 券商客户端里的「持仓」表格连表头一起复制，直接粘贴到下面" description="需要包含 代码 / 数量 / 成本价 三列；支持 Tab、逗号、空格分隔，Excel 复制出来的也能用，「合计」行会自动跳过" class="import-tip" />
    <div class="import-mode">
      <span class="import-mode-label">导入方式</span>
      <el-radio-group v-model="importMode">
        <el-radio value="merge">合并（按代码更新已有持仓）</el-radio>
        <el-radio value="overwrite">覆盖（清空现有持仓后导入）</el-radio>
      </el-radio-group>
    </div>
    <el-input v-model="importText" type="textarea" :rows="8" :placeholder="IMPORT_PLACEHOLDER" class="import-input" />
    <div class="import-actions">
      <el-button @click="parseImportText">解析预览</el-button>
      <span class="import-message">{{ importMessage }}</span>
    </div>
    <el-table v-if="importPreview" :data="importPreview" size="small" border max-height="240">
      <el-table-column prop="code" label="代码" width="90" />
      <el-table-column prop="name" label="名称" width="110" />
      <el-table-column prop="quantity" label="数量" width="90" align="right" />
      <el-table-column prop="costPrice" label="成本价" width="90" align="right" />
      <el-table-column prop="currentPrice" label="现价" width="90" align="right" />
      <el-table-column label="状态" min-width="110">
        <template #default="scope">
          <span :class="scope.row.error ? 'import-bad' : 'import-good'">{{ scope.row.error || '可导入' }}</span>
        </template>
      </el-table-column>
    </el-table>
    <template #footer>
      <el-button @click="importDialogVisible = false">取消</el-button>
      <el-button type="primary" @click="confirmImport">导入</el-button>
    </template>
  </el-dialog>

  <FundFlowDrawer v-model="drawerVisible" :code="drawerCode" :name="drawerName" :valuation="drawerValuation" />
</template>

<style scoped>
.portfolio-container {
  padding: 0;
}

.toolbar {
  margin-bottom: 12px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.allocation-card {
  margin-top: 16px;
  padding: 14px;
  border: 1px solid #d8e2ec;
  border-radius: 10px;
  background: #ffffff;
}

.allocation-card h3 {
  margin: 0 0 12px;
  color: #2b3f55;
  font-size: 1.02rem;
  font-weight: 700;
}

.allocation-grid {
  display: grid;
  grid-template-columns: 1.45fr 1fr;
  gap: 14px;
}

.allocation-table-wrap {
  border: 1px solid #d9e2ec;
  border-radius: 8px;
  overflow: visible;
}

.allocation-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.9rem;
}

.allocation-table th,
.allocation-table td {
  border-bottom: 1px solid #e8edf3;
  padding: 8px 10px;
  text-align: left;
  white-space: nowrap;
}

.allocation-table thead th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #edf4fb;
  color: #33475b;
  font-weight: 700;
}

.allocation-table td.num {
  text-align: right;
}

.allocation-table tr.subtotal td {
  font-weight: 700;
  color: #1f3d5c;
  background: #f8fbff;
}

.allocation-table tr.grand-total td {
  font-weight: 800;
  color: #16395c;
  background: #eef5ff;
  border-top: 2px solid #c6d8ef;
}

.pie-panel {
  display: grid;
  gap: 14px;
}

.pie-card {
  position: relative;
  border: 1px solid #d9e2ec;
  border-radius: 8px;
  padding: 10px;
  background: #fbfdff;
}

.pie-card h4 {
  margin: 0 0 8px;
  font-size: 0.95rem;
  color: #33475b;
}

.pie-svg {
  width: 190px;
  height: 190px;
  display: block;
  margin: 8px auto 12px;
}

/* 切片只做透明度过渡，绝不位移或缩放；悬停靠「外半径 +5px + 其余压暗」表达选中 */
.pie-svg path {
  transition: opacity 0.16s ease;
  cursor: pointer;
}

.pie-svg path.is-dimmed {
  opacity: 0.35;
}

/* 当前切片保持原色不透明（不再用 brightness，灰片提亮后接近白底、选中感太弱） */
.pie-svg path.is-active {
  opacity: 1;
}

.pie-tip {
  position: fixed;
  z-index: 9999;
  pointer-events: none;
  white-space: pre-line;
  overflow-wrap: anywhere;
  max-width: 240px;
  padding: 6px 10px;
  border-radius: 6px;
  color: #fff;
  font-size: 12px;
  line-height: 1.5;
  background: rgba(17, 24, 39, 0.9);
  box-shadow: 0 8px 16px rgba(0, 0, 0, 0.2);
}

.legend {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 6px;
}

.legend li {
  display: grid;
  grid-template-columns: 12px 1fr auto;
  align-items: center;
  gap: 8px;
  font-size: 0.86rem;
  color: #445a73;
}

.legend i {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  display: inline-block;
}

.legend strong {
  color: #1f3d5c;
}

/* 调大表格主体内容字体 */
/* ---- 持仓表：紧凑列宽，一屏放下不出现横向滚动条 ---- */
.portfolio-table {
  width: 100%;
}

:deep(.portfolio-table) {
  font-size: 13px;
}

:deep(.portfolio-table .el-table__cell) {
  padding: 6px 0;
}

/* 单元格左右留白压到最小，给数字腾出宽度 */
:deep(.portfolio-table th.el-table__cell .cell),
:deep(.portfolio-table td.el-table__cell .cell) {
  padding-left: 4px;
  padding-right: 4px;
  line-height: 1.3;
  /* 数字一律不折行，行高保持一致 */
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

:deep(.portfolio-table .profit-positive-cell) {
  color: #f56c6c;
}

/* ⑤ 盈亏额 / 盈亏%：红涨绿跌（A 股习惯），零值不加类名保持中性 */
:deep(.portfolio-table .cell-up) {
  color: #e34d4d;
  font-weight: 600;
}

:deep(.portfolio-table .cell-down) {
  color: #16a34a;
  font-weight: 600;
}

/* ③ 环心信息 */
.pie-center {
  pointer-events: none;
}

.pie-center-label {
  font-size: 10px;
  fill: #94a3b8;
}

.pie-center-value {
  font-size: 14px;
  font-weight: 700;
  fill: #1f3d5c;
}

:deep(.portfolio-table .risk-row td.el-table__cell) {
  background-color: #fff7d6 !important;
}

/* 黄底行 hover 加深一点，暗示这里有说明 */
:deep(.portfolio-table .risk-row:hover td.el-table__cell) {
  background-color: #fdefb8 !important;
}

/* ---- 黄底行悬停说明 ---- */
.risk-tip {
  position: fixed;
  z-index: 3000;
  width: 252px;
  padding: 8px 10px;
  border: 1px solid #f2d492;
  border-radius: 8px;
  background: #fffdf5;
  box-shadow: 0 8px 22px rgba(23, 43, 66, 0.16);
  color: #445a73;
  font-size: 12px;
  line-height: 1.55;
  pointer-events: none;
}

.risk-tip-head {
  margin-bottom: 3px;
  font-weight: 700;
  color: #b45309;
}

.risk-tip-line {
  white-space: nowrap;
}

.risk-tip-line b {
  color: #b45309;
  font-variant-numeric: tabular-nums;
}

:deep(.portfolio-table th.el-table__cell) {
  font-size: 13px;
  background-color: #e3f2fd;
  color: #333;
  font-weight: 700;
}

:deep(.portfolio-table .el-table__footer-wrapper tbody td.el-table__cell) {
  font-weight: bold;
  background-color: #f5f7fa;
}

/* 操作列：两个按钮强制同行，不换行 */
.op-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 2px;
  white-space: nowrap;
}

.op-actions :deep(.el-button) {
  margin-left: 0;
  padding: 0 2px;
  font-size: 12px;
}

@media (max-width: 960px) {
  .allocation-grid {
    grid-template-columns: 1fr;
  }
}

.import-tip {
  margin-bottom: 12px;
}

.import-mode {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.import-mode-label {
  color: #445a73;
  font-size: 0.9rem;
}

.import-input {
  margin-bottom: 10px;
}

.import-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.import-message {
  color: #6b7c93;
  font-size: 0.86rem;
}

.import-good {
  color: #1eb866;
}

.import-bad {
  color: #d17057;
}

.name-cell {
  cursor: pointer;
  font-weight: 600;
  color: #21384f;
  white-space: nowrap;
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}
.name-cell:hover {
  color: #1d4ed8;
}
.name-report-icon {
  font-size: 0.95rem;
  opacity: 0.8;
  margin-left: 2px;
}
.lhb-badge {
  margin-left: 2px;
  font-size: 0.72rem;
  cursor: help;
}

/* ---- 修改时间（日期/时间两行，省宽度） ---- */
.updated-at-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
  line-height: 1.25;
}

.updated-at-time {
  font-variant-numeric: tabular-nums;
  font-feature-settings: 'tnum';
  color: #445a73;
  white-space: nowrap;
  font-size: 12px;
}

.updated-at-clock {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: #6b7c93;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  font-feature-settings: 'tnum';
  white-space: nowrap;
}

/* ---- 分红除权试算 ---- */
/* ---- 已落袋（做T/分红）附属行 ---- */
.actual-hint {
  margin: -4px 0 10px 110px;
  color: #7b8ca3;
  font-size: 0.78rem;
  line-height: 1.5;
}

/* 表底「全仓纯买真实水位」汇总条 */
.pure-watermark {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 18px;
  margin-top: -1px;
  padding: 8px 14px;
  border: 1px solid #e3ecf5;
  border-top: none;
  border-radius: 0 0 8px 8px;
  background: #f6f9fc;
  font-size: 0.78rem;
  color: #64748b;
}

.pure-watermark .pw-title {
  font-weight: 700;
  color: #33475b;
  padding-right: 6px;
  border-right: 1px solid #dbe4ee;
}

.pure-watermark .pw-item b {
  color: #1f3d5c;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  margin-left: 2px;
}

.pure-watermark .pw-item b.is-up {
  color: #e34d4d;
}

.pure-watermark .pw-item b.is-down {
  color: #16a34a;
}

.pure-watermark .pw-warn {
  padding: 0 6px;
  border-radius: 8px;
  border: 1px solid #fed7aa;
  background: #fff7ed;
  color: #c2410c;
  font-size: 0.72rem;
  line-height: 18px;
  cursor: help;
}

/* 场景 4（既卖出又分红）弹窗提醒 */
.scenario4-warn {
  margin: -4px 0 14px 110px;
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid #fed7aa;
  background: #fff7ed;
  color: #b45309;
  font-size: 0.76rem;
  line-height: 1.4;
  display: flex;
  align-items: center;
  gap: 8px;
  justify-content: space-between;
}

.scenario4-text {
  flex: 1;
  min-width: 0;
}


/* 紧凑小字 + 与主行同色系浅底 + 顶部极细虚线，视觉上与主行融为一体 */
:deep(.portfolio-table .actual-sub-row td.el-table__cell) {
  /* 上下 7px、左右 12px：与 Element Plus 原生 .cell 的 12px 对齐，文字不贴边 */
  padding: 7px 12px;
  background-color: #f7fbfe !important;
  border-top: 1px dashed #c9dcee;
  border-bottom: 1px solid #eef4fa;
  color: #5b7290;
  font-size: 12px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 黄底风险行的附属行跟随同色系（浅黄） */
:deep(.portfolio-table .actual-sub-row.actual-sub-row--risk td.el-table__cell) {
  background-color: #fffbe8 !important;
  border-top-color: #f0dca8;
  border-bottom-color: #fbf1cf;
}

/* 主行 hover 时附属行一起高亮，保持整块联动 */
:deep(.portfolio-table .el-table__body tr.el-table__row:hover + .actual-sub-row td.el-table__cell),
:deep(.portfolio-table .el-table__body .actual-sub-row:hover td.el-table__cell) {
  background-color: #eef5fb !important;
}

:deep(.portfolio-table .actual-sub-row.actual-sub-row--risk:hover td.el-table__cell),
:deep(.portfolio-table .el-table__body tr.risk-row:hover + .actual-sub-row.actual-sub-row--risk td.el-table__cell) {
  background-color: #fdf3cf !important;
}

:deep(.portfolio-table .actual-sub-row td.c-right) {
  text-align: right;
  white-space: nowrap;
}

:deep(.portfolio-table .actual-sub-row td.c-center) {
  text-align: center;
}

:deep(.portfolio-table .actual-sub-row .is-muted) {
  color: #9aabbf;
}

:deep(.portfolio-table .actual-sub-row .subrow-line) {
  display: block;
  white-space: nowrap;
  line-height: 1.4;
}

/* 两行内容之间留 3px 呼吸感 */
:deep(.portfolio-table .actual-sub-row .subrow-line + .subrow-line) {
  margin-top: 3px;
}

:deep(.portfolio-table .actual-sub-row .is-strong) {
  color: #2b3f55;
  font-weight: 600;
}

:deep(.portfolio-table .actual-sub-row .is-up) {
  color: #f56c6c;
  font-weight: 700;
}

:deep(.portfolio-table .actual-sub-row .is-down) {
  color: #16a34a;
  font-weight: 700;
}

/* ---- 纯买价副行：来源标签与上行灰字（DOM 托管行需要 :deep 才能命中）---- */
:deep(.portfolio-table .actual-sub-row .pure-caption) {
  color: #64748b;
  font-weight: 600;
}

:deep(.portfolio-table .actual-sub-row .pure-tag) {
  display: inline-block;
  margin-left: 5px;
  padding: 0 5px;
  border-radius: 8px;
  font-size: 10px;
  line-height: 16px;
  font-weight: 600;
  white-space: nowrap;
  vertical-align: 1px;
}

:deep(.portfolio-table .actual-sub-row .pure-tag--formula) {
  background: #eef2f7;
  color: #5b6b7c;
  border: 1px solid #dbe4ee;
}

:deep(.portfolio-table .actual-sub-row .pure-tag--trades) {
  background: #dcfce7;
  color: #15803d;
  border: 1px solid #bbf7d0;
}

:deep(.portfolio-table .actual-sub-row .pure-tag--warn) {
  background: #fff7ed;
  color: #c2410c;
  border: 1px solid #fdba74;
  font-size: 10px;
  line-height: 15px;
  padding: 0 4px;
  margin-left: 0;
}

:deep(.portfolio-table .actual-sub-row .pure-tag--pending) {
  background: #fff7ed;
  color: #c2410c;
  border: 1px solid #fed7aa;
}

:deep(.portfolio-table .actual-sub-row .pure-tag.is-clickable) {
  cursor: pointer;
}

:deep(.portfolio-table .actual-sub-row .pure-tag.is-clickable:hover) {
  filter: brightness(0.95);
  text-decoration: underline;
}

:deep(.portfolio-table .actual-sub-row .subrow-mini) {
  font-size: 10px;
  color: #94a3b8;
  line-height: 1.35;
}

/* ---- 空仓沉底：灰显 + 首条空仓虚线分区 ---- */
:deep(.portfolio-table .is-empty-position td.el-table__cell) {
  background: #fbfcfd !important;
}

:deep(.portfolio-table .is-empty-position td.el-table__cell .cell) {
  opacity: 0.65;
  transition: opacity 0.15s ease;
}

:deep(.portfolio-table .is-empty-position:hover td.el-table__cell .cell) {
  opacity: 1;
}

:deep(.portfolio-table .is-empty-position.is-first-empty-position td.el-table__cell) {
  border-top: 2px dashed #dcdfe6 !important;
}

.empty-position-tag {
  display: inline-block;
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 7px;
  border: 1px solid #e2e8f0;
  background: #eef2f6;
  color: #94a3b8;
  font-size: 10px;
  line-height: 15px;
  font-weight: 600;
  vertical-align: 1px;
}
</style>
