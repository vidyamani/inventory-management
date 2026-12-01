<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div class="card budget-card">
      <label class="budget-label" for="restock-budget">{{ t('restocking.budgetLabel') }}</label>
      <div class="budget-control">
        <input
          id="restock-budget"
          v-model.number="budget"
          type="range"
          min="0"
          max="60000"
          step="500"
          class="budget-slider"
        />
        <span class="budget-value">{{ formatCurrency(budget, currentCurrency) }}</span>
      </div>
      <p class="filters-note">{{ t('restocking.filtersNote') }}</p>
    </div>

    <div v-if="loading && !result" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else-if="result">
      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.summary.budget') }}</div>
          <div class="stat-value">{{ formatCurrencyWithDecimals(result.budget, currentCurrency, 2) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.summary.recommendedTotal') }}</div>
          <div class="stat-value">{{ formatCurrencyWithDecimals(result.total_cost, currentCurrency, 2) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.summary.remaining') }}</div>
          <div class="stat-value">{{ formatCurrencyWithDecimals(result.remaining_budget, currentCurrency, 2) }}</div>
        </div>
      </div>

      <div v-if="orderConfirmation" class="order-banner">
        <span>
          {{ t('restocking.success', {
            orderNumber: orderConfirmation.order_number,
            total: formatCurrencyWithDecimals(orderConfirmation.total_cost, currentCurrency, 2),
            date: formatDate(orderConfirmation.expected_delivery)
          }) }}
        </span>
        <router-link to="/orders" class="banner-link">{{ t('restocking.viewInOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="error">
        {{ submitError }}
        <div v-if="submitDetail" class="error-detail">{{ submitDetail }}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ result.items.length }})</h3>
          <button
            class="place-order-btn"
            :disabled="result.items.length === 0 || loading || pending || submitting || orderPlaced"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="result.items.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else :class="['table-container', { stale: pending }]">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.forecastGap') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in result.items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>
                  <div>{{ translateProductName(item.item_name) }}</div>
                  <div class="reason">{{ formatReason(item) }}</div>
                </td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`restocking.trend.${item.trend}`) }}</span>
                </td>
                <td>{{ formatGap(item) }}</td>
                <td>{{ item.quantity.toLocaleString() }}</td>
                <td>{{ formatCurrencyWithDecimals(item.unit_cost, currentCurrency, 2) }}</td>
                <td><strong>{{ formatCurrencyWithDecimals(item.line_total, currentCurrency, 2) }}</strong></td>
                <td>{{ t('restocking.leadTimeDays', { days: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, currentLocale, translateProductName } = useI18n()

    // NOTE: Global filters (FilterBar) intentionally do not apply on this page:
    // demand forecasts have no warehouse/category dimension.

    // Budget is always kept in USD; only display converts via formatCurrency
    const budget = ref(15000)
    const result = ref(null)
    const loading = ref(true)
    const error = ref(null)
    const submitting = ref(false)
    const submitError = ref(null)
    const orderConfirmation = ref(null)
    // True from a budget change until the latest reload settles; recommendations are stale meanwhile
    const pending = ref(false)
    // Set after a successful order to block identical resubmission until recommendations change
    const orderPlaced = ref(false)
    const submitDetail = ref(null)
    // Whether the budget changed since the order was placed
    let budgetChangedSincePlaced = false

    let debounceTimer = null
    let requestSeq = 0

    const loadRecommendations = async () => {
      // Each request gets an id; a slow earlier response must not overwrite a newer one
      const seq = ++requestSeq
      loading.value = true
      error.value = null
      try {
        const data = await api.getRestockRecommendations(budget.value)
        if (seq !== requestSeq) return
        result.value = data
        // New recommendations replace the ones that were ordered, so ordering is allowed again
        if (budgetChangedSincePlaced) {
          orderPlaced.value = false
          orderConfirmation.value = null
          budgetChangedSincePlaced = false
        }
      } catch (err) {
        if (seq !== requestSeq) return
        error.value = t('restocking.loadError') + ': ' + err.message
      } finally {
        // Only the latest request controls the loading flag
        if (seq === requestSeq) {
          loading.value = false
          pending.value = false
        }
      }
    }

    // Debounce slider changes so dragging doesn't fire a request per step
    watch(budget, () => {
      pending.value = true
      if (orderPlaced.value) budgetChangedSincePlaced = true
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(loadRecommendations, 300)
    })

    const placeOrder = async () => {
      if (!result.value || result.value.items.length === 0) return
      submitting.value = true
      submitError.value = null
      submitDetail.value = null
      orderConfirmation.value = null
      try {
        // Send the budget the recommendations were computed for, not the live slider value
        orderConfirmation.value = await api.createRestockOrder({
          budget: result.value.budget,
          items: result.value.items.map(i => ({ sku: i.item_sku, quantity: i.quantity }))
        })
        orderPlaced.value = true
        budgetChangedSincePlaced = false
      } catch (err) {
        // Localized message; the server's English detail (a string only for simple errors,
        // an array for validation errors) is shown as secondary text when available
        submitError.value = err.response?.status === 400 ? t('restocking.rejected') : t('restocking.error')
        const detail = err.response?.data?.detail
        submitDetail.value = typeof detail === 'string' ? detail : null
      } finally {
        submitting.value = false
      }
    }

    // Build a localized reason from the backend's reason_code (item.reason is English-only)
    const formatReason = (item) => {
      const gap = Math.max(item.forecasted_demand - item.current_demand, 0)
      let text = item.reason_code === 'min_batch'
        ? t('restocking.reasonMinBatch', { qty: item.wanted_quantity.toLocaleString() })
        : t('restocking.reasonForecastGap', { gap: gap.toLocaleString() })
      if (item.partial) {
        text += ` (${t('restocking.reasonPartial', {
          quantity: item.quantity.toLocaleString(),
          wanted: item.wanted_quantity.toLocaleString()
        })})`
      }
      return text
    }

    // Positive gaps get an explicit "+" sign
    const formatGap = (item) => {
      const gap = item.forecasted_demand - item.current_demand
      return gap > 0 ? `+${gap.toLocaleString()}` : gap.toLocaleString()
    }

    const formatDate = (dateString) => {
      const date = new Date(dateString)
      if (isNaN(date.getTime())) return '-'
      return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
        year: 'numeric',
        month: 'short',
        day: 'numeric'
      })
    }

    onMounted(loadRecommendations)
    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t,
      currentCurrency,
      translateProductName,
      formatCurrency,
      formatCurrencyWithDecimals,
      budget,
      result,
      loading,
      error,
      submitting,
      submitError,
      submitDetail,
      pending,
      orderPlaced,
      formatReason,
      orderConfirmation,
      placeOrder,
      formatGap,
      formatDate
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-label {
  display: block;
  font-size: 0.875rem;
  font-weight: 600;
  color: #0f172a;
  margin-bottom: 0.75rem;
}

.budget-control {
  display: flex;
  align-items: center;
  gap: 1rem;
}

.budget-slider {
  flex: 1;
}

.budget-value {
  min-width: 110px;
  text-align: right;
  font-size: 1.25rem;
  font-weight: 700;
  color: #0f172a;
}

.filters-note {
  margin: 0.75rem 0 0;
  font-size: 0.813rem;
  color: #64748b;
}

.reason {
  font-size: 0.75rem;
  color: #64748b;
  margin-top: 0.125rem;
}

.stale {
  opacity: 0.5;
  transition: opacity 0.15s;
}

.error-detail {
  margin-top: 0.25rem;
  font-size: 0.75rem;
  opacity: 0.8;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.place-order-btn {
  padding: 0.5rem 1rem;
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  font-weight: 500;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.order-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: 0.875rem 1.25rem;
  margin-bottom: 1.5rem;
  background: #d1fae5;
  color: #065f46;
  border: 1px solid #a7f3d0;
  border-radius: 8px;
}

.banner-link {
  color: #065f46;
  font-weight: 600;
  text-decoration: underline;
  white-space: nowrap;
}
</style>
