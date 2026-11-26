import enum


class Role(str, enum.Enum):
    REPORTER = "reporter"                  # 报案人（业主）
    SURVEYOR = "surveyor"                  # 查勘员
    ADJUSTER = "adjuster"                  # 理算员
    PAY_OFFICER = "pay_officer"            # 付款复核员
    SALVAGE_OFFICER = "salvage_officer"    # 残值专员


class ItemStatus(str, enum.Enum):
    SUBMITTED = "submitted"          # 已上传，待查勘
    RECOGNIZED = "recognized"        # 查勘认可（认可金额确定）
    DISPUTED = "disputed"            # 有争议，待补证/报价
    RECOGNIZED_AFTER_DISPUTE = "recognized_after_dispute"  # 争议后补证获认可


class MaterialStatus(str, enum.Enum):
    PENDING = "pending"        # 待补证
    SUBMITTED = "submitted"    # 已补交，待审核
    ACCEPTED = "accepted"      # 审核通过
    REJECTED = "rejected"      # 审核不通过


class OfferStatus(str, enum.Enum):
    OPEN = "open"              # 待报案人接受
    ACCEPTED = "accepted"      # 已接受
    REJECTED = "rejected"      # 已拒绝
    CONFLICTED = "conflicted"  # 接受期间认可金额变化，报价冲突失效


class BatchStatus(str, enum.Enum):
    PENDING_ACCEPTANCE = "pending_acceptance"  # 待报案人接受
    ACCEPTED = "accepted"                      # 已接受，待付款
    PAID = "paid"                              # 全部款项支付成功
    CANCELLED = "cancelled"                    # 作废（冲突后重建）


class PaymentStatus(str, enum.Enum):
    LOCKED = "locked"                  # 已锁定待支付（占用事故额度）
    SUBMITTED_UNKNOWN = "submitted_unknown"  # 已提交，结果未知（回执丢失）
    SUCCEEDED = "succeeded"            # 支付成功
    DECLINED = "declined"              # 明确拒绝
    TIMED_OUT = "timed_out"            # 提交超时（结果未知，不重新生成付款）


class CorrectionStatus(str, enum.Enum):
    OPEN = "open"          # 待人工处理
    PROCESSED = "processed"  # 已处理


class GatewayOutcome(str, enum.Enum):
    SUCCESS = "success"                # 成功并即时返回回执
    SUCCESS_RECEIPT_LOST = "success_receipt_lost"  # 成功但响应丢失
    LATE_SUCCESS = "late_success"      # 首次结果未知，稍后查询成功
    DECLINE = "decline"                # 明确拒绝


# ---------------------------------------------------------------------------
# 残值出售与交接领域
# 理赔赔付不自动转移实物：残值专员须先取得业主处置授权，再组织竞价、成交、
# 收款、提货交接，最后按案件残值约定冲减未付赔款或建立返还事项。
# ---------------------------------------------------------------------------

class AssetEligibility(str, enum.Enum):
    """标的是否具备普通出售资格。查验未释放/权属争议/明确不可售者不能加入竞价。"""

    ELIGIBLE = "eligible"                # 已释放，具备普通出售资格
    INSPECTION_HELD = "inspection_held"  # 仍用于责任查验，暂未释放
    TITLE_DISPUTED = "title_disputed"    # 权属争议中
    NOT_FOR_SALE = "not_for_sale"        # 明确不具备普通出售资格


class AuthorizationStatus(str, enum.Enum):
    PENDING = "pending"        # 已逐件登记，待业主授权
    AUTHORIZED = "authorized"  # 业主已出具处置授权
    WITHDRAWN = "withdrawn"    # 业主撤回（仅未成交标的可撤回）


class BidKind(str, enum.Enum):
    SINGLE = "single"  # 单件报价，可分别成交、较早交付
    BUNDLE = "bundle"  # 不可拆分打包报价，统一清算


class BidStatus(str, enum.Enum):
    SUBMITTED = "submitted"    # 已提交，在截止时间内可被确认
    EXPIRED = "expired"        # 超过截止时间未确认，失效
    AWARDED = "awarded"        # 已中标确认
    REJECTED = "rejected"      # 被拒绝/因授权撤回等原因失效
    SUPERSEDED = "superseded"  # 落选或所含标的被其他中标方案占用


class SaleStatus(str, enum.Enum):
    AWARDED = "awarded"                    # 已成交，待买方付款
    PAYMENT_RECEIVED = "payment_received"  # 已收款，待预约提取
    PICKUP_SCHEDULED = "pickup_scheduled"  # 已预约提取，提货凭证已签发
    HANDED_OVER = "handed_over"            # 实物交接核验完成（终态，不因更高报价撤销）
    CANCELLED = "cancelled"                # 双方同意解约


class ReturnKind(str, enum.Enum):
    OWNER_RETURN = "owner_return"  # 案件已结清后的残值款返还业主（不回写历史赔款）
    BUYER_REFUND = "buyer_refund"  # 解约后向买方退还已收成交款


class ReturnStatus(str, enum.Enum):
    OPEN = "open"        # 返还义务已产生，待办理
    SETTLED = "settled"  # 已返还办结
