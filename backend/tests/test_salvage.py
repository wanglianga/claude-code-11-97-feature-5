"""残值出售与交接端到端场景。

覆盖：授权前置与撤回、出售资格门槛、报价截止、单件 vs 不可拆打包成交规则、
双专员并发确认、重复支付、提货凭证授权校验、交接终态、残值冲减未付赔款、
案件结清后的业主返还、打包解约买方退款、角色权限与标的不可重复占用。
"""
import threading
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.enums import AuthorizationStatus
from app.main import app
from app.models import SalvageAuthorization, SalvageBid


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

def board(client, auth):
    r = client.get("/claims/1/salvage", headers=auth["sun"])
    assert r.status_code == 200, r.text
    return r.json()


def asset_id(client, auth, code: str) -> int:
    return next(a["id"] for a in board(client, auth)["assets"] if a["code"] == code)


def grant(client, auth, code: str):
    aid = asset_id(client, auth, code)
    r = client.post(
        f"/salvage/assets/{aid}/authorization",
        json={"scope_note": "同意残值公开竞价处置", "granted_by_name": "张报案"},
        headers=auth["reporter"],
    )
    assert r.status_code == 201, r.text
    return aid


def bid(client, auth, buyer, kind, amount, codes, minutes=60, officer="sun"):
    return client.post(
        "/claims/1/salvage/bids",
        json={
            "buyer_name": buyer,
            "kind": kind,
            "amount": str(amount),
            "asset_codes": codes,
            "expires_in_minutes": minutes,
            "indivisible_note": "打包报价不可拆分" if kind == "bundle" else "",
            "pickup_commitment": "承诺按预约时段自行搬运并清理现场",
        },
        headers=auth[officer],
    )


def award(client, auth, bid_ids, officer="sun"):
    return client.post(
        "/claims/1/salvage/awards", json={"bid_ids": bid_ids}, headers=auth[officer]
    )


def pay_sale(client, auth, sale_id, officer="sun"):
    return client.post(
        f"/salvage/sales/{sale_id}/payment",
        json={"payment_ref": f"TX-{sale_id}-OK"},
        headers=auth[officer],
    )


def pickup(client, auth, sale_id, appointment="2026-12-02 10:00"):
    return client.post(
        f"/salvage/sales/{sale_id}/pickup",
        json={"pickup_appointment": appointment},
        headers=auth["sun"],
    )


def handover(client, auth, sale_id):
    return client.post(
        f"/salvage/sales/{sale_id}/handover",
        json={"handover_note": "现场核验一致，交接完成"},
        headers=auth["sun"],
    )


def settle_full_claim(client, auth):
    """把案件赔款全部付清（25000 + 8000），用于“案件已结清”场景。"""
    r = client.post(
        "/claims/1/batches",
        json={"kind": "partial", "item_ids": [1, 2]},
        headers=auth["adjuster"],
    )
    bid1 = r.json()["id"]
    client.post(f"/batches/{bid1}/accept", json={"accepted": True}, headers=auth["reporter"])
    client.post(f"/batches/{bid1}/pay", json={"gateway_outcome": "success"}, headers=auth["zhao"])

    r = client.post(
        "/items/3/material-request",
        json={"request_note": "补充吊顶凭证"},
        headers=auth["adjuster"],
    )
    mid = r.json()["id"]
    client.post(
        f"/materials/{mid}/submit",
        json={"file_name": "p.pdf", "file_note": "凭证"},
        headers=auth["reporter"],
    )
    client.post("/items/3/recognize", json={"approved_amount": "8000.00"}, headers=auth["surveyor"])
    client.post(
        f"/materials/{mid}/review", json={"accept": True, "review_note": "ok"}, headers=auth["adjuster"]
    )
    r = client.post(
        "/claims/1/batches",
        json={"kind": "partial", "item_ids": [3]},
        headers=auth["adjuster"],
    )
    bid2 = r.json()["id"]
    client.post(f"/batches/{bid2}/accept", json={"accepted": True}, headers=auth["reporter"])
    client.post(f"/batches/{bid2}/pay", json={"gateway_outcome": "success"}, headers=auth["zhao"])


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

def test_seed_board_contains_abc_assets(client, auth):
    data = board(client, auth)
    codes = {a["code"]: a for a in data["assets"]}
    assert set(codes) == {"A", "B", "C"}
    assert codes["A"]["min_recovery_price"] == "7000.00"
    assert codes["B"]["min_recovery_price"] == "6000.00"
    assert codes["A"]["eligibility"] == "eligible"
    assert codes["C"]["eligibility"] == "title_disputed"
    assert all(a["authorization"]["status"] == "pending" for a in data["assets"])


def test_bid_requires_authorization_eligibility_and_reserve_price(client, auth):
    # 未授权不能报价
    r = bid(client, auth, "周收购", "single", 9000, ["A"])
    assert r.status_code == 409 and "授权" in r.json()["detail"]
    # 权属争议标的 C 不能加入竞价
    grant(client, auth, "C")
    r = bid(client, auth, "周收购", "single", 2000, ["C"])
    assert r.status_code == 409 and "title_disputed" in r.json()["detail"]
    # 授权 A 后可报单件，但低于底价 7000 被拒
    grant(client, auth, "A")
    r = bid(client, auth, "周收购", "single", 6000, ["A"])
    assert r.status_code == 409 and "底价" in r.json()["detail"]
    r = bid(client, auth, "周收购", "single", 9000, ["A"])
    assert r.status_code == 201, r.text
    # 单件报价只能含一个标的；打包至少两个
    r = bid(client, auth, "周收购", "single", 17000, ["A", "B"])
    assert r.status_code == 400
    grant(client, auth, "B")
    r = bid(client, auth, "周收购", "bundle", 1000, ["A"])
    assert r.status_code == 400


def test_separate_vs_bundle_options_and_separate_award_flow(client, auth):
    """题设示例：分开 17000 vs 打包 19000；选择分开成交，两件独立交接并冲减未付赔款。"""
    grant(client, auth, "A")
    grant(client, auth, "B")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    bid(client, auth, "周收购", "single", 8000, ["B"])
    r = bid(client, auth, "周收购", "bundle", 19000, ["A", "B"])
    assert r.status_code == 201

    data = board(client, auth)
    opts = data["award_options"]
    assert opts["separate_plan"]["ready_total"] == "17000.00"
    bundle_line = next(l for l in opts["bundle_plans"]["lines"] if l["asset_codes"] == ["A", "B"])
    assert bundle_line["amount"] == "19000.00" and bundle_line["ready"] is True
    assert "19000" in opts["recommendation"] and "17000" in opts["recommendation"]

    single_ids = [
        b["id"] for b in data["bids"] if b["kind"] == "single" and b["status"] == "submitted"
    ]
    assert len(single_ids) == 2
    r = award(client, auth, single_ids)
    assert r.status_code == 200, r.text
    data = r.json()
    sales = data["sales"]
    assert len(sales) == 2
    assert all(s["award_rule"] == "separate" for s in sales)
    # 打包报价因标的被占用而落选
    bundle = next(b for b in data["bids"] if b["kind"] == "bundle")
    assert bundle["status"] == "superseded"

    # 逐件收款、预约、交接
    for sale in sales:
        assert pay_sale(client, auth, sale["id"]).status_code == 200
        assert pickup(client, auth, sale["id"]).status_code == 200
        r = handover(client, auth, sale["id"])
        assert r.status_code == 200, r.text
        assert r.json()["sales"][0]["status"] == "handed_over"

    detail = client.get("/claims/1", headers=auth["reporter"]).json()
    # 累计残值冲减 17000；初始剩余责任 25000 → 剩余 8000
    assert detail["money"]["salvage_offset_total"] == "17000.00"
    assert detail["money"]["remaining_liability"] == "8000.00"

    data = board(client, auth)
    assert data["summary"]["handed_over_count"] == 2
    # 已交接标的不能再接受报价，也不能撤销成交
    r = bid(client, auth, "新买方", "single", 99999, ["A"])
    assert r.status_code == 409 and "占用" in r.json()["detail"]
    handed_sale_id = data["sales"][0]["id"]
    r = client.post(
        f"/salvage/sales/{handed_sale_id}/cancel",
        json={"cancel_reason": "后来报价更高"},
        headers=auth["sun"],
    )
    assert r.status_code == 409 and "交接" in r.json()["detail"]


def test_bundle_blocked_by_b_inspection_but_a_can_still_deliver(client, auth):
    """B 临时继续查验：打包整包暂停，分开成交下 A 仍可交付；B 恢复后可继续办理。"""
    grant(client, auth, "A")
    grant(client, auth, "B")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    bid(client, auth, "周收购", "single", 8000, ["B"])
    bid(client, auth, "周收购", "bundle", 19000, ["A", "B"])

    bid_b = asset_id(client, auth, "B")
    r = client.post(
        f"/salvage/assets/{bid_b}/eligibility",
        json={"eligibility": "inspection_held", "note": "B 需继续保留用于责任查验"},
        headers=auth["sun"],
    )
    assert r.status_code == 200

    opts = board(client, auth)["award_options"]
    bundle_line = opts["bundle_plans"]["lines"][0]
    assert bundle_line["ready"] is False
    assert any("B" in p for p in bundle_line["blockers"])
    a_line = next(l for l in opts["separate_plan"]["lines"] if l["asset_code"] == "A")
    assert a_line["ready"] is True

    bundle_bid_id = next(
        b["id"] for b in board(client, auth)["bids"] if b["kind"] == "bundle"
    )
    r = award(client, auth, [bundle_bid_id])
    assert r.status_code == 409 and "inspection_held" in r.json()["detail"]
    # A 单件仍可成交交付（B 的查验不拖累 A）
    data = board(client, auth)
    a_bid = next(b for b in data["bids"] if b["kind"] == "single" and b["assets"][0]["asset_code"] == "A")
    r = award(client, auth, [a_bid["id"]])
    assert r.status_code == 200, r.text
    a_sale = next(s for s in r.json()["sales"] if s["assets"][0]["asset_code"] == "A")
    pay_sale(client, auth, a_sale["id"])
    pickup(client, auth, a_sale["id"])
    handover(client, auth, a_sale["id"])

    # B 恢复可提取后，其单件报价仍可成交
    r = client.post(
        f"/salvage/assets/{bid_b}/eligibility",
        json={"eligibility": "eligible", "note": "查验结束，释放 B"},
        headers=auth["sun"],
    )
    assert r.status_code == 200
    data = board(client, auth)
    b_bid = next(b for b in data["bids"] if b["kind"] == "single" and b["assets"][0]["asset_code"] == "B")
    assert b_bid["status"] == "submitted"
    r = award(client, auth, [b_bid["id"]])
    assert r.status_code == 200
    b_sale = next(s for s in r.json()["sales"] if s["assets"][0]["asset_code"] == "B")
    pay_sale(client, auth, b_sale["id"])
    pickup(client, auth, b_sale["id"])
    r = handover(client, auth, b_sale["id"])
    assert r.status_code == 200


def test_expired_bid_cannot_be_awarded(client, auth):
    grant(client, auth, "A")
    bid(client, auth, "周收购", "single", 9000, ["A"], minutes=1)
    data = board(client, auth)
    bid_id = next(b["id"] for b in data["bids"] if b["assets"][0]["asset_code"] == "A")

    # 人工把截止时间调到过去
    db = SessionLocal()
    try:
        row = db.get(SalvageBid, bid_id)
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
    finally:
        db.close()

    r = award(client, auth, [bid_id])
    assert r.status_code == 409
    # 惰性过期已把报价置为 expired，确认时以过期/截止原因拒绝，绝不允许成交
    assert "截止" in r.json()["detail"] or "expired" in r.json()["detail"]
    data = board(client, auth)
    assert next(b for b in data["bids"] if b["id"] == bid_id)["status"] == "expired"


def test_two_officers_concurrent_award_only_one_succeeds(client, auth):
    """两名残值专员同时确认含 A 的报价：行锁串行化，只有一笔成交，标的不被重复占用。"""
    grant(client, auth, "A")
    bid(client, auth, "买方甲", "single", 9000, ["A"])
    bid(client, auth, "买方乙", "single", 9200, ["A"])
    data = board(client, auth)
    ids = sorted(b["id"] for b in data["bids"] if b["status"] == "submitted")
    assert len(ids) == 2

    results, errors = [], []
    barrier = threading.Barrier(2)
    sun_token = auth["sun"]["Authorization"]
    li_token = auth["li"]["Authorization"]

    def do(token, bid_id):
        local_client = TestClient(app)
        barrier.wait()
        resp = local_client.post(
            "/claims/1/salvage/awards",
            json={"bid_ids": [bid_id]},
            headers={"Authorization": token},
        )
        (results if resp.status_code == 200 else errors).append(resp.status_code)

    t1 = threading.Thread(target=do, args=(sun_token, ids[0]))
    t2 = threading.Thread(target=do, args=(li_token, ids[1]))
    t1.start(); t2.start(); t1.join(); t2.join()

    assert len(results) == 1
    assert errors == [409]
    data = board(client, auth)
    active_sales = [s for s in data["sales"] if s["status"] != "cancelled"]
    assert len(active_sales) == 1
    statuses = {b["status"] for b in data["bids"]}
    assert "awarded" in statuses and "superseded" in statuses


def test_duplicate_payment_is_rejected(client, auth):
    grant(client, auth, "A")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    bid_id = board(client, auth)["bids"][0]["id"]
    sale_id = award(client, auth, [bid_id]).json()["sales"][0]["id"]

    assert pay_sale(client, auth, sale_id).status_code == 200
    r = pay_sale(client, auth, sale_id)
    assert r.status_code == 409 and "重复支付" in r.json()["detail"]


def test_withdrawn_authorization_voids_bids_and_blocks_voucher(client, auth):
    aid = grant(client, auth, "A")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    data = board(client, auth)
    bid_id = data["bids"][0]["id"]

    # 业主撤回尚未成交的授权：在途报价失效
    r = client.post(
        f"/salvage/assets/{aid}/authorization/withdraw",
        json={"withdraw_note": "业主暂不打算出售 A"},
        headers=auth["reporter"],
    )
    assert r.status_code == 200, r.text
    data = board(client, auth)
    assert next(b for b in data["bids"] if b["id"] == bid_id)["status"] == "rejected"
    assert award(client, auth, [bid_id]).status_code == 409

    # 重新授权后可重新报价成交；成交后撤回被拒
    grant(client, auth, "A")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    new_bid_id = max(b["id"] for b in board(client, auth)["bids"])
    sale_id = award(client, auth, [new_bid_id]).json()["sales"][0]["id"]
    r = client.post(
        f"/salvage/assets/{aid}/authorization/withdraw",
        json={"withdraw_note": "成交后反悔"},
        headers=auth["reporter"],
    )
    assert r.status_code == 409 and "成交" in r.json()["detail"]

    # 已收款但授权失效：不能发出提货凭证
    pay_sale(client, auth, sale_id)
    db = SessionLocal()
    try:
        latest = db.scalars(
            select(SalvageAuthorization)
            .where(SalvageAuthorization.asset_id == aid)
            .order_by(SalvageAuthorization.id.desc())
        ).first()
        latest.status = AuthorizationStatus.WITHDRAWN
        db.commit()
    finally:
        db.close()
    r = pickup(client, auth, sale_id)
    assert r.status_code == 409 and "授权" in r.json()["detail"]

    # 恢复授权后提货凭证可签发并完成交接
    db = SessionLocal()
    try:
        latest = db.scalars(
            select(SalvageAuthorization)
            .where(SalvageAuthorization.asset_id == aid)
            .order_by(SalvageAuthorization.id.desc())
        ).first()
        latest.status = AuthorizationStatus.AUTHORIZED
        db.commit()
    finally:
        db.close()
    assert pickup(client, auth, sale_id).status_code == 200
    assert handover(client, auth, sale_id).status_code == 200


def test_settled_claim_opens_owner_return_without_rewriting_history(client, auth):
    settle_full_claim(client, auth)
    detail = client.get("/claims/1", headers=auth["reporter"]).json()
    assert detail["money"]["remaining_liability"] == "0.00"
    assert detail["money"]["succeeded_total"] == "33000.00"

    grant(client, auth, "A")
    bid(client, auth, "周收购", "single", 9000, ["A"])
    bid_id = board(client, auth)["bids"][0]["id"]
    sale_id = award(client, auth, [bid_id]).json()["sales"][0]["id"]
    pay_sale(client, auth, sale_id)
    pickup(client, auth, sale_id)
    r = handover(client, auth, sale_id)
    assert r.status_code == 200
    data = r.json()

    # 案件已结清：9000 全部转为业主返还事项，不产生冲减、不回写历史赔款
    sale = next(s for s in data["sales"] if s["id"] == sale_id)
    assert sale["allocations"] == [
        {
            "kind": "owner_return",
            "amount": "9000.00",
            "note": sale["allocations"][0]["note"],
            "return_id": sale["allocations"][0]["return_id"],
        }
    ]
    ret = next(r for r in data["returns"] if r["kind"] == "owner_return")
    assert ret["amount"] == "9000.00" and ret["status"] == "open"
    assert data["summary"]["offset_total"] == "0.00"

    # 历史赔款原样保留
    detail = client.get("/claims/1", headers=auth["reporter"]).json()
    assert detail["money"]["succeeded_total"] == "33000.00"
    assert len([p for p in detail["payments"] if p["status"] == "succeeded"]) == 2

    # 返还事项办结
    r = client.post(
        f"/salvage/returns/{ret['id']}/settle",
        json={"note": "转账业主账户"},
        headers=auth["sun"],
    )
    assert r.status_code == 200
    assert next(x for x in r.json()["returns"] if x["id"] == ret["id"])["status"] == "settled"


def test_bundle_cancel_after_payment_creates_buyer_refund(client, auth):
    grant(client, auth, "A")
    grant(client, auth, "B")
    bid(client, auth, "周收购", "bundle", 19000, ["A", "B"])
    bid_id = board(client, auth)["bids"][0]["id"]
    sale_id = award(client, auth, [bid_id]).json()["sales"][0]["id"]
    pay_sale(client, auth, sale_id)

    # B 又被查验占用，整包无法交接，双方同意解约
    bid_b = asset_id(client, auth, "B")
    client.post(
        f"/salvage/assets/{bid_b}/eligibility",
        json={"eligibility": "inspection_held", "note": "再次查验"},
        headers=auth["sun"],
    )
    r = client.post(
        f"/salvage/sales/{sale_id}/cancel",
        json={"cancel_reason": "B 查验无法按时交接，双方同意解除打包成交"},
        headers=auth["sun"],
    )
    assert r.status_code == 200, r.text
    data = r.json()
    sale = next(s for s in data["sales"] if s["id"] == sale_id)
    assert sale["status"] == "cancelled"
    refund = next(r for r in data["returns"] if r["kind"] == "buyer_refund")
    assert refund["amount"] == "19000.00" and refund["status"] == "open"

    # 解约后标的释放，可重新单件报价成交
    client.post(
        f"/salvage/assets/{bid_b}/eligibility",
        json={"eligibility": "eligible", "note": "查验结束"},
        headers=auth["sun"],
    )
    r = bid(client, auth, "新买方", "single", 7500, ["A"])
    assert r.status_code == 201


def test_award_collection_cannot_duplicate_asset(client, auth):
    grant(client, auth, "A")
    bid(client, auth, "买方甲", "single", 9000, ["A"])
    bid(client, auth, "买方乙", "single", 9100, ["A"])
    ids = [b["id"] for b in board(client, auth)["bids"]]
    r = award(client, auth, ids)
    assert r.status_code == 409 and "重复占用" in r.json()["detail"]


def test_salvage_role_permissions(client, auth):
    # 报案人不能登记标的
    r = client.post(
        "/claims/1/salvage/assets",
        json={
            "code": "D",
            "title": "x",
            "owner_name": "张报案",
            "min_recovery_price": "100.00",
            "eligibility": "eligible",
        },
        headers=auth["reporter"],
    )
    assert r.status_code == 403
    # 残值专员不能代替业主授权
    aid = asset_id(client, auth, "A")
    r = client.post(
        f"/salvage/assets/{aid}/authorization",
        json={},
        headers=auth["sun"],
    )
    assert r.status_code == 403
    # 未认证拒绝
    assert client.get("/claims/1/salvage").status_code == 401
