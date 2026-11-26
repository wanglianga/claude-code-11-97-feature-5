from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    token: str
    user: "UserOut"


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str


class PolicyOut(BaseModel):
    id: int
    policy_no: str
    subject: str
    coverage_start: date
    coverage_end: date
    deductible: Decimal
    limit_amount: Decimal
    payee_name: str
    payee_account: str


class ClaimSummary(BaseModel):
    id: int
    claim_no: str
    policy: PolicyOut
    event_time: datetime
    event_desc: str


class MaterialIn(BaseModel):
    file_name: str
    file_note: str = ""


class MaterialRequestIn(BaseModel):
    request_note: str


class MaterialReviewIn(BaseModel):
    accept: bool
    review_note: str = ""


class SurveyIn(BaseModel):
    # 认可金额；为空表示该项目有争议（转入 disputed）
    approved_amount: Decimal | None = Field(default=None, ge=0)
    dispute_reason: str | None = None


class MaterialCreateIn(BaseModel):
    """报案人新增损失项目及材料。"""

    title: str
    category: Literal["building", "indoor"]
    claimed_amount: Decimal = Field(ge=0)
    file_name: str
    file_note: str = ""


class OfferItemIn(BaseModel):
    item_id: int
    quoted_amount: Decimal = Field(ge=0)


class OfferIn(BaseModel):
    item_ids: list[int]
    note: str = ""


class BatchIn(BaseModel):
    kind: Literal["partial", "whole_case"]
    item_ids: list[int] | None = None  # partial 时指定项目；whole_case 自动纳入全部已认可项目


class AcceptIn(BaseModel):
    accepted: bool


class PayIn(BaseModel):
    gateway_outcome: Literal["success", "success_receipt_lost", "late_success", "decline"]


class CorrectionIn(BaseModel):
    item_id: int
    payment_id: int
    reason: str


class CorrectionProcessIn(BaseModel):
    process_note: str


# ---------------------------------------------------------------------------
# 残值出售与交接
# ---------------------------------------------------------------------------

class SalvageAssetIn(BaseModel):
    """残值专员逐件登记标的。"""

    code: str
    title: str
    owner_name: str
    title_note: str = ""
    min_recovery_price: Decimal = Field(ge=0)
    pickup_window: str = ""
    inspection_held: bool = False
    eligibility: Literal[
        "eligible", "inspection_held", "title_disputed", "not_for_sale"
    ] = "eligible"


class AssetEligibilityIn(BaseModel):
    eligibility: Literal[
        "eligible", "inspection_held", "title_disputed", "not_for_sale"
    ]
    note: str = ""


class AuthorizationIn(BaseModel):
    scope_note: str = ""
    granted_by_name: str = ""


class AuthorizationWithdrawIn(BaseModel):
    withdraw_note: str = ""


class SalvageBidIn(BaseModel):
    """买方在本地模拟入口提交报价。"""

    buyer_name: str
    kind: Literal["single", "bundle"]
    amount: Decimal = Field(ge=0)
    asset_codes: list[str]  # 所含标的；bundle 时为不可拆包的整组标的
    expires_in_minutes: int = Field(gt=0, le=60 * 24 * 30)
    indivisible_note: str = ""
    pickup_commitment: str = ""


class AwardIn(BaseModel):
    """专员确认中标；bid_ids 给出本次统一中标的报价集合（单件各一笔或打包一笔）。"""

    bid_ids: list[int]


class SalePaymentIn(BaseModel):
    payment_ref: str = ""


class PickupScheduleIn(BaseModel):
    pickup_appointment: str


class HandoverIn(BaseModel):
    handover_note: str = ""


class SaleCancelIn(BaseModel):
    cancel_reason: str


class ReturnSettleIn(BaseModel):
    note: str = ""


TokenOut.model_rebuild()
