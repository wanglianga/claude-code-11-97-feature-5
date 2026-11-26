export const ITEM_STATUS = {
  submitted: ['待查勘', 'tag-gray'],
  recognized: ['已认可', 'tag-green'],
  disputed: ['争议中', 'tag-red'],
  recognized_after_dispute: ['争议后认可', 'tag-green'],
}

export const MATERIAL_STATUS = {
  pending: ['待补证', 'tag-red'],
  submitted: ['已提交待审核', 'tag-amber'],
  accepted: ['审核通过', 'tag-green'],
  rejected: ['审核不通过', 'tag-red'],
}

export const OFFER_STATUS = {
  open: ['待接受', 'tag-amber'],
  accepted: ['已接受', 'tag-green'],
  rejected: ['已拒绝', 'tag-gray'],
  conflicted: ['冲突失效', 'tag-red'],
}

export const BATCH_STATUS = {
  pending_acceptance: ['待接受', 'tag-amber'],
  accepted: ['待付款', 'tag-blue'],
  paid: ['已付清', 'tag-green'],
  cancelled: ['已作废', 'tag-gray'],
}

export const PAYMENT_STATUS = {
  locked: ['已锁定', 'tag-amber'],
  submitted_unknown: ['支付结果未知', 'tag-amber'],
  timed_out: ['提交超时·结果未知', 'tag-amber'],
  succeeded: ['支付成功', 'tag-green'],
  declined: ['网关拒绝', 'tag-red'],
}

export const STAGE = {
  survey_pending: '查勘理算中',
  awaiting_evidence: '待补证',
  awaiting_acceptance: '待接受',
  awaiting_payment: '待付款',
  payment_unknown: '支付结果未知',
  in_progress: '部分履行中',
  completed: '已完成',
}

export const GATEWAY_OPTIONS = [
  { value: 'success', label: '即时成功并返回回执' },
  { value: 'success_receipt_lost', label: '成功但响应丢失（稍后查询成功）' },
  { value: 'late_success', label: '提交超时，第二次查询才成功' },
  { value: 'decline', label: '网关明确拒绝' },
]

export const ASSET_ELIGIBILITY = {
  eligible: ['可普通出售', 'tag-green'],
  inspection_held: ['查验占用中', 'tag-amber'],
  title_disputed: ['权属争议', 'tag-red'],
  not_for_sale: ['不具备出售资格', 'tag-red'],
}

export const AUTHORIZATION_STATUS = {
  none: ['未登记授权', 'tag-gray'],
  pending: ['待业主授权', 'tag-amber'],
  authorized: ['已授权处置', 'tag-green'],
  withdrawn: ['授权已撤回', 'tag-red'],
}

export const BID_KIND = {
  single: '单件报价',
  bundle: '不可拆打包报价',
}

export const BID_STATUS = {
  submitted: ['报价有效', 'tag-blue'],
  expired: ['已过期失效', 'tag-gray'],
  awarded: ['已中标', 'tag-green'],
  rejected: ['已失效', 'tag-red'],
  superseded: ['落选被占用', 'tag-amber'],
}

export const SALE_STATUS = {
  awarded: ['已成交待收款', 'tag-amber'],
  payment_received: ['已收款待预约', 'tag-blue'],
  pickup_scheduled: ['已签发提货凭证', 'tag-purple'],
  handed_over: ['已交接（终态）', 'tag-green'],
  cancelled: ['已解约', 'tag-gray'],
}

export const RETURN_KIND = {
  owner_return: '业主返还（结清残值款）',
  buyer_refund: '买方退款（解约）',
}

export const RETURN_STATUS = {
  open: ['待办理', 'tag-amber'],
  settled: ['已办结', 'tag-green'],
}

export function tag(map, key) {
  const entry = map[key] || [key, 'tag-gray']
  return { text: entry[0], cls: entry[1] }
}
