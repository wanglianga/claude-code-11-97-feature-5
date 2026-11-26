"""虚构演示数据：保单（免赔 5000 / 上限 40000）、地震报案、三项损失、四个角色账号。

认可 18000、12000，第三项争议 8000（报案 10000）：
- 第三项两天后获认可时：分批先付 25000（=18000+12000-5000），再补 8000；
- 整案办理：稍后一次付 33000（=18000+12000+8000-5000，未超 40000 上限）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import Base, SessionLocal, engine
from .enums import AssetEligibility, AuthorizationStatus, ItemStatus, MaterialStatus, Role
from .models import (
    Claim,
    LossItem,
    Material,
    Policy,
    SalvageAsset,
    SalvageAuthorization,
    User,
)
from .services.auth import hash_password

SEED_USERS = [
    ("reporter", "张报案", Role.REPORTER, "test1234"),
    ("surveyor", "李查勘", Role.SURVEYOR, "test1234"),
    ("adjuster", "王理算", Role.ADJUSTER, "test1234"),
    ("officer_zhao", "赵复核", Role.PAY_OFFICER, "test1234"),
    ("officer_qian", "钱复核", Role.PAY_OFFICER, "test1234"),
    ("officer_sun", "孙残值", Role.SALVAGE_OFFICER, "test1234"),
    ("officer_li", "李残值", Role.SALVAGE_OFFICER, "test1234"),
]

# 残值标的演示数据：A/B 具备出售资格（底价 7000/6000），C 有权属争议不能加入竞价
SALVAGE_ASSET_SPECS = [
    {
        "code": "A",
        "title": "受损空调与家用电器残值",
        "price": 7000,
        "eligibility": AssetEligibility.ELIGIBLE,
        "pickup_window": "工作日 09:00-17:00（小区临时堆放点）",
        "title_note": "业主购置发票与现场清点单一致，权属登记为张报案",
    },
    {
        "code": "B",
        "title": "受损家具与可回收建材残值",
        "price": 6000,
        "eligibility": AssetEligibility.ELIGIBLE,
        "pickup_window": "工作日 14:00-18:00（须配合物业搬运通道）",
        "title_note": "家具与拆除建材归属业主，部分材料可能继续用于责任查验",
    },
    {
        "code": "C",
        "title": "权属待确认的寄存物品",
        "price": 1000,
        "eligibility": AssetEligibility.TITLE_DISPUTED,
        "pickup_window": "暂不开放提取",
        "title_note": "邻居主张该寄存物为其所有，权属争议未决，不具备普通出售资格",
    },
]


def _seed_salvage_assets(db: Session, claim: Claim, users: dict[str, User]) -> None:
    """幂等写入残值标的与待授权记录。"""
    for spec in SALVAGE_ASSET_SPECS:
        existing = db.scalar(
            select(SalvageAsset).where(
                SalvageAsset.claim_id == claim.id, SalvageAsset.code == spec["code"]
            )
        )
        if existing is not None:
            continue
        asset = SalvageAsset(
            claim_id=claim.id,
            code=spec["code"],
            title=spec["title"],
            owner_name="张报案",
            title_note=spec["title_note"],
            min_recovery_price=spec["price"],
            pickup_window=spec["pickup_window"],
            inspection_held=spec["eligibility"] == AssetEligibility.INSPECTION_HELD,
            eligibility=spec["eligibility"],
        )
        db.add(asset)
        db.flush()
        db.add(
            SalvageAuthorization(
                asset_id=asset.id,
                status=AuthorizationStatus.PENDING,
                scope_note="待业主出具处置授权",
                registered_by_id=users["officer_sun"].id,
            )
        )


def seed_all(db: Session) -> None:
    users: dict[str, User] = {}
    for username, display, role, pwd in SEED_USERS:
        existing = db.scalar(select(User).where(User.username == username))
        if existing is None:
            existing = User(
                username=username,
                display_name=display,
                role=role,
                password_hash=hash_password(pwd),
            )
            db.add(existing)
        users[username] = existing
    db.flush()

    existing_claim = db.scalar(select(Claim).where(Claim.claim_no == "CLM-2026-1120-01"))
    if existing_claim is not None:
        # 兼容旧库：报案已存在时仍补齐残值标的（幂等），不破坏既有业务数据
        _seed_salvage_assets(db, existing_claim, users)
        db.commit()
        return

    policy = Policy(
        policy_no="POL-EQ-2026-0088",
        subject="成都市温江区柳城街道自建房（建筑主体及室内财产）",
        coverage_start=date(2026, 1, 1),
        coverage_end=date(2026, 12, 31),
        deductible=5000,
        limit_amount=40000,
        payee_name="张报案",
        payee_account="6222 8888 0001 2026",
    )
    db.add(policy)
    db.flush()

    event_time = datetime(2026, 11, 20, 9, 15, tzinfo=timezone.utc)
    claim = Claim(
        claim_no="CLM-2026-1120-01",
        policy_id=policy.id,
        event_time=event_time,
        event_desc="2026-11-20 里氏 6.1 级地震，房屋墙体开裂、室内家具电器及装修受损",
    )
    db.add(claim)
    db.flush()

    items_spec = [
        {
            "title": "建筑主体墙体裂缝修复",
            "category": "building",
            "claimed": 20000,
            "status": ItemStatus.RECOGNIZED,
            "approved": 18000,
            "material": "房屋安全鉴定报告、维修报价单（3 家施工队比价）",
        },
        {
            "title": "室内家具与电器损失",
            "category": "indoor",
            "claimed": 15000,
            "status": ItemStatus.RECOGNIZED,
            "approved": 12000,
            "material": "受损家具电器照片、购买发票、残值评估单",
        },
        {
            "title": "室内吊顶与墙面装修损失",
            "category": "indoor",
            "claimed": 10000,
            "status": ItemStatus.DISPUTED,
            "approved": None,
            "material": "装修合同与付款凭证（关联性与金额待核实）",
        },
    ]
    for seq, spec in enumerate(items_spec, start=1):
        item = LossItem(
            claim_id=claim.id,
            seq=seq,
            title=spec["title"],
            category=spec["category"],
            claimed_amount=spec["claimed"],
            approved_amount=spec["approved"],
            status=spec["status"],
            revision=2 if spec["approved"] is not None else 1,
            dispute_reason=("吊顶脱落与本次地震的关联性及装修现值待补证核实，暂列争议 8000 元"
                            if spec["status"] == ItemStatus.DISPUTED else None),
        )
        db.add(item)
        db.flush()
        db.add(
            Material(
                item_id=item.id,
                status=MaterialStatus.ACCEPTED,
                request_note="报案初始材料",
                file_name=f"material-item-{seq}.zip",
                file_note=spec["material"],
                review_note="随案上传" if spec["status"] == ItemStatus.RECOGNIZED else "待查勘核实",
                requested_by_id=users["reporter"].id,
                reviewed_by_id=users["surveyor"].id,
            )
        )

    _seed_salvage_assets(db, claim, users)
    db.commit()


def reset_and_seed() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_all(db)
    finally:
        db.close()


if __name__ == "__main__":
    reset_and_seed()
    print("种子数据已写入：保单 POL-EQ-2026-0088 / 报案 CLM-2026-1120-01 / 7 个角色账号 / 残值标的 A、B、C")
