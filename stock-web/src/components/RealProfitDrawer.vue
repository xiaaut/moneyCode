<template>
  <el-drawer
    v-model="visible"
    :title="`真实收益核算 · ${name || code || '-'}`"
    size="640px"
    append-to-body
    destroy-on-close
    @open="reload"
  >
    <div class="ct-summary">
      <div class="ct-summary-item">
        <span>{{ priceLabel }}</span>
        <b>{{ pureCost ? pureCost.pureCostPrice.toFixed(3) : '--' }}</b>
      </div>
      <div class="ct-summary-item">
        <span>流水结余股数</span>
        <b :class="{ 'ct-warn-text': pureCost?.qtyMismatch }">
          {{ pureCost?.tradeBalanceQty ?? '--' }}
        </b>
      </div>
      <div class="ct-summary-item">
        <span>当前持仓</span>
        <b>{{ pureCost?.currentQuantity ?? '--' }}</b>
      </div>
      <div v-if="statusInfo.kind === 'warn'" class="ct-warn">{{ statusInfo.text }}</div>
      <div v-else-if="statusInfo.kind === 'ok'" class="ct-ok">{{ statusInfo.text }}</div>
      <div v-else-if="statusInfo.text" class="ct-muted">{{ statusInfo.text }}</div>
    </div>

    <!-- 三账实时预览：改分红 / 流水后自动联动 -->
    <div class="rt-ledger">
      <span class="rt-ledger-item">累计分红 <b>{{ fmtMoney(pureCost?.dividendAmount) }}</b></span>
      <span class="rt-ledger-item">
        历史卖出
        <b :class="toneOf(pureCost?.sellPnl)">{{ fmtSigned(pureCost?.sellPnl) }}</b>
      </span>
      <span class="rt-ledger-item">
        现卖价差
        <b :class="toneOf(pureCost?.holdingPnl)">
          {{ fmtSigned(pureCost?.holdingPnl) }} ({{ fmtSigned(pureCost?.holdingPnlPct) }}%)
        </b>
      </span>
      <span v-if="pureCost?.isFallback" class="rt-ledger-note">除息兜底口径，补录流水后自动切换</span>
    </div>

    <!-- 同花顺汇总口径：失焦 / 回车自动保存，无保存按钮 -->
    <div class="rt-form">
      <div class="rt-field">
        <span class="rt-label">累计分红收益</span>
        <el-input-number
          v-model="dividendInput"
          :controls="false"
          :precision="2"
          :min="-99999999"
          style="width: 132px"
          @blur="saveField('dividendAmount')"
          @keyup.enter="saveField('dividendAmount')"
        />
        <transition name="rt-fade">
          <span v-if="savedHint.dividend" class="rt-saved">已保存</span>
        </transition>
        <span class="rt-tip">同花顺「分红收益」累计值，改动后自动保存</span>
      </div>
      <div class="rt-field">
        <span class="rt-label">卖出/做T盈亏</span>
        <el-input-number
          v-model="realizedInput"
          :controls="false"
          :precision="2"
          :min="-99999999"
          :disabled="hasTrades"
          style="width: 132px"
          @blur="saveField('realizedProfit')"
          @keyup.enter="saveField('realizedProfit')"
        />
        <transition name="rt-fade">
          <span v-if="savedHint.realized" class="rt-saved">已保存</span>
        </transition>
        <span class="rt-tip">
          {{
            hasTrades
              ? `已由下方 ${trades.length} 条买卖流水自动核算，无需手填`
              : '无流水时填同花顺实现盈亏，按公式推导纯买价'
          }}
        </span>
      </div>
    </div>

    <el-form :inline="true" class="ct-form" @submit.prevent>
      <el-form-item label="日期">
        <el-date-picker v-model="form.tradeDate" type="date" value-format="YYYY-MM-DD" style="width: 130px" />
      </el-form-item>
      <el-form-item label="方向">
        <el-select v-model="form.direction" style="width: 84px">
          <el-option label="买入" value="BUY" />
          <el-option label="卖出" value="SELL" />
        </el-select>
      </el-form-item>
      <el-form-item label="价格">
        <!-- 去掉步进按钮，保证 3 位小数（如 4.018）完整显示 -->
        <el-input-number
          v-model="form.price"
          :min="0"
          :precision="3"
          :step="0.01"
          :controls="false"
          placeholder="如 4.018"
          style="width: 104px"
        />
      </el-form-item>
      <el-form-item label="股数">
        <el-input-number
          v-model="form.quantity"
          :min="0"
          :precision="0"
          :step="100"
          :controls="false"
          placeholder="如 20300"
          style="width: 104px"
        />
      </el-form-item>
      <el-form-item label="手续费">
        <el-input-number
          v-model="form.fee"
          :min="0"
          :precision="2"
          :step="0.01"
          :controls="false"
          placeholder="如 5.00"
          style="width: 90px"
        />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="saving" @click="submit">
          {{ editingId ? '保存修改' : '新增流水' }}
        </el-button>
        <el-button v-if="editingId" @click="resetForm">取消</el-button>
      </el-form-item>
    </el-form>

    <div v-if="trades.length" class="ct-list-head">
      <span>已录 {{ trades.length }} 条流水</span>
      <el-button link type="danger" size="small" :loading="clearing" @click="clearAll">清空流水</el-button>
    </div>
    <el-table v-loading="loading" :data="sortedTrades" size="small" border max-height="260" empty-text="暂无流水，先在上方新增或粘贴交割单">
      <el-table-column prop="tradeDate" label="日期" width="104" align="center" />
      <el-table-column label="方向" width="68" align="center">
        <template #default="scope">
          <el-tag :type="scope.row.direction === 'BUY' ? 'danger' : 'success'" size="small" effect="plain">
            {{ scope.row.direction === 'BUY' ? '买入' : '卖出' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="价格" width="88" align="right">
        <template #default="scope">{{ Number(scope.row.price).toFixed(3) }}</template>
      </el-table-column>
      <el-table-column prop="quantity" label="股数" width="82" align="right" />
      <el-table-column label="手续费" width="82" align="right">
        <template #default="scope">{{ Number(scope.row.fee || 0).toFixed(2) }}</template>
      </el-table-column>
      <el-table-column label="操作" min-width="110" align="center">
        <template #default="scope">
          <el-button link type="primary" size="small" @click="editRow(scope.row)">编辑</el-button>
          <el-button link type="danger" size="small" @click="removeRow(scope.row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="ct-import">
      <div class="ct-import-head">
        <span>批量导入（粘贴券商交割单 CSV / TSV）</span>
        <el-button size="small" :loading="parsing" @click="parsePreview">解析预览</el-button>
        <el-button size="small" type="primary" :disabled="!preview.length" :loading="importing" @click="doImport">
          {{ preview.length > 0 ? `导入 ${preview.length} 条` : '确认导入' }}
        </el-button>
      </div>
      <el-input
        v-model="importText"
        type="textarea"
        :rows="5"
        placeholder="支持带表头的交割单，例如：&#10;成交日期	业务名称	成交价格	成交数量	手续费&#10;2026-01-05	证券买入	32.00	400	2.00&#10;2026-03-10	证券卖出	28.00	200	5.00&#10;分红、红利税、利息、转账等非买卖行会自动忽略"
      />
      <div v-if="preview.length" class="ct-preview">
        <el-table :data="preview" size="small" border max-height="180">
          <el-table-column prop="tradeDate" label="日期" width="104" />
          <el-table-column label="方向" width="68" align="center">
            <template #default="scope">{{ scope.row.direction === 'BUY' ? '买入' : '卖出' }}</template>
          </el-table-column>
          <el-table-column label="价格" width="88" align="right">
            <template #default="scope">{{ Number(scope.row.price).toFixed(3) }}</template>
          </el-table-column>
          <el-table-column prop="quantity" label="股数" width="82" align="right" />
          <el-table-column label="手续费" width="82" align="right">
            <template #default="scope">{{ Number(scope.row.fee || 0).toFixed(2) }}</template>
          </el-table-column>
        </el-table>
        <div class="ct-muted">共解析 {{ preview.length }} 条，忽略 {{ skippedCount }} 行（分红/税/利息等）</div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  code: { type: String, default: '' },
  name: { type: String, default: '' },
});
const emit = defineEmits(['update:modelValue', 'updated']);

const visible = computed({
  get: () => props.modelValue,
  set: value => emit('update:modelValue', value),
});

const API = '/api/portfolio';
const loading = ref(false);
const saving = ref(false);
const parsing = ref(false);
const importing = ref(false);
const trades = ref([]);
const pureCost = ref(null);
const editingId = ref(null);
const clearing = ref(false);
const importText = ref('');
const preview = ref([]);
const skippedCount = ref(0);

const today = () => new Date().toISOString().slice(0, 10);

// ---- 同花顺汇总口径（自动保存） ----
const dividendInput = ref(0);
const realizedInput = ref(0);
const savedHint = ref({ dividend: false, realized: false });
const savingField = ref('');
let hintTimers = { dividend: 0, realized: 0 };
const lastSaved = { dividend: 0, realized: 0 };

const hasTrades = computed(() => trades.value.length > 0);

// 流水按「日期倒序 + 同日 id 倒序」展示（最新在上）；核算仍用后端正序移动平均，互不影响
const sortedTrades = computed(() => {
  const list = Array.isArray(trades.value) ? [...trades.value] : [];
  return list.sort((a, b) => {
    const da = String(a?.tradeDate ?? '');
    const db = String(b?.tradeDate ?? '');
    if (da !== db) return da < db ? 1 : -1;
    return (Number(b?.id) || 0) - (Number(a?.id) || 0);
  });
});

// 顶部状态：严格按 pureCost.source / scenario 区分（无流水 ≠ 兜底）
const priceLabel = computed(() => (pureCost.value?.source === 'pending' ? '除息兜底均价' : '纯买均价'));

const statusInfo = computed(() => {
  const pc = pureCost.value;
  if (!pc) return { kind: 'muted', text: '' };
  if (pc.source === 'trades') {
    if (pc.qtyMismatch) {
      const diff = Number(pc.tradeBalanceQty ?? 0) - Number(pc.currentQuantity ?? 0);
      return {
        kind: 'warn',
        text: `流水结余与当前持仓不一致（差 ${diff} 股），请核对是否漏录`,
      };
    }
    return { kind: 'ok', text: '流水与持仓股数一致，按移动平均核算' };
  }
  if (pc.source === 'pending') {
    return { kind: 'muted', text: '尚未录入流水，当前为「除息口径」兜底' };
  }
  // 场景 1：纯持仓（无分红也无卖出）
  if (Number(pc.scenario) === 1) {
    return { kind: 'muted', text: '当前为纯持仓，暂无分红或卖出记录' };
  }
  // 场景 2（只分红）/ 场景 3（只做T）：同花顺汇总公式推导
  return { kind: 'muted', text: '当前按同花顺汇总公式精准推导，无需录入流水' };
});

const fmtMoney = v => Number(v ?? 0).toFixed(2);
const fmtSigned = v => {
  const n = Number(v ?? 0);
  return `${n > 0 ? '+' : n < 0 ? '-' : ''}${Math.abs(n).toFixed(2)}`;
};
const toneOf = v => (Number(v) > 0 ? 'is-up' : Number(v) < 0 ? 'is-down' : '');

function showSaved(field) {
  // 字段名 → 提示键（模板里用 dividend / realized）
  const key = field === 'dividendAmount' ? 'dividend' : 'realized';
  savedHint.value = { ...savedHint.value, [key]: true };
  if (hintTimers[key]) clearTimeout(hintTimers[key]);
  hintTimers[key] = window.setTimeout(() => {
    savedHint.value = { ...savedHint.value, [key]: false };
  }, 2000);
}

async function saveField(field) {
  if (!props.code) return;
  // 有流水时「卖出/做T盈亏」由流水核算，只读不保存
  if (field === 'realizedProfit' && hasTrades.value) return;
  const value = field === 'dividendAmount' ? Number(dividendInput.value || 0) : Number(realizedInput.value || 0);
  const prev = field === 'dividendAmount' ? lastSaved.dividend : lastSaved.realized;
  if (Math.abs(value - prev) < 0.005) return; // 未变化不触发
  if (savingField.value) return;
  savingField.value = field;
  try {
    const resp = await fetch(`${API}/${encodeURIComponent(props.code)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [field]: value }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err?.message || err?.detail || `HTTP ${resp.status}`);
    }
    // PATCH 响应不含 pureCost，重新拉一次流水接口拿实时核算结果
    await reload();
    showSaved(field);
    emit('updated');
  } catch (error) {
    ElMessage.error(`保存失败：${error.message || '请稍后重试'}`);
    dividendInput.value = lastSaved.dividend;
    realizedInput.value = lastSaved.realized;
  } finally {
    savingField.value = '';
  }
}
const form = ref({ tradeDate: today(), direction: 'BUY', price: 0, quantity: 0, fee: 0 });

function applyPayload(data) {
  trades.value = Array.isArray(data?.trades) ? data.trades : [];
  pureCost.value = data?.pureCost || null;
  const pc = pureCost.value;
  lastSaved.dividend = Number(pc?.dividendAmount ?? 0);
  lastSaved.realized = Number(pc?.realizedPnl ?? 0);
  dividendInput.value = lastSaved.dividend;
  // 有流水时展示流水核算出的真实卖出盈亏（只读）
  realizedInput.value = pc?.source === 'trades' ? Number(pc?.sellPnl ?? 0) : lastSaved.realized;
}

async function reload() {
  if (!props.code) return;
  loading.value = true;
  try {
    const resp = await fetch(`${API}/${encodeURIComponent(props.code)}/cost-trades`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    applyPayload(await resp.json());
  } catch (error) {
    ElMessage.error(`读取流水失败：${error.message || '请稍后重试'}`);
  } finally {
    loading.value = false;
  }
}

function resetForm() {
  editingId.value = null;
  form.value = { tradeDate: today(), direction: 'BUY', price: 0, quantity: 0, fee: 0 };
}

function editRow(row) {
  editingId.value = row.id;
  form.value = {
    tradeDate: row.tradeDate,
    direction: row.direction,
    price: Number(row.price),
    quantity: Number(row.quantity),
    fee: Number(row.fee || 0),
  };
}

async function submit() {
  if (!props.code) return;
  if (!form.value.tradeDate) return ElMessage.warning('请选择成交日期');
  if (!form.value.price || form.value.price <= 0) return ElMessage.warning('成交价必须大于 0');
  if (!form.value.quantity || form.value.quantity <= 0) return ElMessage.warning('股数必须大于 0');
  saving.value = true;
  try {
    const url = editingId.value
      ? `${API}/${encodeURIComponent(props.code)}/cost-trades/${editingId.value}`
      : `${API}/${encodeURIComponent(props.code)}/cost-trades`;
    const resp = await fetch(url, {
      method: editingId.value ? 'PATCH' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(form.value),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err?.message || err?.detail || `HTTP ${resp.status}`);
    }
    applyPayload(await resp.json());
    ElMessage.success(editingId.value ? '已保存修改' : '已新增流水');
    resetForm();
    emit('updated');
  } catch (error) {
    ElMessage.error(`保存失败：${error.message || '请稍后重试'}`);
  } finally {
    saving.value = false;
  }
}

async function removeRow(row) {
  try {
    await ElMessageBox.confirm(
      `删除 ${row.tradeDate} ${row.direction === 'BUY' ? '买入' : '卖出'} ${row.quantity} 股？`,
      '删除流水',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    );
  } catch {
    return;
  }
  try {
    const resp = await fetch(`${API}/${encodeURIComponent(props.code)}/cost-trades/${row.id}`, { method: 'DELETE' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    applyPayload(await resp.json());
    ElMessage.success('已删除');
    emit('updated');
  } catch (error) {
    ElMessage.error(`删除失败：${error.message || '请稍后重试'}`);
  }
}

async function clearAll() {
  if (!props.code || !trades.value.length) return;
  try {
    await ElMessageBox.confirm(
      `将删除 ${props.name || props.code} 的全部 ${trades.value.length} 条买卖流水，删除后无法恢复。`,
      '清空流水',
      { type: 'warning', confirmButtonText: '清空', cancelButtonText: '取消' },
    );
  } catch {
    return;
  }
  clearing.value = true;
  try {
    // 仅用既有 DELETE 接口逐条删除，不新增后端接口
    for (const row of [...trades.value]) {
      const resp = await fetch(`${API}/${encodeURIComponent(props.code)}/cost-trades/${row.id}`, {
        method: 'DELETE',
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    }
    await reload();
    ElMessage.success('已清空流水');
    emit('updated');
  } catch (error) {
    ElMessage.error(`清空失败：${error.message || '请稍后重试'}`);
    await reload();
  } finally {
    clearing.value = false;
  }
}

async function parsePreview() {
  if (!importText.value.trim()) return ElMessage.warning('请先粘贴交割单文本');
  if (!props.code) return;
  parsing.value = true;
  try {
    // 解析统一走后端（与正式导入同一套规则），dry_run 只返回预览不写库
    const resp = await fetch(
      `${API}/${encodeURIComponent(props.code)}/cost-trades/import?dry_run=true`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: importText.value }),
      },
    );
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    preview.value = Array.isArray(data.parsed) ? data.parsed : [];
    skippedCount.value = Number(data.skipped || 0);
    if (!preview.value.length) ElMessage.warning('未解析到有效的买卖记录');
  } catch (error) {
    ElMessage.error(`解析失败：${error.message || '请稍后重试'}`);
  } finally {
    parsing.value = false;
  }
}

async function doImport() {
  if (!preview.value.length) return;
  importing.value = true;
  try {
    const resp = await fetch(`${API}/${encodeURIComponent(props.code)}/cost-trades/import`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: importText.value }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    applyPayload(data);
    ElMessage.success(`已导入 ${data.imported} 条，忽略 ${data.skipped} 行`);
    preview.value = [];
    importText.value = '';
    emit('updated');
  } catch (error) {
    ElMessage.error(`导入失败：${error.message || '请稍后重试'}`);
  } finally {
    importing.value = false;
  }
}

watch(
  () => props.code,
  () => {
    resetForm();
    preview.value = [];
    if (props.modelValue) void reload();
  },
);
</script>

<style scoped>
.ct-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 22px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f6f9fc;
  border: 1px solid #e3ecf5;
  margin-bottom: 12px;
}
.ct-summary-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  color: #64748b;
}
.ct-summary-item b {
  font-size: 15px;
  color: #1f3d5c;
  font-variant-numeric: tabular-nums;
}
.ct-warn {
  flex-basis: 100%;
  font-size: 12px;
  color: #b45309;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  border-radius: 6px;
  padding: 4px 8px;
}
.ct-warn-text {
  color: #b45309 !important;
}
.ct-ok {
  flex-basis: 100%;
  font-size: 12px;
  color: #15803d;
}
.ct-muted {
  font-size: 12px;
  color: #94a3b8;
}
.ct-form {
  margin-bottom: 4px;
}
/* ---- 真实收益核算：三账条 + 汇总口径输入 ---- */
.rt-ledger {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 18px;
  margin: -4px 0 10px;
  padding: 7px 12px;
  border-radius: 8px;
  border: 1px dashed #dbe4ee;
  background: #f8fafc;
  font-size: 12px;
  color: #64748b;
}

.rt-ledger-item b {
  margin-left: 2px;
  color: #1f3d5c;
  font-variant-numeric: tabular-nums;
}

.rt-ledger-item b.is-up {
  color: #e34d4d;
}

.rt-ledger-item b.is-down {
  color: #16a34a;
}

.rt-ledger-note {
  padding: 0 6px;
  border-radius: 8px;
  border: 1px solid #fed7aa;
  background: #fff7ed;
  color: #b45309;
  font-size: 11px;
  line-height: 18px;
}

.rt-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid #e3ecf5;
  border-radius: 8px;
  background: #fff;
}

.rt-field {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.rt-label {
  width: 96px;
  color: #33475b;
  font-size: 13px;
}

.rt-tip {
  color: #94a3b8;
  font-size: 11px;
}

.rt-saved {
  color: #16a34a;
  font-size: 11px;
  font-weight: 600;
}

.rt-fade-enter-active,
.rt-fade-leave-active {
  transition: opacity 0.3s ease;
}

.rt-fade-enter-from,
.rt-fade-leave-to {
  opacity: 0;
}

.ct-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 4px 0 6px;
  font-size: 12px;
  color: #64748b;
}

.ct-import {
  margin-top: 16px;
  border-top: 1px dashed #e2e8f0;
  padding-top: 12px;
}
.ct-import-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13px;
  color: #33475b;
}
.ct-preview {
  margin-top: 8px;
}
</style>
