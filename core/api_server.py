"""Flask 设备协议入口，仅负责协议解析、鉴权接线和响应映射。"""

from dataclasses import asdict
from datetime import datetime
from typing import Any, Callable

from flask import Flask, jsonify, request

from core.access_service import AccessService
from core.device_service import DeviceService
from core.consumption_terminal_service import ConsumptionTerminalService
from core.offline_transaction_service import OfflineTransactionService
from models.access import AccessEventUpload
from models.device import SignedDeviceRequest
from models.offline_wallet import OfflinePurchase, SignedTerminalRequest

import config

DEVICE_HEADERS = {
    "device_code": "X-Device-Code",
    "protocol_version": "X-Protocol-Version",
    "key_version": "X-Key-Version",
    "request_id": "X-Request-ID",
    "nonce": "X-Nonce",
    "timestamp": "X-Timestamp",
    "payload_sha256": "X-Payload-SHA256",
    "signature": "X-Signature",
}

TERMINAL_HEADERS = {
    "terminal_code": "X-Terminal-Code",
    "protocol_version": "X-Protocol-Version",
    "key_version": "X-Key-Version",
    "request_id": "X-Request-ID",
    "nonce": "X-Nonce",
    "timestamp": "X-Timestamp",
    "payload_sha256": "X-Payload-SHA256",
    "signature": "X-Signature",
}


def create_api_app() -> Flask:
    """创建供测试或受控服务进程加载的 Flask 应用。"""
    app = Flask("sims_device_api")
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

    @app.post("/api/v1/devices/heartbeat")
    @_device_endpoint
    def heartbeat(device_id: int, payload: dict) -> tuple[Any, int]:
        """记录设备心跳。"""
        del payload
        heartbeat_at = DeviceService.record_heartbeat(device_id)
        return jsonify({"success": True, "heartbeat_at": heartbeat_at}), 200

    @app.post("/api/v1/access/decisions")
    @_device_endpoint
    def decide_access(device_id: int, payload: dict) -> tuple[Any, int]:
        """执行在线门禁判定。"""
        del device_id
        occurred_at = datetime.fromisoformat(_required_text(payload, "occurred_at"))
        if occurred_at.tzinfo is None:
            raise ValueError("occurred_at 必须包含时区")
        secure_authenticated = payload.get("secure_card_authenticated")
        if not isinstance(secure_authenticated, bool):
            raise ValueError("secure_card_authenticated 必须是布尔值")
        decision = AccessService.decide_access(
            _required_header("X-Device-Code"),
            _required_text(payload, "card_public_id"),
            occurred_at,
            secure_card_authenticated=secure_authenticated,
        )
        return jsonify({"success": True, "decision": asdict(decision)}), 200

    @app.post("/api/v1/access/snapshots/current")
    @_device_endpoint
    def current_snapshot(device_id: int, payload: dict) -> tuple[Any, int]:
        """返回管理员预生成的当前活动离线快照。"""
        if payload:
            raise ValueError("快照获取请求载荷必须为空对象")
        snapshot = AccessService.get_active_snapshot(device_id)
        return jsonify({"success": True, "snapshot": asdict(snapshot)}), 200

    @app.post("/api/v1/access/events")
    @_device_endpoint
    def upload_event(device_id: int, payload: dict) -> tuple[Any, int]:
        """接收单条门禁设备事件补传。"""
        event = AccessEventUpload(
            device_event_id=_required_text(payload, "device_event_id"),
            event_type=_required_text(payload, "event_type"),
            occurred_at=_required_text(payload, "occurred_at"),
            decision=payload.get("decision"),
            reason_code=payload.get("reason_code"),
            card_public_id=payload.get("card_public_id"),
            snapshot_version=payload.get("snapshot_version"),
            offline=payload.get("offline", False),
            details=payload.get("details"),
        )
        if not isinstance(event.offline, bool):
            raise ValueError("offline 必须是布尔值")
        if event.details is not None and not isinstance(event.details, dict):
            raise ValueError("details 必须是 JSON 对象")
        result = AccessService.upload_event(device_id, event)
        return jsonify({"success": True, **result}), 200

    @app.post("/api/v1/consumption/offline-transactions/batch")
    @_terminal_endpoint
    def upload_offline_transactions(authentication: dict, payload: dict) -> tuple[Any, int]:
        """接收经过消费终端认证的有限批量离线流水。"""
        transactions = payload.get("transactions")
        if not isinstance(transactions, list) or not transactions:
            raise ValueError("transactions 必须是非空数组")
        if len(transactions) > config.OFFLINE_UPLOAD_BATCH_MAX_COUNT:
            raise ValueError(
                f"单批离线流水不得超过 {config.OFFLINE_UPLOAD_BATCH_MAX_COUNT} 笔"
            )
        results = []
        for index, item in enumerate(transactions):
            try:
                if not isinstance(item, dict):
                    raise ValueError("流水必须是 JSON 对象")
                purchase = _offline_purchase_from_payload(item)
                if purchase.terminal_code != authentication["terminal_code"]:
                    raise ValueError("流水终端编号与请求身份不一致")
                result = OfflineTransactionService.upload_and_settle(purchase)
                results.append({"index": index, "success": True, **result})
            except (TypeError, ValueError) as error:
                results.append({"index": index, "success": False, "error": str(error)})
        return jsonify({"success": True, "results": results}), 200

    @app.post("/api/v1/consumption/revocations/current")
    @_terminal_endpoint
    def current_consumption_revocations(
        authentication: dict, payload: dict
    ) -> tuple[Any, int]:
        """向已认证消费终端返回当前高优先级卡片撤权集合。"""
        del authentication
        if payload:
            raise ValueError("撤权拉取请求载荷必须为空对象")
        return jsonify({
            "success": True,
            "revocations": OfflineTransactionService.list_card_revocations(),
        }), 200

    @app.errorhandler(400)
    def bad_request(error) -> tuple[Any, int]:
        """将 Flask JSON 解析错误转换为稳定响应。"""
        del error
        return jsonify({"success": False, "error": "请求必须是有效 JSON 对象"}), 400

    @app.errorhandler(413)
    def payload_too_large(error) -> tuple[Any, int]:
        """拒绝超过协议上限的请求。"""
        del error
        return jsonify({"success": False, "error": "请求载荷超过 64 KiB 上限"}), 413

    return app


def _device_endpoint(handler: Callable) -> Callable:
    """装饰设备路由：解析 JSON、验证 HMAC 并映射安全错误响应。"""
    from functools import wraps

    @wraps(handler)
    def wrapped(*args, **kwargs):
        try:
            payload = request.get_json(force=False, silent=False)
            if not isinstance(payload, dict):
                raise ValueError("请求 JSON 顶层必须是对象")
            signed_request = _signed_request_from_headers()
            authentication = DeviceService.verify_request(signed_request, payload)
            return handler(authentication["device_id"], payload, *args, **kwargs)
        except PermissionError as error:
            return jsonify({"success": False, "error": str(error)}), 401
        except (TypeError, ValueError) as error:
            return jsonify({"success": False, "error": str(error)}), 400

    return wrapped


def _terminal_endpoint(handler: Callable) -> Callable:
    """装饰消费终端路由，先完成请求级签名与防重放认证。"""
    from functools import wraps

    @wraps(handler)
    def wrapped(*args, **kwargs):
        try:
            payload = request.get_json(force=False, silent=False)
            if not isinstance(payload, dict):
                raise ValueError("请求 JSON 顶层必须是对象")
            signed_request = _signed_terminal_request_from_headers()
            authentication = ConsumptionTerminalService.verify_request(signed_request, payload)
            authentication["terminal_code"] = signed_request.terminal_code
            return handler(authentication, payload, *args, **kwargs)
        except PermissionError as error:
            return jsonify({"success": False, "error": str(error)}), 401
        except (TypeError, ValueError) as error:
            return jsonify({"success": False, "error": str(error)}), 400

    return wrapped


def _signed_request_from_headers() -> SignedDeviceRequest:
    """从设备安全请求头构造签名请求结构。"""
    values = {field: _required_header(header) for field, header in DEVICE_HEADERS.items()}
    try:
        protocol_version = int(values["protocol_version"])
        key_version = int(values["key_version"])
        timestamp = int(values["timestamp"])
    except ValueError as error:
        raise ValueError("设备版本和时间戳请求头必须是整数") from error
    return SignedDeviceRequest(
        device_code=values["device_code"],
        protocol_version=protocol_version,
        key_version=key_version,
        request_id=values["request_id"],
        nonce=values["nonce"],
        timestamp=timestamp,
        payload_sha256=values["payload_sha256"],
        signature=values["signature"],
    )


def _signed_terminal_request_from_headers() -> SignedTerminalRequest:
    """从消费终端安全请求头构造签名请求。"""
    values = {field: _required_header(header) for field, header in TERMINAL_HEADERS.items()}
    try:
        protocol_version = int(values["protocol_version"])
        key_version = int(values["key_version"])
        timestamp = int(values["timestamp"])
    except ValueError as error:
        raise ValueError("终端版本和时间戳请求头必须是整数") from error
    return SignedTerminalRequest(
        terminal_code=values["terminal_code"],
        protocol_version=protocol_version,
        key_version=key_version,
        request_id=values["request_id"],
        nonce=values["nonce"],
        timestamp=timestamp,
        payload_sha256=values["payload_sha256"],
        signature=values["signature"],
    )


def _offline_purchase_from_payload(payload: dict) -> OfflinePurchase:
    """把单笔 JSON 流水映射为离线交易结构，不执行领域判断。"""
    text_fields = (
        "allocation_no", "card_public_id", "terminal_code", "terminal_transaction_no",
        "occurred_at", "payload_sha256", "card_signature", "terminal_signature",
    )
    values = {field: _required_text(payload, field) for field in text_fields}
    for field in ("card_counter", "amount_cents", "remaining_cents"):
        if isinstance(payload.get(field), bool) or not isinstance(payload.get(field), int):
            raise ValueError(f"字段 {field} 必须是整数")
    return OfflinePurchase(
        values["allocation_no"], values["card_public_id"], values["terminal_code"],
        values["terminal_transaction_no"], payload["card_counter"], payload["amount_cents"],
        payload["remaining_cents"], values["occurred_at"], values["payload_sha256"],
        values["card_signature"], values["terminal_signature"],
    )


def _required_header(name: str) -> str:
    """读取必需请求头并拒绝空值。"""
    value = request.headers.get(name, "").strip()
    if not value:
        raise ValueError(f"缺少设备安全请求头 {name}")
    return value


def _required_text(payload: dict, field: str) -> str:
    """读取必需的非空字符串字段。"""
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"字段 {field} 必须是非空字符串")
    return value.strip()
