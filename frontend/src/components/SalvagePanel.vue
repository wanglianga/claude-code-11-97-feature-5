<template>
  <div class="panel">
    <h2>残值出售与实物交接 <span class="muted" style="font-weight:400">（理赔赔付不自动转移实物：先授权、再竞价、成交收款、提货交接、清算）</span></h2>
    <div v-if="!board" class="muted">加载残值数据中…</div>
    <template v-else>
      <!-- 总览 -->
      <div class="grid-3">
        <div class="money-card sub-card"><div class="v">¥{{ board.summary.offset_total }}</div><div class="k">残值冲减未付赔款（累计）</div></div>
        <div class="money-card sub-card"><div class="v" style="color:var(--primary)">¥{{ board.summary.owner_return_total }}</div><div class="k">业主返还事项金额（结清不回写历史赔款）</div></div>
        <div class="money-card sub-card"><div class="v" style="color:var(--warn)">¥{{ board.summary.buyer_refund_total }}</div><div class="k">买方退款事项金额（解约）</div></div>
      </div>

      <!-- 成交规则比较 -->
      <div class="sub-card">
        <h3 style="margin-top:0">成交规则比较（不要求两种规则同价；需向客户说明等待范围）</h3>
        <p class="alert alert-info" style="margin:6px 0">{{ board.award_options.recommendation }}</p>
        <div class="grid-2">
          <div>
            <strong>① 单件分别成交（separate）</strong>
            <p class="muted" style="margin:4px 0">{{ board.award_options.separate_plan.customer_wait_scope }}</p>
            <table>
              <thead><tr><th>标的</th><th>底价</th><th>最高有效报价</th><th>就绪</th><th>阻塞原因</th></tr></thead>
              <tbody>
                <tr v-for="l in board.award_options.separate_plan.lines" :key="l.asset_code">
                  <td>{{ l.asset_code }} {{ l.asset_title }}</td>
                  <td class="num">¥{{ l.reserve_price }}</td>
                  <td class="num">¥{{ l.best_amount }}（#{{ l.best_bid_id }}）</td>
                  <td><span :class="l.ready ? 'tag tag-green' : 'tag tag-amber'">{{ l.ready ? '可成交' : '受阻' }}</span></td>
                  <td class="muted">{{ l.blockers.join('；') || '—' }}</td>
                </tr>
                <tr v-if="!board.award_options.separate_plan.lines.length"><td colspan="5" class="muted">暂无单件报价</td></tr>
              </tbody>
            </table>
            <p class="muted">当前可成交合计：<strong>¥{{ board.award_options.separate_plan.ready_total }}</strong>（就绪一件即可先交付一件，但错过组合溢价）</p>
          </div>
          <div>
            <strong>② 不可拆打包统一清算（bundle）</strong>
            <p class="muted" style="margin:4px 0">{{ board.award_options.bundle_plans.customer_wait_scope }}</p>
            <table>
              <thead><tr><th>报价</th><th>标的</th><th>金额</th><th>就绪</th><th>阻塞原因</th></tr></thead>
              <tbody>
                <tr v-for="l in board.award_options.bundle_plans.lines" :key="l.bid_id">
                  <td>#{{ l.bid_id }} {{ l.buyer_name }}</td>
                  <td>{{ l.asset_codes.join('+') }}（底价合计 ¥{{ l.reserve_sum }}）</td>
                  <td class="num">¥{{ l.amount }}</td>
                  <td><span :class="l.ready ? 'tag tag-green' : 'tag tag-amber'">{{ l.ready ? '可成交' : '整包暂停' }}</span></td>
                  <td class="muted">{{ l.blockers.join('；') || '—' }}</td>
                </tr>
                <tr v-if="!board.award_options.bundle_plans.lines.length"><td colspan="5" class="muted">暂无打包报价</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- 标的登记 -->
      <details v-if="auth.isSalvageOfficer" class="sub-card">
        <summary style="cursor:pointer; font-weight:600">＋ 残值专员逐件登记标的（权属 / 底价 / 可提取时段 / 查验占用 / 出售资格）</summary>
        <div class="grid-2" style="margin-top:10px">
          <label class="field">标的编号<input v-model="assetForm.code" placeholder="如 D" /></label>
          <label class="field">标的名称<input v-model="assetForm.title" /></label>
          <label class="field">权属业主<input v-model="assetForm.owner_name" /></label>
          <label class="field">最低回收价（底价）<input v-model="assetForm.min_recovery_price" type="number" /></label>
          <label class="field">可提取时段<input v-model="assetForm.pickup_window" placeholder="如 工作日 09:00-17:00" /></label>
          <label class="field">出售资格
            <select v-model="assetForm.eligibility">
              <option value="eligible">eligible 已释放可普通出售</option>
              <option value="inspection_held">inspection_held 仍用于责任查验</option>
              <option value="title_disputed">title_disputed 权属争议</option>
              <option value="not_for_sale">not_for_sale 不具备出售资格</option>
            </select>
          </label>
        </div>
        <label class="field">权属登记说明<input v-model="assetForm.title_note" /></label>
        <button @click="registerAsset">登记标的</button>
      </details>

      <!-- 标的与授权 -->
      <h3>标的、权属与业主处置授权</h3>
      <table>
        <thead>
          <tr><th>标的</th><th>权属/业主</th><th>底价</th><th>可提取时段</th><th>出售资格</th><th>处置授权</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="a in board.assets" :key="a.id">
            <td><strong>{{ a.code }}</strong> {{ a.title }}<div class="muted">{{ a.title_note }}</div></td>
            <td>{{ a.owner_name }}<span v-if="a.occupied" class="tag tag-blue" style="margin-left:6px">已被成交占用</span></td>
            <td class="num">¥{{ a.min_recovery_price }}</td>
            <td>{{ a.pickup_window || '—' }}</td>
            <td>
              <span class="tag" :class="eligTag(a.eligibility).cls">{{ eligTag(a.eligibility).text }}</span>
              <select v-if="auth.isSalvageOfficer" :value="a.eligibility" @change="changeEligibility(a, $event)" style="margin-top:6px">
                <option value="eligible">释放为可出售</option>
                <option value="inspection_held">继续责任查验</option>
                <option value="title_disputed">权属争议</option>
                <option value="not_for_sale">不可普通出售</option>
              </select>
            </td>
            <td>
              <span class="tag" :class="authzTag(a.authorization.status).cls">{{ authzTag(a.authorization.status).text }}</span>
              <div v-if="a.authorization.withdraw_note" class="muted">撤回：{{ a.authorization.withdraw_note }}</div>
            </td>
            <td>
              <template v-if="auth.isReporter">
                <button v-if="a.authorization.status !== 'authorized'" @click="grantAuth(a)">出具处置授权</button>
                <button v-else class="danger" @click="withdrawAuth(a)">撤回授权（未成交可撤）</button>
              </template>
              <span v-else class="muted">业主本人操作</span>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 买方模拟报价入口 -->
      <details v-if="auth.isSalvageOfficer" class="sub-card" style="margin-top:12px">
        <summary style="cursor:pointer; font-weight:600">＋ 本地模拟买方报价入口（含截止时间、标的清单、不可拆条件、提取承诺）</summary>
        <div class="grid-2" style="margin-top:10px">
          <label class="field">买方名称<input v-model="bidForm.buyer_name" placeholder="如 周收购" /></label>
          <label class="field">报价类型
            <select v-model="bidForm.kind">
              <option value="single">single 单件（仅一个标的，可分别成交）</option>
              <option value="bundle">bundle 不可拆打包（至少两个标的，统一清算）</option>
            </select>
          </label>
          <label class="field">报价金额（元）<input v-model="bidForm.amount" type="number" /></label>
          <label class="field">报价有效期（分钟，截止后不得确认）<input v-model="bidForm.expires_in_minutes" type="number" min="1" /></label>
        </div>
        <label class="field">所含标的（打包时整组不可拆分）
          <select multiple v-model="bidForm.asset_codes" style="height:90px">
            <option v-for="a in board.assets" :key="a.id" :value="a.code">{{ a.code }} {{ a.title }}（底价 ¥{{ a.min_recovery_price }}）</option>
          </select>
        </label>
        <label class="field">不可拆包条件<input v-model="bidForm.indivisible_note" placeholder="打包报价必填，如 整组提货、不接受拆包" /></label>
        <label class="field">提取承诺<input v-model="bidForm.pickup_commitment" placeholder="如 按预约时段自行搬运并清理现场" /></label>
        <button @click="submitBid">提交买方报价</button>
      </details>

      <!-- 报价列表与中标确认 -->
      <h3>买方报价与中标确认 <span class="muted" style="font-weight:400">（过期报价不得确认；中标集合不能重复占用任何标的）</span></h3>
      <div v-if="auth.isSalvageOfficer" class="inline-form" style="margin-bottom:8px">
        <button @click="awardSelected">确认所选报价成交</button>
        <span class="muted">勾选本次统一中标的报价：单件各一笔，或一笔打包；同标的只能出现在一笔中。</span>
      </div>
      <table>
        <thead>
          <tr><th>选</th><th>#</th><th>买方</th><th>类型</th><th>标的</th><th class="num">金额</th><th>截止时间</th><th>状态</th><th>条件/承诺</th></tr>
        </thead>
        <tbody>
          <tr v-for="b in board.bids" :key="b.id">
            <td><input v-if="b.status === 'submitted'" type="checkbox" :value="b.id" v-model="awardIds" style="width:auto" /></td>
            <td>{{ b.id }}</td>
            <td>{{ b.buyer_name }}</td>
            <td>{{ BID_KIND[b.kind] }}</td>
            <td>{{ b.assets.map((x) => x.asset_code).join('+') }}</td>
            <td class="num">¥{{ b.amount }}</td>
            <td :class="b.is_expired ? 'tag-red' : ''">{{ fmt(b.expires_at) }}</td>
            <td><span class="tag" :class="bidTag(b.status).cls">{{ bidTag(b.status).text }}</span><div v-if="b.expire_reason" class="muted">{{ b.expire_reason }}</div></td>
            <td class="muted">{{ b.indivisible_note || '—' }}<br />{{ b.pickup_commitment || '—' }}</td>
          </tr>
          <tr v-if="!board.bids.length"><td colspan="9" class="muted">暂无报价。</td></tr>
        </tbody>
      </table>

      <!-- 成交单：收款 / 提货凭证 / 交接 -->
      <h3>成交单：收款、预约提取与实物交接</h3>
      <div v-for="s in board.sales" :key="s.id" class="sub-card">
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
          <strong>成交单 #{{ s.id }}</strong>
          <span class="tag tag-purple">{{ BID_KIND[s.kind] }}（规则 {{ s.award_rule }}）</span>
          <span class="tag" :class="saleTag(s.status).cls">{{ saleTag(s.status).text }}</span>
          <span>{{ s.buyer_name }}</span><span class="num">¥{{ s.amount }}</span>
          <span class="tag tag-gray">标的 {{ s.assets.map((x) => x.asset_code).join('+') }}</span>
          <span v-if="s.pickup_voucher_no" class="tag tag-blue">提货凭证 {{ s.pickup_voucher_no }}</span>
        </div>
        <p class="muted" style="margin:6px 0">{{ s.rule_note }}</p>
        <table v-if="s.allocations.length" style="margin:6px 0">
          <thead><tr><th>清算去向</th><th>金额</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="(al, i) in s.allocations" :key="i">
              <td>{{ al.kind === 'offset_indemnity' ? '冲减未付赔款' : '业主返还事项 #' + al.return_id }}</td>
              <td class="num">¥{{ al.amount }}</td><td class="muted">{{ al.note }}</td>
            </tr>
          </tbody>
        </table>

        <div v-if="auth.isSalvageOfficer" class="inline-form" style="margin-top:6px">
          <button v-if="s.status === 'awarded'" @click="receivePayment(s)">登记收款（防重复支付）</button>
          <template v-if="s.status === 'payment_received'">
            <label class="field" style="flex:0 0 260px">提取预约时段<input v-model="pickupForm[s.id]" placeholder="如 2026-12-02 10:00" /></label>
            <button @click="schedulePickup(s)">预约提取并签发凭证</button>
          </template>
          <button v-if="s.status === 'pickup_scheduled'" @click="handover(s)">核验交接（终态）</button>
          <button v-if="['awarded', 'payment_received', 'pickup_scheduled'].includes(s.status)" class="danger" @click="cancelSale(s)">双方同意解约</button>
        </div>
        <div v-if="s.cancel_reason" class="alert alert-warn" style="margin-top:6px">解约原因：{{ s.cancel_reason }}</div>
        <div v-if="s.handed_over_at" class="alert alert-ok" style="margin-top:6px">已于 {{ fmt(s.handed_over_at) }} 完成交接：{{ s.handover_note }}（不因后续更高报价撤销）</div>
        <div class="event-log" style="margin-top:6px">
          <div v-for="(e, i) in s.events" :key="i">· {{ fmt(e.created_at) }} 【{{ e.event_type }}】{{ e.detail }}</div>
        </div>
      </div>
      <div v-if="!board.sales.length" class="muted">暂无成交单。</div>

      <!-- 返还事项 -->
      <h3>返还 / 退款事项</h3>
      <table>
        <thead><tr><th>#</th><th>类型</th><th>金额</th><th>状态</th><th>原因</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="r in board.returns" :key="r.id">
            <td>{{ r.id }}</td><td>{{ RETURN_KIND[r.kind] }}</td><td class="num">¥{{ r.amount }}</td>
            <td><span class="tag" :class="returnTag(r.status).cls">{{ returnTag(r.status).text }}</span></td>
            <td class="muted">{{ r.reason }}</td>
            <td><button v-if="auth.isSalvageOfficer && r.status === 'open'" @click="settleReturn(r)">登记办结</button><span v-else class="muted">—</span></td>
          </tr>
          <tr v-if="!board.returns.length"><td colspan="6" class="muted">暂无返还事项。</td></tr>
        </tbody>
      </table>
    </template>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import api from '../api'
import { useAuthStore } from '../store'
import {
  ASSET_ELIGIBILITY, AUTHORIZATION_STATUS, BID_KIND, BID_STATUS,
  RETURN_KIND, RETURN_STATUS, SALE_STATUS, tag,
} from '../labels'

const props = defineProps({ claim: Object })
const emit = defineEmits(['changed', 'error'])
const auth = useAuthStore()
const board = ref(null)
const awardIds = ref([])

const assetForm = reactive({ code: '', title: '', owner_name: '张报案', title_note: '', min_recovery_price: '', pickup_window: '', eligibility: 'eligible' })
const bidForm = reactive({ buyer_name: '', kind: 'single', amount: '', asset_codes: [], expires_in_minutes: 60, indivisible_note: '', pickup_commitment: '' })
const pickupForm = reactive({})

const eligTag = (k) => tag(ASSET_ELIGIBILITY, k)
const authzTag = (k) => tag(AUTHORIZATION_STATUS, k)
const bidTag = (k) => tag(BID_STATUS, k)
const saleTag = (k) => tag(SALE_STATUS, k)
const returnTag = (k) => tag(RETURN_STATUS, k)
const fmt = (s) => (s ? s.replace('T', ' ').slice(0, 16) : '—')

async function load() {
  const { data } = await api.get(`/claims/${props.claim.id}/salvage`)
  board.value = data
}
watch(() => props.claim.id, load)
onMounted(load)

async function call(fn) {
  try { await fn(); await load(); emit('changed') } catch (e) { emit('error', e.message) }
}
function registerAsset() {
  call(() => api.post(`/claims/${props.claim.id}/salvage/assets`, {
    ...assetForm,
    min_recovery_price: String(assetForm.min_recovery_price || 0),
    inspection_held: assetForm.eligibility === 'inspection_held',
  }))
}
function changeEligibility(a, ev) {
  const eligibility = ev.target.value
  const note = eligibility === 'eligible' ? '查验结束/权属明确，释放出售资格' : '调整出售资格'
  call(() => api.post(`/salvage/assets/${a.id}/eligibility`, { eligibility, note }))
}
function grantAuth(a) {
  call(() => api.post(`/salvage/assets/${a.id}/authorization`, { scope_note: '同意残值公开竞价处置', granted_by_name: auth.user?.display_name || '张报案' }))
}
function withdrawAuth(a) {
  const note = window.prompt('请填写撤回原因（仅未成交标的可撤回）')
  if (note === null) return
  call(() => api.post(`/salvage/assets/${a.id}/authorization/withdraw`, { withdraw_note: note }))
}
function submitBid() {
  call(() => api.post(`/claims/${props.claim.id}/salvage/bids`, {
    buyer_name: bidForm.buyer_name,
    kind: bidForm.kind,
    amount: String(bidForm.amount || 0),
    asset_codes: bidForm.asset_codes,
    expires_in_minutes: Number(bidForm.expires_in_minutes),
    indivisible_note: bidForm.indivisible_note,
    pickup_commitment: bidForm.pickup_commitment,
  }))
}
function awardSelected() {
  if (!awardIds.value.length) return emit('error', '请先勾选要确认中标的报价')
  call(() => api.post(`/claims/${props.claim.id}/salvage/awards`, { bid_ids: awardIds.value.map(Number) }))
}
function receivePayment(s) {
  call(() => api.post(`/salvage/sales/${s.id}/payment`, { payment_ref: '' }))
}
function schedulePickup(s) {
  const appointment = pickupForm[s.id]
  if (!appointment) return emit('error', '请填写提取预约时段')
  call(() => api.post(`/salvage/sales/${s.id}/pickup`, { pickup_appointment: appointment }))
}
function handover(s) {
  call(() => api.post(`/salvage/sales/${s.id}/handover`, { handover_note: '现场核验标的与提货凭证一致，实物交接完成' }))
}
function cancelSale(s) {
  const reason = window.prompt('请填写双方同意解约的原因')
  if (reason === null) return
  call(() => api.post(`/salvage/sales/${s.id}/cancel`, { cancel_reason: reason }))
}
function settleReturn(r) {
  call(() => api.post(`/salvage/returns/${r.id}/settle`, { note: '线下转账办结' }))
}
</script>
