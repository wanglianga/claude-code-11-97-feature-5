"""残值出售与交接领域服务。

业务纪律：
- 理赔赔付不自动转移实物：须先取得业主逐件处置授权，授权可在未成交前撤回；
- 查验未释放 / 权属争议 / 明确不具备普通出售资格的标的不能加入竞价，报价与确认两次校验；
- 报价有截止时间，过期报价不得被确认；中标报价集合不能重复占用任何标的；
- 确认成交对报案行加 FOR UPDATE 行锁，两名专员同时确认含同一标的的报价只有一笔成功；
- 收款幂等防重复支付；失效授权不能签发提货凭证；交接完成是终态，不因更高报价撤销；
- 交接后按残值约定清算：冲减尚未支付赔款；案件已结清（无未付责任）时另建返还事项，
  不回写历史赔款；打包解约产生买方退款事项。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..enums import (
    AssetEligibility,
    AuthorizationStatus,
    BidKind,
    BidStatus,
    ReturnKind,
    ReturnStatus,
    SaleStatus,
)
from ..models import (
    Claim,
    SalvageAsset,
    SalvageAuthorization,
    SalvageBid,
    SalvageBidItem,
    SalvageEvent,
    SalvageProceedsAllocation,
    SalvageReturn,
    SalvageSale,
    SalvageSaleItem,
    User,
)
from .calc import money_snapshot

D = Decimal
ACTIVE_SALE_STATUSES = (
    SaleStatus.AWARDED,
    SaleStatus.PAYMENT_RECEIVED,
    SaleStatus.PICKUP_SCHEDULED,
    SaleStatus.HANDED_OVER,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _add_event(
    db: Session,
    event_type: str,
    detail: str,
    sale_id: int | None = None,
    asset_id: int | None = None,
) -> None:
    db.add(
        SalvageEvent(event_type=event_type, detail=detail, sale_id=sale_id, asset_id=asset_id)
    )


def _get_asset(db: Session, asset_id: int) -> SalvageAsset:
    asset = db.get(SalvageAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "残值标的不存在")
    return asset


# ---------------------------------------------------------------------------
# 标的登记与出售资格
# ---------------------------------------------------------------------------

def register_asset(db: Session, claim_id: int, data, officer: User) -> SalvageAsset:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "报案不存在")
    code = data.code.strip()
    if not code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "标的编号不能为空")
    exists = db.scalar(
        select(SalvageAsset).where(
            SalvageAsset.claim_id == claim_id, SalvageAsset.code == code
        )
    )
    if exists is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"标的编号 {code} 已存在，不能重复登记")
    asset = SalvageAsset(
        claim_id=claim_id,
        code=code,
        title=data.title,
        owner_name=data.owner_name,
        title_note=data.title_note,
        min_recovery_price=data.min_recovery_price,
        pickup_window=data.pickup_window,
        inspection_held=data.inspection_held,
        eligibility=AssetEligibility(data.eligibility),
    )
    db.add(asset)
    db.flush()
    # 逐件登记即生成一条待授权记录
    db.add(
        SalvageAuthorization(
            asset_id=asset.id,
            status=AuthorizationStatus.PENDING,
            registered_by_id=officer.id,
            scope_note="待业主出具处置授权",
        )
    )
    _add_event(db, "asset_registered", f"残值专员登记标的 {code}：{data.title}，底价 {data.min_recovery_price}", asset_id=asset.id)
    db.commit()
    db.refresh(asset)
    return asset


def update_eligibility(db: Session, asset_id: int, data, officer: User) -> SalvageAsset:
    asset = _get_asset(db, asset_id)
    old = asset.eligibility
    asset.eligibility = AssetEligibility(data.eligibility)
    asset.inspection_held = data.eligibility == AssetEligibility.INSPECTION_HELD.value
    _add_event(
        db,
        "eligibility_changed",
        f"标的 {asset.code} 出售资格 {old.value} → {asset.eligibility.value}。{data.note}",
        asset_id=asset.id,
    )
    db.commit()
    db.refresh(asset)
    return asset


# ---------------------------------------------------------------------------
# 业主处置授权
# ---------------------------------------------------------------------------

def _latest_authorization(db: Session, asset_id: int) -> SalvageAuthorization | None:
    return db.scalar(
        select(SalvageAuthorization)
        .where(SalvageAuthorization.asset_id == asset_id)
        .order_by(SalvageAuthorization.id.desc())
        .limit(1)
    )


def active_authorization(db: Session, asset_id: int) -> SalvageAuthorization | None:
    auth = _latest_authorization(db, asset_id)
    return auth if auth is not None and auth.status == AuthorizationStatus.AUTHORIZED else None


def grant_authorization(db: Session, asset_id: int, data, reporter: User) -> SalvageAuthorization:
    asset = _get_asset(db, asset_id)
    latest = _latest_authorization(db, asset_id)
    if latest is not None and latest.status == AuthorizationStatus.AUTHORIZED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"标的 {asset.code} 已有有效处置授权，无需重复授权")
    if _is_asset_occupied(db, asset_id):
        raise HTTPException(status.HTTP_409_CONFLICT, f"标的 {asset.code} 已成交，不能再补具授权")
    auth = SalvageAuthorization(
        asset_id=asset_id,
        status=AuthorizationStatus.AUTHORIZED,
        scope_note=data.scope_note,
        granted_by_name=data.granted_by_name or reporter.display_name,
        registered_by_id=reporter.id,
        granted_at=_now(),
    )
    db.add(auth)
    _add_event(db, "authorization_granted", f"业主 {auth.granted_by_name} 出具标的 {asset.code} 处置授权", asset_id=asset_id)
    db.commit()
    db.refresh(auth)
    return auth


def withdraw_authorization(db: Session, asset_id: int, data, reporter: User) -> SalvageAuthorization:
    asset = _get_asset(db, asset_id)
    auth = active_authorization(db, asset_id)
    if auth is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"标的 {asset.code} 没有有效的处置授权可撤回")
    if _is_asset_occupied(db, asset_id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"标的 {asset.code} 已进入成交单，授权不能撤回；如需停止处置须双方同意解约",
        )
    auth.status = AuthorizationStatus.WITHDRAWN
    auth.withdrawn_at = _now()
    auth.withdraw_note = data.withdraw_note
    _add_event(
        db,
        "authorization_withdrawn",
        f"业主撤回标的 {asset.code} 的处置授权：{data.withdraw_note}",
        asset_id=asset_id,
    )
    # 尚未成交但引用该标的的在途报价全部失效，不能再被确认
    open_bids = _bids_referencing_asset(db, asset_id, statuses=(BidStatus.SUBMITTED,))
    for bid in open_bids:
        bid.status = BidStatus.REJECTED
        bid.expire_reason = f"标的 {asset.code} 业主撤回处置授权，报价失效"
        bid.decided_at = _now()
        _add_event(db, "bid_rejected", f"报价 #{bid.id} 因标的 {asset.code} 授权撤回而失效")
    db.commit()
    db.refresh(auth)
    return auth


# ---------------------------------------------------------------------------
# 买方报价（本地模拟入口）
# ---------------------------------------------------------------------------

def submit_bid(db: Session, claim_id: int, data, operator: User) -> SalvageBid:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "报案不存在")
    if not data.buyer_name.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "买方名称不能为空")
    if not data.asset_codes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "报价必须包含至少一个标的")
    if len(set(data.asset_codes)) != len(data.asset_codes):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "报价内标的不能重复")
    if data.kind == BidKind.SINGLE.value and len(data.asset_codes) != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "单件报价只能包含一个标的；多标的请使用不可拆打包报价")
    if data.kind == BidKind.BUNDLE.value and len(data.asset_codes) < 2:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不可拆打包报价至少包含两个标的")

    assets: list[SalvageAsset] = []
    reserve_total = D("0")
    for code in data.asset_codes:
        asset = db.scalar(
            select(SalvageAsset).where(
                SalvageAsset.claim_id == claim_id, SalvageAsset.code == code
            )
        )
        if asset is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"标的 {code} 不存在或不属于该报案")
        if asset.eligibility != AssetEligibility.ELIGIBLE:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"标的 {code} 当前为 {asset.eligibility.value}，查验未释放/权属争议/不具备出售资格者不能加入竞价",
            )
        if active_authorization(db, asset.id) is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"标的 {code} 尚未取得业主有效处置授权，不能加入竞价",
            )
        if _is_asset_occupied(db, asset.id):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"标的 {code} 已被成交单占用（含已交接），不能再接受新报价",
            )
        assets.append(asset)
        reserve_total += asset.min_recovery_price

    if data.amount < reserve_total:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"报价 {data.amount} 低于所含标的底价合计 {reserve_total}，不能提交",
        )

    expires_at = _now() + timedelta(minutes=data.expires_in_minutes)
    bid = SalvageBid(
        claim_id=claim_id,
        buyer_name=data.buyer_name.strip(),
        kind=BidKind(data.kind),
        amount=data.amount,
        expires_at=expires_at,
        indivisible_note=data.indivisible_note,
        pickup_commitment=data.pickup_commitment,
        status=BidStatus.SUBMITTED,
    )
    db.add(bid)
    db.flush()
    for asset in assets:
        db.add(SalvageBidItem(bid_id=bid.id, asset_id=asset.id))
    _add_event(
        db,
        "bid_submitted",
        f"买方 {bid.buyer_name} 提交{('不可拆打包' if bid.kind == BidKind.BUNDLE else '单件')}报价 "
        f"{bid.amount} 元，标的 {','.join(data.asset_codes)}，截止 {expires_at.isoformat()}",
    )
    db.commit()
    db.refresh(bid)
    return bid


def _bid_assets(db: Session, bid: SalvageBid) -> list[SalvageAsset]:
    ids = [bi.asset_id for bi in bid.bid_items]
    return list(db.scalars(select(SalvageAsset).where(SalvageAsset.id.in_(ids))).all())


def _bids_referencing_asset(
    db: Session, asset_id: int, statuses: tuple[BidStatus, ...]
) -> list[SalvageBid]:
    rows = db.scalars(
        select(SalvageBid)
        .join(SalvageBidItem, SalvageBidItem.bid_id == SalvageBid.id)
        .where(SalvageBidItem.asset_id == asset_id)
        .where(SalvageBid.status.in_(statuses))
    ).all()
    return list(rows)


def mark_expired_bids(db: Session, claim_id: int) -> None:
    """把超过截止时间仍待确认的报价置为过期（惰性过期）。"""
    now = _now()
    pending = db.scalars(
        select(SalvageBid).where(
            SalvageBid.claim_id == claim_id,
            SalvageBid.status == BidStatus.SUBMITTED,
            SalvageBid.expires_at <= now,
        )
    ).all()
    for bid in pending:
        bid.status = BidStatus.EXPIRED
        bid.expire_reason = "超过报价截止时间未确认，报价失效"
        bid.decided_at = now
        _add_event(db, "bid_expired", f"报价 #{bid.id} 超过截止时间 {bid.expires_at.isoformat()}，自动过期")
    if pending:
        # 先落库过期状态，避免后续确认动作抛 409 时随回滚丢失
        db.commit()


# ---------------------------------------------------------------------------
# 标的占用与成交规则
# ---------------------------------------------------------------------------

def _is_asset_occupied(db: Session, asset_id: int) -> bool:
    """标的是否已被未终止的成交单占用（含已交接，交接终态永不释放给新报价）。"""
    row = db.scalar(
        select(SalvageSaleItem.id)
        .join(SalvageSale, SalvageSale.id == SalvageSaleItem.sale_id)
        .where(
            SalvageSaleItem.asset_id == asset_id,
            SalvageSale.status.in_(ACTIVE_SALE_STATUSES),
        )
        .limit(1)
    )
    return row is not None


def _validate_bid_for_award(db: Session, bid: SalvageBid) -> list[str]:
    """返回阻止该报价成交的原因列表；空列表表示可成交。"""
    problems: list[str] = []
    if bid.status != BidStatus.SUBMITTED:
        problems.append(f"报价 #{bid.id} 当前状态为 {bid.status.value}，不能确认成交")
        return problems
    if bid.expires_at <= _now():
        problems.append(f"报价 #{bid.id} 已超过截止时间 {bid.expires_at.isoformat()}，过期报价不得确认")
    assets = _bid_assets(db, bid)
    reserve_total = D("0")
    for asset in assets:
        reserve_total += asset.min_recovery_price
        if asset.eligibility != AssetEligibility.ELIGIBLE:
            problems.append(
                f"标的 {asset.code} 出售资格为 {asset.eligibility.value}，暂不能成交"
                + ("（打包报价须整组暂停，待其恢复可提取）" if bid.kind == BidKind.BUNDLE else "")
            )
        if active_authorization(db, asset.id) is None:
            problems.append(f"标的 {asset.code} 缺少业主有效处置授权（授权失效或已撤回），不能成交")
        if _is_asset_occupied(db, asset.id):
            problems.append(f"标的 {asset.code} 已被其他中标报价占用，中标集合不能重复占用标的")
    if bid.amount < reserve_total:
        problems.append(f"报价 {bid.amount} 低于所含标的底价合计 {reserve_total}")
    return problems


def award_bids(db: Session, claim_id: int, bid_ids: list[int], officer: User) -> list[SalvageSale]:
    if not bid_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "至少选择一笔报价确认成交")
    # 先把过期报价落库（内部按需 commit），再锁报案行串行化中标确认
    mark_expired_bids(db, claim_id)
    # 锁定报案行，串行化同一案件的中标确认（双专员并发只有一笔成功）
    claim = db.scalar(select(Claim).where(Claim.id == claim_id).with_for_update())
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "报案不存在")

    bids = [db.get(SalvageBid, bid_id) for bid_id in bid_ids]
    if any(b is None for b in bids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "存在不存在的报价")
    if any(b.claim_id != claim_id for b in bids):
        raise HTTPException(status.HTTP_409_CONFLICT, "报价不属于该报案，不能在本案件确认")

    # 本次中标集合内部不得重复占用标的
    seen_assets: set[int] = set()
    for bid in bids:
        for bi in bid.bid_items:
            if bi.asset_id in seen_assets:
                asset = db.get(SalvageAsset, bi.asset_id)
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"中标报价集合重复占用标的 {asset.code}，同一标的不能同时落入两笔成交",
                )
            seen_assets.add(bi.asset_id)

    # 逐笔校验截止时间、授权、出售资格、底价与占用
    all_problems: list[str] = []
    for bid in bids:
        all_problems.extend(_validate_bid_for_award(db, bid))
    if all_problems:
        raise HTTPException(status.HTTP_409_CONFLICT, "；".join(all_problems))

    has_bundle = any(b.kind == BidKind.BUNDLE for b in bids)
    award_rule = "bundle" if has_bundle else "separate"
    rule_note = (
        "采用不可拆打包统一清算规则：包内所有标的须同时满足授权与交接条件，"
        "任一标的查验未释放则整包暂停或双方同意解约；客户需等待包内最慢标的就绪。"
        if has_bundle
        else "采用单件分别成交规则：各标的独立收款与交接，已就绪物品可较早交付，"
             "不享受组合溢价；客户仅需等待各自标的的交接安排。"
    )

    sales: list[SalvageSale] = []
    now = _now()
    for bid in bids:
        sale = SalvageSale(
            claim_id=claim_id,
            bid_id=bid.id,
            kind=bid.kind,
            buyer_name=bid.buyer_name,
            amount=bid.amount,
            status=SaleStatus.AWARDED,
            award_rule=award_rule,
            rule_note=rule_note,
            officer_id=officer.id,
        )
        db.add(sale)
        db.flush()
        for bi in bid.bid_items:
            db.add(SalvageSaleItem(sale_id=sale.id, asset_id=bi.asset_id))
        bid.status = BidStatus.AWARDED
        bid.decided_at = now
        codes = ",".join(a.code for a in _bid_assets(db, bid))
        _add_event(
            db,
            "sale_awarded",
            f"专员 {officer.display_name} 确认报价 #{bid.id} 成交（{award_rule}）：买方 {bid.buyer_name}，"
            f"标的 {codes}，金额 {bid.amount}，待收款",
            sale_id=sale.id,
        )
        sales.append(sale)

    # 未中选且与本次中标标的冲突的在途报价置为落选，避免后续重复占用
    awarded_asset_ids = seen_assets
    competing = db.scalars(
        select(SalvageBid)
        .join(SalvageBidItem, SalvageBidItem.bid_id == SalvageBid.id)
        .where(
            SalvageBid.claim_id == claim_id,
            SalvageBid.status == BidStatus.SUBMITTED,
            SalvageBidItem.asset_id.in_(awarded_asset_ids),
        )
    ).all()
    for bid in {b.id: b for b in competing}.values():
        if bid.id not in bid_ids:
            bid.status = BidStatus.SUPERSEDED
            bid.expire_reason = "所含标的已被其他中标报价占用"
            bid.decided_at = now
            _add_event(db, "bid_superseded", f"报价 #{bid.id} 落选：所含标的已被中标集合占用")

    db.commit()
    for sale in sales:
        db.refresh(sale)
    return sales


def award_options(db: Session, claim_id: int) -> dict:
    """计算两种成交规则下的可比方案与客户等待范围，供专员决策并向客户说明。"""
    mark_expired_bids(db, claim_id)
    db.flush()
    bids = db.scalars(
        select(SalvageBid).where(
            SalvageBid.claim_id == claim_id,
            SalvageBid.status == BidStatus.SUBMITTED,
        )
    ).all()

    assets = db.scalars(
        select(SalvageAsset).where(SalvageAsset.claim_id == claim_id).order_by(SalvageAsset.code)
    ).all()

    # 单件方案：每个标的取最高有效单件报价
    separate_lines: list[dict] = []
    separate_total = D("0")
    blocked_assets: list[str] = []
    for asset in assets:
        singles = [
            b for b in bids
            if b.kind == BidKind.SINGLE and any(bi.asset_id == asset.id for bi in b.bid_items)
        ]
        if not singles:
            continue
        best = max(singles, key=lambda b: b.amount)
        problems = _validate_bid_for_award(db, best)
        ready = not problems
        if not ready:
            blocked_assets.append(asset.code)
        separate_lines.append(
            {
                "asset_code": asset.code,
                "asset_title": asset.title,
                "reserve_price": str(asset.min_recovery_price),
                "best_bid_id": best.id,
                "best_amount": str(best.amount),
                "ready": ready,
                "blockers": problems,
            }
        )
        if ready:
            separate_total += best.amount

    # 打包方案：每个不可拆包报价独立成行
    bundle_lines: list[dict] = []
    for bid in [b for b in bids if b.kind == BidKind.BUNDLE]:
        problems = _validate_bid_for_award(db, bid)
        reserve_sum = sum((a.min_recovery_price for a in _bid_assets(db, bid)), D("0"))
        bundle_lines.append(
            {
                "bid_id": bid.id,
                "buyer_name": bid.buyer_name,
                "asset_codes": [a.code for a in _bid_assets(db, bid)],
                "amount": str(bid.amount),
                "reserve_sum": str(reserve_sum),
                "ready": not problems,
                "blockers": problems,
                "expires_at": bid.expires_at.isoformat(),
            }
        )

    ready_bundle = next((line for line in bundle_lines if line["ready"]), None)
    if ready_bundle is not None and D(ready_bundle["amount"]) > separate_total:
        recommendation = (
            f"可成交的打包报价 {ready_bundle['amount']} 元高于分开成交合计 {separate_total} 元，"
            "组合溢价更优；但包内标的须同时交接，客户需等待全部标的就绪。"
        )
    elif separate_lines:
        recommendation = (
            f"分开成交可先交付已就绪标的（当前可成交合计 {separate_total} 元），"
            f"但会错过组合溢价；受阻标的：{','.join(blocked_assets) or '无'}。"
        )
    else:
        recommendation = "当前没有可成交的报价方案。"

    return {
        "separate_plan": {
            "rule": "separate",
            "lines": separate_lines,
            "ready_total": str(separate_total),
            "customer_wait_scope": "各标的独立等待，就绪一件交付一件；受阻标的不拖累其他标的",
        },
        "bundle_plans": {
            "rule": "bundle",
            "lines": bundle_lines,
            "customer_wait_scope": "包内所有标的同时满足授权与交接条件方可统一清算，任一受阻整包暂停",
        },
        "recommendation": recommendation,
    }


# ---------------------------------------------------------------------------
# 收款 / 提货凭证 / 交接
# ---------------------------------------------------------------------------

def _get_sale(db: Session, sale_id: int) -> SalvageSale:
    sale = db.get(SalvageSale, sale_id)
    if sale is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "成交单不存在")
    return sale


def _sale_assets(db: Session, sale: SalvageSale) -> list[SalvageAsset]:
    ids = [si.asset_id for si in sale.sale_items]
    return list(db.scalars(select(SalvageAsset).where(SalvageAsset.id.in_(ids))).all())


def receive_payment(db: Session, sale_id: int, data, officer: User) -> SalvageSale:
    sale = _get_sale(db, sale_id)
    if sale.status != SaleStatus.AWARDED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"成交单当前状态为 {sale.status.value}，重复支付被拒绝：仅待收款成交单可以登记一次收款",
        )
    sale.status = SaleStatus.PAYMENT_RECEIVED
    sale.paid_at = _now()
    sale.payment_ref = data.payment_ref or f"SRV-{sale.id:06d}"
    _add_event(
        db,
        "payment_received",
        f"收到买方 {sale.buyer_name} 成交款 {sale.amount} 元，凭证号 {sale.payment_ref}",
        sale_id=sale.id,
    )
    db.commit()
    db.refresh(sale)
    return sale


def _assert_assets_handover_ready(db: Session, sale: SalvageSale) -> None:
    problems: list[str] = []
    for asset in _sale_assets(db, sale):
        if asset.eligibility != AssetEligibility.ELIGIBLE:
            problems.append(f"标的 {asset.code} 现为 {asset.eligibility.value}，未释放可提取资格")
        if active_authorization(db, asset.id) is None:
            problems.append(f"标的 {asset.code} 授权已失效/撤回，不能发出提货凭证")
    if problems:
        scope = "整包须暂停" if sale.kind == BidKind.BUNDLE else "该标的须暂停"
        raise HTTPException(status.HTTP_409_CONFLICT, f"{scope}：" + "；".join(problems))


def schedule_pickup(db: Session, sale_id: int, data, officer: User) -> SalvageSale:
    sale = _get_sale(db, sale_id)
    if sale.status != SaleStatus.PAYMENT_RECEIVED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"成交单当前状态为 {sale.status.value}，仅已收款成交单可以预约提取",
        )
    if not data.pickup_appointment.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "必须填写提取预约时间/时段")
    _assert_assets_handover_ready(db, sale)
    sale.status = SaleStatus.PICKUP_SCHEDULED
    sale.pickup_appointment = data.pickup_appointment
    sale.scheduled_at = _now()
    sale.pickup_voucher_no = f"PV-{sale.id:06d}"
    codes = ",".join(a.code for a in _sale_assets(db, sale))
    _add_event(
        db,
        "pickup_scheduled",
        f"预约提取 {sale.pickup_appointment}，签发提货凭证 {sale.pickup_voucher_no}，标的 {codes}",
        sale_id=sale.id,
    )
    db.commit()
    db.refresh(sale)
    return sale


def handover(db: Session, sale_id: int, data, officer: User) -> SalvageSale:
    sale = _get_sale(db, sale_id)
    if sale.status != SaleStatus.PICKUP_SCHEDULED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"成交单当前状态为 {sale.status.value}，仅已预约并签发凭证的成交单可以核验交接",
        )
    _assert_assets_handover_ready(db, sale)
    sale.status = SaleStatus.HANDED_OVER
    sale.handed_over_at = _now()
    sale.handover_note = data.handover_note or "现场核验标的与提货凭证一致，实物交接完成"
    codes = ",".join(a.code for a in _sale_assets(db, sale))
    _add_event(
        db,
        "handed_over",
        f"标的 {codes} 实物交接核验完成，权属转移买方；交接为终态，不再受后续报价影响",
        sale_id=sale.id,
    )
    _allocate_proceeds(db, sale, officer)
    db.commit()
    db.refresh(sale)
    return sale


def _allocate_proceeds(db: Session, sale: SalvageSale, officer: User) -> None:
    """交接后按案件残值约定清算成交款：先冲减尚未支付赔款，余额/结清款建返还事项。"""
    snap = money_snapshot(db, sale.claim)
    remaining_unpaid = snap.remaining_liability  # 累计应赔 − 已成功 − 在途占用 − 既有残值冲减
    offset = min(sale.amount, remaining_unpaid)
    remainder = sale.amount - offset

    if offset > 0:
        db.add(
            SalvageProceedsAllocation(
                sale_id=sale.id,
                kind="offset_indemnity",
                amount=offset,
                note="按案件残值约定冲减尚未支付的赔款",
            )
        )
        _add_event(
            db,
            "proceeds_offset",
            f"成交款中 {offset} 元冲减未付赔款（冲减前剩余责任 {remaining_unpaid} 元）",
            sale_id=sale.id,
        )
    if remainder > 0:
        ret = SalvageReturn(
            claim_id=sale.claim_id,
            kind=ReturnKind.OWNER_RETURN,
            amount=remainder,
            status=ReturnStatus.OPEN,
            reason=(
                "案件赔款已结清，残值成交款不回写历史赔款，另建返还事项退还业主"
                if remaining_unpaid <= 0
                else "成交款超过未付赔款责任的余额，退还业主"
            ),
            sale_id=sale.id,
            opened_by_id=officer.id,
        )
        db.add(ret)
        db.flush()
        db.add(
            SalvageProceedsAllocation(
                sale_id=sale.id,
                kind="owner_return",
                amount=remainder,
                note=ret.reason,
                return_id=ret.id,
            )
        )
        _add_event(
            db,
            "return_opened",
            f"建立业主返还事项 #{ret.id}，金额 {remainder} 元，待办理返还",
            sale_id=sale.id,
        )


def cancel_sale(db: Session, sale_id: int, data, officer: User) -> SalvageSale:
    """双方同意解约；已交接终态禁止解约，已收款须建立买方退款事项。"""
    sale = _get_sale(db, sale_id)
    if sale.status == SaleStatus.HANDED_OVER:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "实物交接已完成，权属已转移，不能因后续报价或其他原因撤销成交",
        )
    if sale.status == SaleStatus.CANCELLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "成交单已解约，不能重复操作")
    if not data.cancel_reason.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "解约必须填写双方同意的原因")
    sale.status = SaleStatus.CANCELLED
    sale.cancel_reason = data.cancel_reason
    _add_event(db, "sale_cancelled", f"双方同意解约：{data.cancel_reason}", sale_id=sale.id)

    bid = db.get(SalvageBid, sale.bid_id)
    if bid is not None:
        bid.status = BidStatus.REJECTED
        bid.expire_reason = f"成交单 #{sale.id} 双方解约"
        bid.decided_at = _now()

    if sale.paid_at is not None:
        ret = SalvageReturn(
            claim_id=sale.claim_id,
            kind=ReturnKind.BUYER_REFUND,
            amount=sale.amount,
            status=ReturnStatus.OPEN,
            reason=f"成交单 #{sale.id} 解约，退还买方 {sale.buyer_name} 已付成交款",
            sale_id=sale.id,
            opened_by_id=officer.id,
        )
        db.add(ret)
        db.flush()
        _add_event(
            db,
            "refund_opened",
            f"建立买方退款事项 #{ret.id}，金额 {sale.amount} 元，凭证号 {sale.payment_ref}",
            sale_id=sale.id,
        )
    db.commit()
    db.refresh(sale)
    return sale


def settle_return(db: Session, return_id: int, data, officer: User) -> SalvageReturn:
    ret = db.get(SalvageReturn, return_id)
    if ret is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "返还事项不存在")
    if ret.status == ReturnStatus.SETTLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "返还事项已办结，不能重复登记")
    ret.status = ReturnStatus.SETTLED
    ret.settled_by_id = officer.id
    ret.settled_at = _now()
    if data.note:
        ret.reason = f"{ret.reason}（办结备注：{data.note}）"
    _add_event(
        db,
        "return_settled",
        f"返还事项 #{ret.id}（{ret.kind.value}）办结，金额 {ret.amount} 元",
        sale_id=ret.sale_id,
    )
    db.commit()
    db.refresh(ret)
    return ret


def salvage_offset_total(db: Session, claim_id: int) -> Decimal:
    """已交接成交单累计冲减未付赔款的金额，供合同核算实时扣减。"""
    total = D("0")
    rows = db.scalars(
        select(SalvageProceedsAllocation)
        .join(SalvageSale, SalvageSale.id == SalvageProceedsAllocation.sale_id)
        .where(
            SalvageSale.claim_id == claim_id,
            SalvageProceedsAllocation.kind == "offset_indemnity",
            SalvageSale.status == SaleStatus.HANDED_OVER,
        )
    ).all()
    for row in rows:
        total += row.amount
    return total
