<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="isOpen && backlogItem" class="modal-overlay" @click="close">
        <div class="modal-container" @click.stop>
          <div class="modal-header">
            <h3 class="modal-title">
              {{ mode === 'view' ? t('purchaseOrder.viewTitle') : t('purchaseOrder.createTitle') }}
            </h3>
            <button class="close-button" @click="close" :aria-label="t('common.close')">
              <svg width="20" height="20" viewBox="0 0 20 20" fill="none">
                <path d="M15 5L5 15M5 5L15 15" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
              </svg>
            </button>
          </div>

          <div class="modal-body">
            <div class="item-summary">
              <div>
                <h4 class="item-name">{{ translateProductName(backlogItem.item_name) }}</h4>
                <div class="item-sku">{{ t('purchaseOrder.sku') }}: {{ backlogItem.item_sku }}</div>
              </div>
              <div class="shortage-chip">
                <div class="info-label">{{ t('purchaseOrder.shortage') }}</div>
                <div class="shortage-value">{{ t('purchaseOrder.units', { count: shortage }) }}</div>
              </div>
            </div>

            <!-- Create mode -->
            <form v-if="mode === 'create'" id="po-form" @submit.prevent="submit">
              <div class="form-grid">
                <div class="form-field full">
                  <label class="info-label" for="po-supplier">{{ t('purchaseOrder.supplier') }}</label>
                  <input id="po-supplier" v-model="form.supplier_name" class="form-input" type="text" maxlength="200" required />
                </div>
                <div class="form-field">
                  <label class="info-label" for="po-quantity">{{ t('purchaseOrder.quantity') }}</label>
                  <input id="po-quantity" v-model.number="form.quantity" class="form-input" type="number" min="1" max="1000000" step="1" required />
                </div>
                <div class="form-field">
                  <label class="info-label" for="po-cost">{{ t('purchaseOrder.unitCost') }}</label>
                  <input id="po-cost" v-model.number="form.unit_cost" class="form-input" type="number" min="0" max="1000000" step="0.01" required />
                </div>
                <div class="form-field full">
                  <label class="info-label" for="po-date">{{ t('purchaseOrder.expectedDelivery') }}</label>
                  <input id="po-date" v-model="form.expected_delivery_date" class="form-input" type="date" required />
                </div>
                <div class="form-field full">
                  <label class="info-label" for="po-notes">{{ t('purchaseOrder.notes') }}</label>
                  <textarea id="po-notes" v-model="form.notes" class="form-input" maxlength="2000" :placeholder="t('purchaseOrder.notesPlaceholder')"></textarea>
                </div>
              </div>

              <div class="total-row">
                <div>
                  <div class="info-label">{{ t('purchaseOrder.total') }}</div>
                  <div class="hint">{{ t('purchaseOrder.totalUsdNote') }}</div>
                </div>
                <div class="total-value">{{ formattedTotal }}</div>
              </div>

              <div v-if="submitError" class="error-message" role="alert">
                <div>{{ submitError.message }}</div>
                <div v-if="submitError.detail" class="error-detail">
                  {{ t('purchaseOrder.errorDetail', { detail: submitError.detail }) }}
                </div>
              </div>
            </form>

            <!-- View mode -->
            <template v-else>
              <div v-if="loadingPO" class="state-message">{{ t('purchaseOrder.loadingPO') }}</div>
              <div v-else-if="loadError" class="error-message" role="alert">{{ loadError }}</div>
              <div v-else-if="purchaseOrder" class="info-grid">
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.supplier') }}</div>
                  <div class="info-value">{{ purchaseOrder.supplier_name }}</div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.status') }}</div>
                  <div class="info-value"><span class="badge">{{ statusLabel }}</span></div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.quantity') }}</div>
                  <div class="info-value">{{ t('purchaseOrder.units', { count: purchaseOrder.quantity }) }}</div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.unitCost') }}</div>
                  <div class="info-value">{{ formatMoney(purchaseOrder.unit_cost, 2) }}</div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.total') }}</div>
                  <div class="info-value">{{ formatMoney(purchaseOrder.quantity * purchaseOrder.unit_cost) }}</div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.created') }}</div>
                  <div class="info-value">{{ formatDate(purchaseOrder.created_date) }}</div>
                </div>
                <div class="info-item">
                  <div class="info-label">{{ t('purchaseOrder.expectedDelivery') }}</div>
                  <div class="info-value">{{ formatDate(purchaseOrder.expected_delivery_date) }}</div>
                </div>
                <div class="info-item" style="grid-column: 1 / -1;">
                  <div class="info-label">{{ t('purchaseOrder.notes') }}</div>
                  <div class="info-value notes">{{ purchaseOrder.notes || '-' }}</div>
                </div>
              </div>
            </template>
          </div>

          <div class="modal-footer">
            <button type="button" class="btn-secondary" @click="close">
              {{ mode === 'view' ? t('common.close') : t('common.cancel') }}
            </button>
            <button
              v-if="mode === 'create'"
              type="submit"
              form="po-form"
              class="btn-primary"
              :disabled="!isValid || submitting"
            >
              {{ submitting ? t('purchaseOrder.submitting') : t('purchaseOrder.submit') }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

const props = defineProps({
  isOpen: { type: Boolean, default: false },
  backlogItem: { type: Object, default: null },
  mode: { type: String, default: 'create', validator: (v) => ['create', 'view'].includes(v) }
})

const emit = defineEmits(['close', 'po-created'])

const DEFAULT_DELIVERY_DAYS = 14
const MAX_QTY = 1000000
const MAX_COST = 1000000
const MAX_NOTES = 2000

const form = reactive({
  supplier_name: '',
  quantity: 1,
  unit_cost: null,
  expected_delivery_date: '',
  notes: ''
})
const submitting = ref(false)
const submitError = ref(null)

const purchaseOrder = ref(null)
const loadingPO = ref(false)
const loadError = ref(null)

// Incremented on every (re)open so responses from a previous open/item are ignored
let requestToken = 0

const shortage = computed(() => {
  if (!props.backlogItem) return 0
  return Math.max(0, props.backlogItem.quantity_needed - props.backlogItem.quantity_available)
})

// Local-date YYYY-MM-DD (toISOString would shift the day for non-UTC timezones)
const toDateInputValue = (date) => {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

const isValidDateString = (value) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return false
  const date = new Date(`${value}T00:00:00`)
  return !isNaN(date.getTime()) && toDateInputValue(date) === value // rejects e.g. 2026-02-31
}

// v-model.number yields '' for empty input, so check the type explicitly
const isValid = computed(() => {
  const qty = form.quantity
  const cost = form.unit_cost
  return (
    form.supplier_name.trim().length > 0 &&
    typeof qty === 'number' && Number.isInteger(qty) && qty >= 1 && qty <= MAX_QTY &&
    typeof cost === 'number' && Number.isFinite(cost) && cost >= 0 && cost <= MAX_COST &&
    isValidDateString(form.expected_delivery_date) &&
    form.notes.length <= MAX_NOTES
  )
})

const total = computed(() => {
  const qty = typeof form.quantity === 'number' ? form.quantity : 0
  const cost = typeof form.unit_cost === 'number' ? form.unit_cost : 0
  return qty * cost
})

// Amounts are USD at the source; formatCurrency converts for the JPY locale
const formatMoney = (amount, decimals = 0) => {
  const n = Number(amount)
  if (!Number.isFinite(n)) return '-'
  return decimals > 0
    ? formatCurrencyWithDecimals(n, currentCurrency.value, decimals)
    : formatCurrency(n, currentCurrency.value)
}

const formattedTotal = computed(() => formatMoney(total.value, 2))

const formatDate = (value) => {
  if (!value) return '-'
  // Date-only strings are parsed as local midnight to avoid off-by-one-day display
  const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value)
  if (isNaN(date.getTime())) return '-'
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric', month: 'long', day: 'numeric'
  })
}

const statusLabel = computed(() => {
  const status = purchaseOrder.value?.status
  if (!status) return '-'
  const key = `purchaseOrder.statusValues.${status}`
  const label = t(key)
  return label === key ? status : label // fall back to the raw status for unknown values
})

const resetForm = () => {
  const due = new Date()
  due.setDate(due.getDate() + DEFAULT_DELIVERY_DAYS)
  form.supplier_name = ''
  form.quantity = shortage.value >= 1 ? shortage.value : 1
  form.unit_cost = null
  form.expected_delivery_date = toDateInputValue(due)
  form.notes = ''
  submitting.value = false
  submitError.value = null
}

const loadPO = async (token) => {
  purchaseOrder.value = null
  loadError.value = null
  loadingPO.value = true
  try {
    const po = await api.getPurchaseOrderByBacklogItem(props.backlogItem.id)
    if (token !== requestToken) return // modal was reopened/closed; stale response
    purchaseOrder.value = po
  } catch (err) {
    if (token !== requestToken) return
    console.error('Failed to load purchase order:', err)
    loadError.value = err?.response?.status === 404 ? t('purchaseOrder.notFound') : t('purchaseOrder.loadError')
  } finally {
    if (token === requestToken) loadingPO.value = false
  }
}

// (Re)initialise whenever the modal opens or is pointed at a different item/mode
watch(
  () => [props.isOpen, props.backlogItem?.id, props.mode],
  ([open]) => {
    requestToken++
    if (!open || !props.backlogItem) return
    if (props.mode === 'view') {
      loadPO(requestToken)
    } else {
      resetForm()
    }
  },
  { immediate: true }
)

const submit = async () => {
  if (!isValid.value || submitting.value) return
  const token = requestToken
  submitting.value = true
  submitError.value = null
  try {
    const notes = form.notes.trim()
    const po = await api.createPurchaseOrder({
      backlog_item_id: props.backlogItem.id,
      supplier_name: form.supplier_name.trim(),
      quantity: form.quantity,
      unit_cost: form.unit_cost,
      expected_delivery_date: form.expected_delivery_date,
      ...(notes ? { notes } : {})
    })
    // The PO exists server-side regardless, so always notify the parent
    emit('po-created', po)
  } catch (err) {
    console.error('Failed to create purchase order:', err)
    if (token !== requestToken) return // modal reopened meanwhile; don't show stale error
    const status = err?.response?.status
    const detail = err?.response?.data?.detail
    submitError.value = {
      message: status === 409
        ? t('purchaseOrder.alreadyExists')
        : status === 404 ? t('purchaseOrder.notFound') : t('purchaseOrder.createError'),
      // 422 detail is an array of objects; flatten to readable text
      detail: Array.isArray(detail)
        ? detail.map((d) => d?.msg || JSON.stringify(d)).join('; ')
        : typeof detail === 'string' ? detail : ''
    }
  } finally {
    if (token === requestToken) submitting.value = false
  }
}

const close = () => {
  emit('close')
}
</script>

<style scoped>
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 2000;
  padding: 1rem;
}

.modal-container {
  background: white;
  border-radius: 12px;
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.15);
  max-width: 700px;
  width: 100%;
  max-height: 90vh;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 1.5rem;
  border-bottom: 1px solid #e2e8f0;
}

.modal-title {
  font-size: 1.25rem;
  font-weight: 700;
  color: #0f172a;
  letter-spacing: -0.025em;
}

.close-button {
  background: none;
  border: none;
  color: #64748b;
  cursor: pointer;
  padding: 0.5rem;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  transition: all 0.15s ease;
}

.close-button:hover {
  background: #f1f5f9;
  color: #0f172a;
}

.modal-body {
  flex: 1;
  overflow-y: auto;
  padding: 2rem;
}

.shortage-header {
  display: flex;
  align-items: center;
  gap: 1.25rem;
  padding-bottom: 1.5rem;
  border-bottom: 1px solid #e2e8f0;
  margin-bottom: 1.5rem;
}

.shortage-icon {
  width: 64px;
  height: 64px;
  background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  flex-shrink: 0;
}

.shortage-title-section {
  flex: 1;
  min-width: 0;
}

.item-name {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
  margin: 0 0 0.5rem 0;
}

.item-sku {
  font-size: 0.875rem;
  color: #64748b;
  font-family: 'Monaco', 'Courier New', monospace;
}

.priority-badge {
  padding: 0.5rem 1rem;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.025em;
  flex-shrink: 0;
}

.priority-badge.high {
  background: #fecaca;
  color: #991b1b;
}

.priority-badge.medium {
  background: #fed7aa;
  color: #92400e;
}

.priority-badge.low {
  background: #dbeafe;
  color: #1e40af;
}

.shortage-summary {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 1rem;
  margin-bottom: 2rem;
}

.summary-card {
  padding: 1.25rem;
  border-radius: 10px;
  border: 2px solid;
}

.summary-card.danger {
  border-color: #fecaca;
  background: #fef2f2;
}

.summary-card.warning {
  border-color: #fed7aa;
  background: #fffbeb;
}

.summary-label {
  font-size: 0.813rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748b;
  margin-bottom: 0.5rem;
}

.summary-value {
  font-size: 1.875rem;
  font-weight: 700;
  color: #0f172a;
}

.summary-card.danger .summary-value {
  color: #dc2626;
}

.summary-card.warning .summary-value {
  color: #f59e0b;
}

.info-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 1.5rem;
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.info-label {
  font-size: 0.813rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748b;
}

.info-value {
  font-size: 0.938rem;
  color: #0f172a;
  font-weight: 500;
}

.info-value.order-id,
.info-value.sku {
  font-family: 'Monaco', 'Courier New', monospace;
  color: #2563eb;
}

.modal-footer {
  padding: 1.5rem;
  border-top: 1px solid #e2e8f0;
  display: flex;
  justify-content: flex-end;
  gap: 0.75rem;
}

.btn-secondary {
  padding: 0.625rem 1.25rem;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-weight: 500;
  font-size: 0.875rem;
  color: #334155;
  cursor: pointer;
  transition: all 0.15s ease;
  font-family: inherit;
}

.btn-secondary:hover {
  background: #e2e8f0;
  border-color: #cbd5e1;
}

/* Modal transition animations */
.modal-enter-active,
.modal-leave-active {
  transition: opacity 0.2s ease;
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;
}

.modal-enter-active .modal-container,
.modal-leave-active .modal-container {
  transition: transform 0.2s ease;
}

.modal-enter-from .modal-container,
.modal-leave-to .modal-container {
  transform: scale(0.95);
}

.item-summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.25rem;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  margin-bottom: 1.5rem;
}

.item-summary .item-name {
  font-size: 1.125rem;
  margin: 0 0 0.25rem 0;
}

.shortage-chip {
  text-align: right;
  flex-shrink: 0;
}

.shortage-chip .shortage-value {
  font-size: 1.25rem;
  font-weight: 700;
  color: #dc2626;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 1.25rem;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.form-field.full {
  grid-column: 1 / -1;
}

.form-input {
  padding: 0.625rem 0.75rem;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 0.938rem;
  font-family: inherit;
  color: #0f172a;
  background: white;
}

.form-input:focus {
  outline: none;
  border-color: #64748b;
  box-shadow: 0 0 0 3px rgba(100, 116, 139, 0.15);
}

textarea.form-input {
  resize: vertical;
  min-height: 72px;
}

.hint {
  font-size: 0.75rem;
  color: #64748b;
}

.total-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-top: 1.5rem;
  padding-top: 1rem;
  border-top: 1px solid #e2e8f0;
}

.total-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.error-message {
  margin-top: 1rem;
  padding: 0.75rem 1rem;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  color: #991b1b;
  font-size: 0.875rem;
}

.error-detail {
  margin-top: 0.25rem;
  color: #b91c1c;
}

.state-message {
  padding: 2rem 0;
  text-align: center;
  color: #64748b;
}

.badge {
  display: inline-block;
  padding: 0.25rem 0.75rem;
  border-radius: 6px;
  font-size: 0.813rem;
  font-weight: 600;
  background: #fef3c7;
  color: #92400e;
}

.info-value.notes {
  white-space: pre-wrap;
  word-break: break-word;
}

.btn-primary {
  padding: 0.625rem 1.25rem;
  background: #0f172a;
  border: 1px solid #0f172a;
  border-radius: 8px;
  font-weight: 500;
  font-size: 0.875rem;
  color: white;
  cursor: pointer;
  font-family: inherit;
  transition: all 0.15s ease;
}

.btn-primary:hover:not(:disabled) {
  background: #1e293b;
}

.btn-primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

@media (max-width: 560px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
