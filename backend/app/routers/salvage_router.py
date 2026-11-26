"""残值出售与交接路由。

角色分工：
- 残值专员 salvage_officer：登记标的与出售资格、录入买方模拟报价、确认中标、
  收款、预约提取与提货凭证、核验交接、解约与返还办结；
- 报案人 reporter（业主）：逐件出具/撤回处置授权；
- 其余角色可只读查看残值办理进度。
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..enums import Role
from ..models import Claim, SalvageAsset, User
from ..schemas import (
    AssetEligibilityIn,
    AuthorizationIn,
    AuthorizationWithdrawIn,
    AwardIn,
    HandoverIn,
    PickupScheduleIn,
    ReturnSettleIn,
    SaleCancelIn,
    SalePaymentIn,
    SalvageAssetIn,
    SalvageBidIn,
)
from ..serializers import salvage_board
from ..services import salvage as svc
from ..services.auth import current_user, require_roles

router = APIRouter(tags=["salvage"])


def _get_claim(db: Session, claim_id: int) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "报案不存在")
    return claim


@router.get("/claims/{claim_id}/salvage")
def get_salvage_board(
    claim_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """残值办理全景：标的/授权、报价与截止、成交单、清算与返还、成交规则比较。"""
    _get_claim(db, claim_id)
    return salvage_board(db, claim_id)


@router.get("/claims/{claim_id}/salvage/award-options")
def get_award_options(
    claim_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """分开成交 vs 不可拆打包的可比方案、底价对照与客户等待范围。"""
    _get_claim(db, claim_id)
    return svc.award_options(db, claim_id)


# --- 标的登记与出售资格 -------------------------------------------------------

@router.post("/claims/{claim_id}/salvage/assets", status_code=status.HTTP_201_CREATED)
def register_asset(
    claim_id: int,
    body: SalvageAssetIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    svc.register_asset(db, claim_id, body, user)
    return salvage_board(db, claim_id)


@router.post("/salvage/assets/{asset_id}/eligibility")
def update_eligibility(
    asset_id: int,
    body: AssetEligibilityIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    svc.update_eligibility(db, asset_id, body, user)
    asset = db.get(SalvageAsset, asset_id)
    return salvage_board(db, asset.claim_id)


# --- 业主处置授权 -------------------------------------------------------------

@router.post("/salvage/assets/{asset_id}/authorization", status_code=status.HTTP_201_CREATED)
def grant_authorization(
    asset_id: int,
    body: AuthorizationIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.REPORTER)),
):
    svc.grant_authorization(db, asset_id, body, user)
    asset = db.get(SalvageAsset, asset_id)
    return salvage_board(db, asset.claim_id)


@router.post("/salvage/assets/{asset_id}/authorization/withdraw")
def withdraw_authorization(
    asset_id: int,
    body: AuthorizationWithdrawIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.REPORTER)),
):
    svc.withdraw_authorization(db, asset_id, body, user)
    asset = db.get(SalvageAsset, asset_id)
    return salvage_board(db, asset.claim_id)


# --- 买方报价（本地模拟入口，由残值专员代为录入） -------------------------------

@router.post("/claims/{claim_id}/salvage/bids", status_code=status.HTTP_201_CREATED)
def submit_bid(
    claim_id: int,
    body: SalvageBidIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    svc.submit_bid(db, claim_id, body, user)
    return salvage_board(db, claim_id)


# --- 中标确认 / 收款 / 提货 / 交接 / 解约 / 返还 --------------------------------

@router.post("/claims/{claim_id}/salvage/awards")
def award_bids(
    claim_id: int,
    body: AwardIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    svc.award_bids(db, claim_id, body.bid_ids, user)
    return salvage_board(db, claim_id)


@router.post("/salvage/sales/{sale_id}/payment")
def receive_sale_payment(
    sale_id: int,
    body: SalePaymentIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    sale = svc.receive_payment(db, sale_id, body, user)
    return salvage_board(db, sale.claim_id)


@router.post("/salvage/sales/{sale_id}/pickup")
def schedule_pickup(
    sale_id: int,
    body: PickupScheduleIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    sale = svc.schedule_pickup(db, sale_id, body, user)
    return salvage_board(db, sale.claim_id)


@router.post("/salvage/sales/{sale_id}/handover")
def handover(
    sale_id: int,
    body: HandoverIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    sale = svc.handover(db, sale_id, body, user)
    return salvage_board(db, sale.claim_id)


@router.post("/salvage/sales/{sale_id}/cancel")
def cancel_sale(
    sale_id: int,
    body: SaleCancelIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    sale = svc.cancel_sale(db, sale_id, body, user)
    return salvage_board(db, sale.claim_id)


@router.post("/salvage/returns/{return_id}/settle")
def settle_return(
    return_id: int,
    body: ReturnSettleIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.SALVAGE_OFFICER)),
):
    ret = svc.settle_return(db, return_id, body, user)
    return salvage_board(db, ret.claim_id)
