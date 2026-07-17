"""消费终端离线流水批量补传协议集成测试。"""

import base64
import time
from dataclasses import asdict, replace
from datetime import datetime

import pytest

import core.account_service as account_module
import core.card_service as card_module
import core.consumption_terminal_service as terminal_module
import core.ledger_service as ledger_module
import core.offline_transaction_service as transaction_module
import core.offline_wallet_service as offline_module
from core.account_service import AccountService
from core.api_server import create_api_app
from core.card_service import CardService
from core.consumption_terminal_service import ConsumptionTerminalService
from core.db_manager import DatabaseManager
from core.ledger_service import LedgerService
from core.offline_wallet_service import OfflineWalletService
from models.offline_wallet import SignedTerminalRequest


def create_consumption_api_environment(tmp_path, monkeypatch) -> dict:
    """创建隔离钱包、卡片、终端和 Flask 测试客户端。"""
    database = DatabaseManager(str(tmp_path / "consumption-api.db"))
    for module in (
        account_module, card_module, terminal_module, ledger_module,
        transaction_module, offline_module,
    ):
        monkeypatch.setattr(module, "db", database)
    student_id = database.execute_insert(
        "INSERT INTO students (student_no, name, status) "
        "VALUES ('S-CONSUME-API', '消费接口学生', 'active')"
    )
    account = AccountService.open_account(
        student_id, actor_role="finance_operator", actor_username="operator_a"
    )
    card = CardService.issue_card(
        student_id, "CONSUMEAPI001", actor_role="card_admin", actor_username="card_a"
    )
    LedgerService.post_recharge(
        account["account_id"], 20_000, "CONSUME-API-INITIAL",
        actor_role="system", actor_username="payment_service",
    )
    terminal = ConsumptionTerminalService.register(
        "CONSUME-TERM-1", "消费接口终端", actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    wallet = OfflineWalletService.allocate(
        card["card_id"], 5_000, datetime.now().astimezone().date(),
        actor_role="finance_operator", actor_username="operator_a",
    )
    app = create_api_app()
    app.config.update(TESTING=True)
    return {
        "database": database, "client": app.test_client(), "account": account,
        "terminal": terminal, "wallet": wallet, "card": card,
    }


def signed_terminal_headers(terminal: dict, payload: dict, sequence: int) -> dict:
    """生成消费终端协议签名请求头。"""
    request = SignedTerminalRequest(
        terminal_code=terminal["terminal_code"],
        protocol_version=terminal["protocol_version"],
        key_version=terminal["key_version"],
        request_id=f"CONSUME-REQ-{sequence}",
        nonce=f"CONSUME-NONCE-{sequence}",
        timestamp=int(time.time()),
        payload_sha256=ConsumptionTerminalService.payload_digest(payload),
        signature="",
    )
    request = replace(
        request,
        signature=ConsumptionTerminalService.sign_request(
            request, base64.b64decode(terminal["terminal_key"])
        ),
    )
    return {
        "X-Terminal-Code": request.terminal_code,
        "X-Protocol-Version": str(request.protocol_version),
        "X-Key-Version": str(request.key_version),
        "X-Request-ID": request.request_id,
        "X-Nonce": request.nonce,
        "X-Timestamp": str(request.timestamp),
        "X-Payload-SHA256": request.payload_sha256,
        "X-Signature": request.signature,
    }


def create_purchase(env: dict, amount: int, counter: int, transaction_no: str):
    """使用环境中的签名钱包创建一笔离线消费。"""
    return OfflineWalletService.create_offline_purchase(
        env["wallet"], amount, counter, env["terminal"]["terminal_code"],
        base64.b64decode(env["terminal"]["terminal_key"]), datetime.now().astimezone(),
        transaction_no,
    )[1]


def test_signed_batch_upload_settles_and_request_replay_is_rejected(tmp_path, monkeypatch) -> None:
    """合法签名批次应完成结算，同一请求 ID 或随机数不得重放。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    purchase = create_purchase(env, 1_000, 1, "CONSUME-API-TXN-0001")
    payload = {"transactions": [asdict(purchase)]}
    headers = signed_terminal_headers(env["terminal"], payload, 1)

    accepted = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload, headers=headers
    )
    replayed = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload, headers=headers
    )

    assert accepted.status_code == 200
    assert accepted.get_json()["results"][0]["status"] == "settled"
    assert replayed.status_code == 400
    assert "已处理" in replayed.get_json()["error"]
    account = AccountService.get_account(
        env["account"]["account_id"], actor_role="finance_operator"
    )
    assert account["balance_cents"] == 19_000
    assert account["available_balance_cents"] == 15_000
    assert env["database"].get_table_count("consumption_terminal_requests") == 1


def test_payload_tampering_and_old_key_after_rotation_are_rejected(tmp_path, monkeypatch) -> None:
    """载荷摘要篡改及轮换后的旧版本密钥必须在业务处理前拒绝。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    purchase = create_purchase(env, 500, 1, "CONSUME-API-TXN-0002")
    payload = {"transactions": [asdict(purchase)]}
    headers = signed_terminal_headers(env["terminal"], payload, 2)
    tampered = {"transactions": [{**asdict(purchase), "amount_cents": 600}]}

    tampered_response = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=tampered, headers=headers
    )
    ConsumptionTerminalService.rotate_key(
        env["terminal"]["terminal_id"], actor_role="terminal_admin",
        actor_username="terminal_a",
    )
    old_key_response = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload,
        headers=signed_terminal_headers(env["terminal"], payload, 3),
    )

    assert tampered_response.status_code == 400
    assert "摘要" in tampered_response.get_json()["error"]
    assert old_key_response.status_code == 400
    assert "密钥版本" in old_key_response.get_json()["error"]
    assert env["database"].get_table_count("offline_transactions") == 0


def test_batch_returns_per_item_errors_and_enforces_count_limit(tmp_path, monkeypatch) -> None:
    """单笔坏流水不阻塞合法流水，超过五十笔的批次整体拒绝。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    purchase = create_purchase(env, 500, 1, "CONSUME-API-TXN-0003")
    invalid = {**asdict(purchase), "terminal_code": "OTHER-TERM"}
    payload = {"transactions": [asdict(purchase), invalid]}
    response = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload,
        headers=signed_terminal_headers(env["terminal"], payload, 4),
    )
    oversized = {"transactions": [asdict(purchase)] * 51}
    oversized_response = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=oversized,
        headers=signed_terminal_headers(env["terminal"], oversized, 5),
    )

    results = response.get_json()["results"]
    assert response.status_code == 200
    assert results[0]["success"] is True
    assert results[1]["success"] is False
    assert "身份不一致" in results[1]["error"]
    assert oversized_response.status_code == 400
    assert "50" in oversized_response.get_json()["error"]


def test_expired_request_and_unbounded_replay_identifier_are_rejected(tmp_path, monkeypatch) -> None:
    """超时请求和超长防重放标识不得写入终端请求记录。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    purchase = create_purchase(env, 500, 1, "CONSUME-API-TXN-0004")
    payload = {"transactions": [asdict(purchase)]}
    expired_headers = signed_terminal_headers(env["terminal"], payload, 6)
    expired_headers["X-Timestamp"] = str(int(time.time()) - 301)
    oversized_headers = signed_terminal_headers(env["terminal"], payload, 7)
    oversized_headers["X-Request-ID"] = "R" * 129

    expired = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload,
        headers=expired_headers,
    )
    oversized = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload,
        headers=oversized_headers,
    )

    assert expired.status_code == 400 and "时间戳" in expired.get_json()["error"]
    assert oversized.status_code == 400 and "请求 ID" in oversized.get_json()["error"]
    assert env["database"].get_table_count("consumption_terminal_requests") == 0
    assert env["database"].get_table_count("offline_transactions") == 0


def test_maximum_batch_of_fifty_transactions_settles_within_ten_seconds(
    tmp_path, monkeypatch
) -> None:
    """协议上限五十笔应在本地单节点十秒内完成，并保持逐笔账务一致。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    wallet = env["wallet"]
    key = base64.b64decode(env["terminal"]["terminal_key"])
    purchases = []
    occurred_at = datetime.now().astimezone()
    for counter in range(1, 51):
        wallet, purchase = OfflineWalletService.create_offline_purchase(
            wallet, 100, counter, env["terminal"]["terminal_code"], key, occurred_at,
            f"CONSUME-PERF-TXN-{counter:04d}",
        )
        purchases.append(asdict(purchase))
    payload = {"transactions": purchases}

    started_at = time.perf_counter()
    response = env["client"].post(
        "/api/v1/consumption/offline-transactions/batch", json=payload,
        headers=signed_terminal_headers(env["terminal"], payload, 8),
    )
    elapsed_seconds = time.perf_counter() - started_at

    results = response.get_json()["results"]
    assert response.status_code == 200
    assert len(results) == 50 and all(item["success"] for item in results)
    assert elapsed_seconds < 10
    assert env["database"].get_table_count("offline_transactions") == 50
    account = AccountService.get_account(
        env["account"]["account_id"], actor_role="finance_operator"
    )
    assert account["balance_cents"] == account["available_balance_cents"] == 15_000


def test_terminal_syncs_card_revocation_and_rejects_local_offline_purchase(
    tmp_path, monkeypatch
) -> None:
    """终端取得高优先级撤权集合后，必须在本地拒绝挂失卡离线消费。"""
    env = create_consumption_api_environment(tmp_path, monkeypatch)
    lost = CardService.change_status(
        env["card"]["card_id"], "lost", "终端撤权联调挂失",
        actor_role="card_admin", actor_username="card_a",
    )
    payload = {}
    response = env["client"].post(
        "/api/v1/consumption/revocations/current", json=payload,
        headers=signed_terminal_headers(env["terminal"], payload, 9),
    )

    assert lost["success"] and response.status_code == 200
    revocations = response.get_json()["revocations"]
    revoked_ids = {item["card_public_id"] for item in revocations}
    assert env["wallet"].card_public_id in revoked_ids
    with pytest.raises(ValueError, match="已同步撤权"):
        OfflineWalletService.create_offline_purchase(
            env["wallet"], 100, 1, env["terminal"]["terminal_code"],
            base64.b64decode(env["terminal"]["terminal_key"]),
            datetime.now().astimezone(), "CONSUME-REVOKED-TXN-0001",
            revoked_card_public_ids=revoked_ids,
        )
