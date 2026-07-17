"""校园卡生命周期、卡务订单和虚拟安全卡测试。"""

import sqlite3
from dataclasses import replace
from pathlib import Path

import core.card_service as card_service_module
from core.card_service import CardService, REPLACEMENT_FEE_CENTS
from core.db_manager import DatabaseManager
from models.card import CardStatus


def create_card_database(tmp_path, monkeypatch) -> tuple[DatabaseManager, int]:
    """创建隔离数据库、活动学生并接线卡片服务。"""
    database = DatabaseManager(str(tmp_path / "cards.db"))
    monkeypatch.setattr(card_service_module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES (?, ?, 'active')",
        ("S-CARD-001", "测试学生"),
    )
    return database, student_id


def issue_test_card(student_id: int, card_number: str = "CARD00000001") -> dict:
    """使用发卡管理员发行测试卡。"""
    return CardService.issue_card(
        student_id,
        card_number,
        actor_role="card_admin",
        actor_username="card_operator",
    )


def test_initial_issue_is_free_and_card_number_is_not_stored(
    tmp_path, monkeypatch
) -> None:
    """首次发卡应免费，且数据库不得保存明文卡号。"""
    database, student_id = create_card_database(tmp_path, monkeypatch)

    result = issue_test_card(student_id)

    assert result["success"]
    assert result["amount_cents"] == 0
    cards = database.execute_query("SELECT * FROM cards")
    assert cards[0]["card_number_masked"] == "CA******0001"
    assert "CARD00000001" not in str(cards[0])
    orders = database.execute_query("SELECT * FROM card_orders")
    assert orders[0]["order_type"] == "initial_issue"
    assert orders[0]["amount_cents"] == 0
    assert orders[0]["status"] == "waived"


def test_student_can_have_only_one_active_primary_card(tmp_path, monkeypatch) -> None:
    """同一学生不能重复发行有效主卡。"""
    _, student_id = create_card_database(tmp_path, monkeypatch)

    first = issue_test_card(student_id)
    second = issue_test_card(student_id, "CARD00000002")

    assert first["success"]
    assert not second["success"]
    assert "已有有效主卡" in second["error"]


def test_duplicate_card_number_returns_friendly_error(tmp_path, monkeypatch) -> None:
    """重复卡号应返回中文业务错误而不是数据库表名。"""
    database, first_student_id = create_card_database(tmp_path, monkeypatch)
    second_student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) VALUES (?, ?, 'active')",
        ("S-CARD-002", "第二学生"),
    )
    assert issue_test_card(first_student_id)["success"]

    duplicate = issue_test_card(second_student_id)

    assert not duplicate["success"]
    assert duplicate["error"] == "卡号已存在，不能重复发卡"
    assert "cards" not in duplicate["error"]


def test_status_machine_records_history_and_rejects_invalid_transition(
    tmp_path, monkeypatch
) -> None:
    """挂失、解挂和注销应遵循状态机并保留历史。"""
    database, student_id = create_card_database(tmp_path, monkeypatch)
    card_id = issue_test_card(student_id)["card_id"]

    lost = CardService.change_status(
        card_id,
        CardStatus.LOST,
        "学生报告遗失",
        actor_role="card_admin",
        actor_username="card_operator",
    )
    active = CardService.change_status(
        card_id,
        CardStatus.ACTIVE,
        "学生找回卡片",
        actor_role="card_admin",
        actor_username="card_operator",
    )
    revoked = CardService.change_status(
        card_id,
        CardStatus.REVOKED,
        "学生离校注销",
        actor_role="card_admin",
        actor_username="card_operator",
    )
    invalid = CardService.change_status(
        card_id,
        CardStatus.ACTIVE,
        "尝试恢复注销卡",
        actor_role="card_admin",
        actor_username="card_operator",
    )

    assert lost["success"] and active["success"] and revoked["success"]
    assert not invalid["success"]
    assert database.execute_query(
        "SELECT active FROM card_bindings WHERE card_id = ?", (card_id,)
    ) == [{"active": 0}]
    history = database.execute_query(
        "SELECT new_status FROM card_status_history WHERE card_id = ? ORDER BY id",
        (card_id,),
    )
    assert [item["new_status"] for item in history] == [
        "active",
        "lost",
        "active",
        "revoked",
    ]


def test_replacement_revokes_old_card_and_creates_fixed_fee_order(
    tmp_path, monkeypatch
) -> None:
    """补卡应原子替换主卡并创建固定 2000 分待支付订单。"""
    database, student_id = create_card_database(tmp_path, monkeypatch)
    old_card_id = issue_test_card(student_id)["card_id"]
    CardService.change_status(
        old_card_id,
        CardStatus.LOST,
        "补卡前挂失",
        actor_role="card_admin",
        actor_username="card_operator",
    )

    result = CardService.replace_card(
        student_id,
        "CARD00000002",
        "遗失后申请补卡",
        actor_role="card_admin",
        actor_username="card_operator",
    )

    assert result["success"]
    assert result["amount_cents"] == REPLACEMENT_FEE_CENTS == 2000
    assert result["payment_status"] == "pending_payment"
    assert database.execute_query(
        "SELECT status FROM cards WHERE id = ?", (old_card_id,)
    ) == [{"status": "replaced"}]
    active_bindings = database.execute_query(
        "SELECT card_id FROM card_bindings WHERE student_id = ? AND active = 1",
        (student_id,),
    )
    assert active_bindings == [{"card_id": result["new_card_id"]}]
    replacement_order = database.execute_query(
        "SELECT amount_cents, status FROM card_orders WHERE order_no = ?",
        (result["order_no"],),
    )
    assert replacement_order == [{"amount_cents": 2000, "status": "pending_payment"}]


def test_virtual_card_rejects_tampering_replay_and_replaced_card(
    tmp_path, monkeypatch
) -> None:
    """虚拟卡应验证签名、单调计数器和卡片有效状态。"""
    _, student_id = create_card_database(tmp_path, monkeypatch)
    card_id = issue_test_card(student_id)["card_id"]
    token = CardService.create_virtual_token(card_id, 1, "door-challenge-001")

    tampered = CardService.verify_virtual_token(replace(token, counter=2))
    accepted = CardService.verify_virtual_token(token)
    replayed = CardService.verify_virtual_token(token)

    assert not tampered["success"]
    assert "签名" in tampered["error"]
    assert accepted == {"success": True, "card_id": card_id, "counter": 1}
    assert not replayed["success"]
    assert "计数器" in replayed["error"]

    replacement = CardService.replace_card(
        student_id,
        "CARD00000002",
        "虚拟卡补卡测试",
        actor_role="card_admin",
        actor_username="card_operator",
    )
    assert replacement["success"]
    try:
        CardService.create_virtual_token(card_id, 2, "door-challenge-002")
    except ValueError as error:
        assert "卡片无效" in str(error)
    else:
        raise AssertionError("已补换旧卡仍可生成虚拟令牌")


def test_card_service_enforces_permission_and_database_fee_constraint(
    tmp_path, monkeypatch
) -> None:
    """教师不得发卡，数据库也必须拒绝错误补卡金额。"""
    database, student_id = create_card_database(tmp_path, monkeypatch)
    denied = CardService.issue_card(
        student_id,
        "CARD00000001",
        actor_role="teacher",
        actor_username="teacher_user",
    )
    assert not denied["success"]
    assert "权限不足" in denied["error"]

    with sqlite3.connect(database.db_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for index in (1, 2):
            connection.execute(
                "INSERT INTO cards "
                "(public_id, card_number_digest, card_number_masked, status, "
                "credential_id, issued_at, updated_at) "
                "VALUES (?, ?, ?, 'active', ?, ?, ?)",
                (
                    f"public-{index}",
                    f"digest-{index}",
                    f"CA****000{index}",
                    f"credential-{index}",
                    "2026-07-17T00:00:00+08:00",
                    "2026-07-17T00:00:00+08:00",
                ),
            )
        try:
            connection.execute(
                "INSERT INTO card_orders "
                "(order_no, order_type, student_id, old_card_id, new_card_id, "
                "amount_cents, status, created_at) "
                "VALUES ('INVALID', 'replacement', ?, 1, 2, 1999, "
                "'pending_payment', '2026-07-17T00:00:00+08:00')",
                (student_id,),
            )
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("数据库接受了非 2000 分补卡订单")


def test_phase6_card_service_does_not_access_finance_or_access_domains() -> None:
    """Phase 6 卡片服务不得提前读取钱包、账务或门禁表。"""
    source = Path("core/card_service.py").read_text(encoding="utf-8")
    for forbidden_name in (
        "wallet_accounts",
        "ledger_transactions",
        "ledger_entries",
        "access_permissions",
    ):
        assert forbidden_name not in source


def test_teacher_cannot_read_card_list(tmp_path, monkeypatch) -> None:
    """教师直接调用服务也不得读取校园卡列表。"""
    create_card_database(tmp_path, monkeypatch)

    try:
        CardService.list_cards(actor_role="teacher")
    except PermissionError as error:
        assert "权限不足" in str(error)
    else:
        raise AssertionError("教师绕过页面读取了校园卡列表")
