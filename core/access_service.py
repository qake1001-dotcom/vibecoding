"""门禁区域、时段、授权判定和签名离线快照服务。"""

import hashlib
import hmac
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List

import config
from core.audit_service import audit_service
from core.auth_service import PERMISSION_ACCESS_MANAGE, AuthService
from core.db_manager import db
from core.device_service import DeviceService
from models.access import AccessDecision, AccessEventUpload, AccessSnapshot


class AccessService:
    """集中维护门禁授权规则，判定过程与资金状态完全隔离。"""

    @staticmethod
    def create_zone(
        code: str,
        name: str,
        risk_level: str = "normal",
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> int:
        """创建门禁区域。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        normalized_code = DeviceService._validate_identifier(code, "区域编号")
        normalized_name = name.strip()
        if not 2 <= len(normalized_name) <= 100:
            raise ValueError("区域名称长度必须为 2 到 100 个字符")
        if risk_level not in {"normal", "high"}:
            raise ValueError("区域风险等级无效")
        now = AccessService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "INSERT INTO access_zones (code, name, risk_level, active, created_at, updated_at) "
                "VALUES (?, ?, ?, 1, ?, ?)",
                (normalized_code, normalized_name, risk_level, now, now),
            )
            zone_id = int(cursor.lastrowid)
            AccessService._audit(
                connection, actor_username, actor_role, "access.zone_create", "access_zone",
                zone_id, {"code": normalized_code, "risk_level": risk_level},
            )
        return zone_id

    @staticmethod
    def create_schedule(
        name: str,
        weekday_mask: int,
        start_time: str,
        end_time: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> int:
        """创建按星期位掩码和每日时间段表示的通行时段。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("时段名称不能为空")
        AccessService._validate_schedule(weekday_mask, start_time, end_time)
        now = AccessService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "INSERT INTO access_schedules "
                "(name, weekday_mask, start_time, end_time, active, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (normalized_name, weekday_mask, start_time, end_time, now, now),
            )
            schedule_id = int(cursor.lastrowid)
            AccessService._audit(
                connection, actor_username, actor_role, "access.schedule_create", "access_schedule",
                schedule_id, {"weekday_mask": weekday_mask, "start_time": start_time, "end_time": end_time},
            )
        return schedule_id

    @staticmethod
    def list_zones(*, actor_role: str | None) -> List[Dict]:
        """列出全部门禁区域。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        return db.execute_query(
            "SELECT id, code, name, risk_level, active, created_at FROM access_zones ORDER BY id DESC"
        )

    @staticmethod
    def list_schedules(*, actor_role: str | None) -> List[Dict]:
        """列出全部门禁时段。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        return db.execute_query(
            "SELECT id, name, weekday_mask, start_time, end_time, active, created_at "
            "FROM access_schedules ORDER BY id DESC"
        )

    @staticmethod
    def grant_permission(
        *,
        zone_id: int,
        schedule_id: int,
        valid_from: datetime,
        valid_until: datetime | None,
        student_id: int | None = None,
        card_id: int | None = None,
        actor_role: str | None,
        actor_username: str | None,
    ) -> int:
        """为一个学生或一张卡授予指定区域通行权限。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        if (student_id is None) == (card_id is None):
            raise ValueError("授权必须且只能指定学生或卡片之一")
        if valid_until is not None and valid_until <= valid_from:
            raise ValueError("授权结束时间必须晚于开始时间")
        now = AccessService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            AccessService._require_grant_dependencies(
                connection, zone_id, schedule_id, student_id, card_id
            )
            cursor = connection.execute(
                "INSERT INTO access_permissions "
                "(student_id, card_id, zone_id, schedule_id, valid_from, valid_until, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
                (student_id, card_id, zone_id, schedule_id, AccessService._iso(valid_from),
                 AccessService._iso(valid_until) if valid_until else None, now),
            )
            permission_id = int(cursor.lastrowid)
            AccessService._audit(
                connection, actor_username, actor_role, "access.permission_grant", "access_permission",
                permission_id, {"student_id": student_id, "card_id": card_id, "zone_id": zone_id},
            )
        return permission_id

    @staticmethod
    def list_permissions(*, actor_role: str | None) -> List[Dict]:
        """列出门禁授权及其目标、区域和时段。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        return db.execute_query(
            "SELECT p.id, p.student_id, p.card_id, p.status, p.valid_from, p.valid_until, "
            "s.student_no, s.name AS student_name, c.card_number_masked, "
            "z.code AS zone_code, z.name AS zone_name, sc.name AS schedule_name "
            "FROM access_permissions p "
            "LEFT JOIN students s ON s.id = p.student_id "
            "LEFT JOIN cards c ON c.id = p.card_id "
            "JOIN access_zones z ON z.id = p.zone_id "
            "JOIN access_schedules sc ON sc.id = p.schedule_id ORDER BY p.id DESC"
        )

    @staticmethod
    def revoke_permission(
        permission_id: int,
        reason: str,
        *,
        actor_role: str | None,
        actor_username: str | None,
    ) -> None:
        """撤销授权并在同一事务追加高优先级同步事件。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        normalized_reason = reason.strip()
        if not 2 <= len(normalized_reason) <= 200:
            raise ValueError("撤销原因长度必须为 2 到 200 个字符")
        now = AccessService._now()
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE access_permissions SET status = 'revoked', revoked_at = ? "
                "WHERE id = ? AND status = 'active'",
                (now, permission_id),
            ).rowcount
            if updated != 1:
                raise ValueError("活动门禁授权不存在")
            payload = json.dumps(
                {"permission_id": permission_id, "reason": normalized_reason, "occurred_at": now},
                ensure_ascii=True, sort_keys=True, separators=(",", ":"),
            )
            connection.execute(
                "INSERT INTO integration_outbox "
                "(event_type, priority, aggregate_type, aggregate_id, payload_json, status, "
                "attempts, available_at, created_at) "
                "VALUES ('access.permission_revoked', 'high', 'access_permission', ?, ?, "
                "'pending', 0, ?, ?)",
                (str(permission_id), payload, now, now),
            )
            AccessService._audit(
                connection, actor_username, actor_role, "access.permission_revoke",
                "access_permission", permission_id, {"reason": normalized_reason},
            )

    @staticmethod
    def list_events(*, actor_role: str | None, limit: int = 200) -> List[Dict]:
        """按接收时间倒序列出最近门禁事件。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        safe_limit = min(max(limit, 1), 500)
        return db.execute_query(
            "SELECT e.id, d.device_code, e.device_event_id, e.event_type, e.decision, "
            "e.reason_code, e.card_public_id, e.snapshot_version, e.offline, "
            "e.occurred_at, e.received_at FROM access_events e "
            "JOIN access_devices d ON d.id = e.device_id ORDER BY e.id DESC LIMIT ?",
            (safe_limit,),
        )

    @staticmethod
    def decide_access(
        device_code: str,
        card_public_id: str,
        occurred_at: datetime,
        *,
        secure_card_authenticated: bool,
    ) -> AccessDecision:
        """依据身份、状态、区域、有效期和时段执行在线门禁判定。"""
        with db.get_connection() as connection:
            device = connection.execute(
                "SELECT d.id, d.zone_id, d.status, z.active AS zone_active, z.risk_level "
                "FROM access_devices d JOIN access_zones z ON z.id = d.zone_id "
                "WHERE d.device_code = ?", (device_code,),
            ).fetchone()
            if not device or device["status"] != "active" or not device["zone_active"]:
                return AccessService._deny(device, card_public_id, "device_or_zone_inactive")
            card = connection.execute(
                "SELECT c.id AS card_id, c.status AS card_status, b.student_id, s.status AS student_status "
                "FROM cards c JOIN card_bindings b ON b.card_id = c.id AND b.active = 1 "
                "JOIN students s ON s.id = b.student_id WHERE c.public_id = ?",
                (card_public_id,),
            ).fetchone()
            if not card or card["card_status"] != "active" or card["student_status"] != "active":
                return AccessService._deny(device, card_public_id, "card_or_student_inactive")
            if device["risk_level"] == "high" and not secure_card_authenticated:
                return AccessService._deny(device, card_public_id, "secure_auth_required")
            permission = AccessService._find_valid_permission(
                connection, device["zone_id"], card["student_id"], card["card_id"], occurred_at
            )
            if not permission:
                return AccessService._deny(device, card_public_id, "permission_denied")
            return AccessDecision(True, "granted", device["id"], card_public_id)

    @staticmethod
    def generate_snapshot(
        device_id: int, *, actor_role: str | None, actor_username: str | None
    ) -> AccessSnapshot:
        """为设备生成仅含其区域有效授权的版本化签名离线快照。"""
        AuthService.require_permission(actor_role, PERMISSION_ACCESS_MANAGE)
        generated = datetime.now().astimezone()
        expires = generated + timedelta(hours=config.ACCESS_SNAPSHOT_VALID_HOURS)
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = connection.execute(
                "SELECT d.id, d.device_code, d.zone_id, d.status, d.key_version, z.risk_level "
                "FROM access_devices d JOIN access_zones z ON z.id = d.zone_id WHERE d.id = ?",
                (device_id,),
            ).fetchone()
            if not device or device["status"] != "active":
                raise ValueError("活动设备不存在")
            grants = AccessService._snapshot_grants(connection, device["zone_id"], generated)
            previous = connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM access_snapshots WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            version = previous["version"] + 1
            payload = {
                "device_code": device["device_code"], "zone_id": device["zone_id"],
                "version": version, "generated_at": AccessService._iso(generated),
                "expires_at": AccessService._iso(expires),
                "secure_auth_required": device["risk_level"] == "high", "grants": grants,
            }
            payload_json = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
            key = DeviceService._derive_device_key(
                DeviceService._get_master_key(), device["device_code"], device["key_version"]
            )
            signature = hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
            connection.execute(
                "UPDATE access_snapshots SET status = 'superseded' "
                "WHERE device_id = ? AND status = 'active'", (device_id,),
            )
            connection.execute(
                "INSERT INTO access_snapshots "
                "(device_id, version, payload_json, payload_sha256, signature, key_version, status, generated_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
                (device_id, version, payload_json, digest, signature, device["key_version"],
                 AccessService._iso(generated), AccessService._iso(expires)),
            )
            AccessService._audit(
                connection, actor_username, actor_role, "access.snapshot_generate", "access_device",
                device_id, {"version": version, "grant_count": len(grants)},
            )
        return AccessSnapshot(
            device["device_code"], version, device["key_version"], AccessService._iso(generated),
            AccessService._iso(expires), payload_json, digest, signature,
        )

    @staticmethod
    def get_active_snapshot(device_id: int) -> AccessSnapshot:
        """读取已通过协议认证设备的当前有效离线快照。"""
        snapshots = db.execute_query(
            "SELECT d.device_code, s.version, s.key_version, s.generated_at, s.expires_at, "
            "s.payload_json, s.payload_sha256, s.signature FROM access_snapshots s "
            "JOIN access_devices d ON d.id = s.device_id AND d.status = 'active' "
            "WHERE s.device_id = ? AND s.status = 'active'",
            (device_id,),
        )
        if not snapshots:
            raise ValueError("设备当前没有可用的离线授权快照")
        snapshot = snapshots[0]
        if datetime.now().astimezone() >= datetime.fromisoformat(snapshot["expires_at"]):
            raise ValueError("设备当前离线授权快照已过期")
        return AccessSnapshot(**snapshot)

    @staticmethod
    def enqueue_revocation(
        connection: sqlite3.Connection,
        aggregate_type: str,
        aggregate_id: int,
        reason: str,
        occurred_at: str,
    ) -> int:
        """在调用方现有事务中追加高优先级门禁撤权事件。"""
        event_types = {
            "card": "access.card_revoked",
            "student": "access.student_revoked",
        }
        if aggregate_type not in event_types:
            raise ValueError("门禁撤权对象类型无效")
        payload_json = json.dumps(
            {
                "aggregate_id": aggregate_id,
                "aggregate_type": aggregate_type,
                "occurred_at": occurred_at,
                "reason": reason,
            },
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        cursor = connection.execute(
            "INSERT INTO integration_outbox "
            "(event_type, priority, aggregate_type, aggregate_id, payload_json, "
            "status, attempts, available_at, created_at) "
            "VALUES (?, 'high', ?, ?, ?, 'pending', 0, ?, ?)",
            (
                event_types[aggregate_type],
                aggregate_type,
                str(aggregate_id),
                payload_json,
                occurred_at,
                occurred_at,
            ),
        )
        return int(cursor.lastrowid)

    @staticmethod
    def claim_next_outbox(now: datetime | None = None) -> Dict | None:
        """按高优先级优先原子领取一条待派发事件。"""
        claimed_at = AccessService._iso(now or datetime.now().astimezone())
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            event = connection.execute(
                "SELECT id, event_type, priority, aggregate_type, aggregate_id, "
                "payload_json, attempts FROM integration_outbox "
                "WHERE status IN ('pending', 'retry') AND available_at <= ? "
                "ORDER BY CASE priority WHEN 'high' THEN 0 ELSE 1 END, available_at, id LIMIT 1",
                (claimed_at,),
            ).fetchone()
            if not event:
                return None
            updated = connection.execute(
                "UPDATE integration_outbox SET status = 'processing', attempts = attempts + 1 "
                "WHERE id = ? AND status IN ('pending', 'retry')",
                (event["id"],),
            ).rowcount
            if updated != 1:
                return None
        result = dict(event)
        result["attempts"] += 1
        result["payload"] = json.loads(result.pop("payload_json"))
        return result

    @staticmethod
    def confirm_outbox(outbox_id: int, processed_at: datetime | None = None) -> None:
        """确认一条已领取事件完成派发。"""
        timestamp = AccessService._iso(processed_at or datetime.now().astimezone())
        updated = db.execute_write(
            "UPDATE integration_outbox SET status = 'confirmed', processed_at = ? "
            "WHERE id = ? AND status = 'processing'",
            (timestamp, outbox_id),
        )
        if updated != 1:
            raise ValueError("发件箱事件不存在或不处于处理中")

    @staticmethod
    def fail_outbox(
        outbox_id: int,
        failed_at: datetime | None = None,
        *,
        retry_seconds: int | None = None,
    ) -> str:
        """记录派发失败，按尝试次数进入延迟重试或终止状态。"""
        failure_time = failed_at or datetime.now().astimezone()
        if failure_time.tzinfo is None:
            raise ValueError("失败时间必须包含时区")
        delay = config.ACCESS_OUTBOX_RETRY_SECONDS if retry_seconds is None else retry_seconds
        if delay < 0:
            raise ValueError("重试延迟不能为负数")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            event = connection.execute(
                "SELECT attempts FROM integration_outbox WHERE id = ? AND status = 'processing'",
                (outbox_id,),
            ).fetchone()
            if not event:
                raise ValueError("发件箱事件不存在或不处于处理中")
            if event["attempts"] >= config.ACCESS_OUTBOX_MAX_ATTEMPTS:
                status = "terminated"
                available_at = AccessService._iso(failure_time)
            else:
                status = "retry"
                available_at = AccessService._iso(failure_time + timedelta(seconds=delay))
            connection.execute(
                "UPDATE integration_outbox SET status = ?, available_at = ?, processed_at = NULL "
                "WHERE id = ?",
                (status, available_at, outbox_id),
            )
        return status

    @staticmethod
    def upload_event(device_id: int, event: AccessEventUpload) -> Dict:
        """幂等接收一条已通过设备协议认证的门禁事件。"""
        AccessService._validate_event(event)
        occurred_at = datetime.fromisoformat(event.occurred_at)
        occurred_at_text = AccessService._iso(occurred_at)
        details_json = json.dumps(
            event.details or {}, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        )
        if len(details_json.encode("utf-8")) > 4096:
            raise ValueError("门禁事件详情不得超过 4096 字节")
        with db.get_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            device = connection.execute(
                "SELECT id FROM access_devices WHERE id = ? AND status = 'active'",
                (device_id,),
            ).fetchone()
            if not device:
                raise PermissionError("活动设备不存在")
            try:
                cursor = connection.execute(
                    "INSERT INTO access_events "
                    "(device_id, device_event_id, event_type, decision, reason_code, "
                    "card_public_id, snapshot_version, offline, occurred_at, received_at, details_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        device_id, event.device_event_id, event.event_type, event.decision,
                        event.reason_code, event.card_public_id, event.snapshot_version,
                        int(event.offline), occurred_at_text, AccessService._now(), details_json,
                    ),
                )
                return {"accepted": True, "duplicate": False, "event_id": int(cursor.lastrowid)}
            except sqlite3.IntegrityError:
                existing = connection.execute(
                    "SELECT id, event_type, decision, reason_code, card_public_id, "
                    "snapshot_version, offline, occurred_at, details_json FROM access_events "
                    "WHERE device_id = ? AND device_event_id = ?",
                    (device_id, event.device_event_id),
                ).fetchone()
                if not existing:
                    raise
                expected = (
                    event.event_type, event.decision, event.reason_code, event.card_public_id,
                    event.snapshot_version, int(event.offline), occurred_at_text, details_json,
                )
                stored = (
                    existing["event_type"], existing["decision"], existing["reason_code"],
                    existing["card_public_id"], existing["snapshot_version"], existing["offline"],
                    existing["occurred_at"], existing["details_json"],
                )
                if not hmac.compare_digest(
                    json.dumps(stored, ensure_ascii=True), json.dumps(expected, ensure_ascii=True)
                ):
                    raise ValueError("设备事件编号重复但内容不一致")
                return {"accepted": True, "duplicate": True, "event_id": existing["id"]}

    @staticmethod
    def _validate_event(event: AccessEventUpload) -> None:
        """校验设备事件数据合同。"""
        event_types = {"access_attempt", "forced_open", "door_held_open", "device_offline"}
        if event.event_type not in event_types:
            raise ValueError("门禁事件类型无效")
        if not 1 <= len(event.device_event_id) <= 128 or not event.device_event_id.isascii():
            raise ValueError("设备事件编号必须为 1 到 128 位 ASCII 字符")
        if event.event_type == "access_attempt" and event.decision not in {"allow", "deny"}:
            raise ValueError("通行尝试必须包含 allow 或 deny 判定")
        if event.event_type != "access_attempt" and event.decision is not None:
            raise ValueError("非通行尝试事件不得包含通行判定")
        if event.snapshot_version is not None and event.snapshot_version <= 0:
            raise ValueError("离线快照版本必须为正整数")
        try:
            occurred_at = datetime.fromisoformat(event.occurred_at)
        except ValueError as error:
            raise ValueError("门禁事件时间格式无效") from error
        if occurred_at.tzinfo is None:
            raise ValueError("门禁事件时间必须包含时区")

    @staticmethod
    def _find_valid_permission(
        connection: sqlite3.Connection, zone_id: int, student_id: int, card_id: int, occurred_at: datetime
    ) -> sqlite3.Row | None:
        """查找当前有效且命中星期与时段的授权。"""
        timestamp = AccessService._iso(occurred_at)
        weekday_bit = 1 << occurred_at.weekday()
        clock = occurred_at.strftime("%H:%M")
        return connection.execute(
            "SELECT p.id FROM access_permissions p JOIN access_schedules sc ON sc.id = p.schedule_id "
            "WHERE p.zone_id = ? AND p.status = 'active' AND sc.active = 1 "
            "AND (p.student_id = ? OR p.card_id = ?) AND p.valid_from <= ? "
            "AND (p.valid_until IS NULL OR p.valid_until >= ?) "
            "AND (sc.weekday_mask & ?) != 0 AND sc.start_time <= ? AND sc.end_time >= ? LIMIT 1",
            (zone_id, student_id, card_id, timestamp, timestamp, weekday_bit, clock, clock),
        ).fetchone()

    @staticmethod
    def _snapshot_grants(connection: sqlite3.Connection, zone_id: int, generated: datetime) -> list[Dict]:
        """读取设备区域中可供离线判定的有效卡片授权。"""
        rows = connection.execute(
            "SELECT DISTINCT c.public_id, sc.weekday_mask, sc.start_time, sc.end_time, "
            "p.valid_from, p.valid_until FROM access_permissions p "
            "JOIN access_schedules sc ON sc.id = p.schedule_id AND sc.active = 1 "
            "JOIN card_bindings b ON b.active = 1 AND (b.student_id = p.student_id OR b.card_id = p.card_id) "
            "JOIN cards c ON c.id = b.card_id AND c.status = 'active' "
            "JOIN students s ON s.id = b.student_id AND s.status = 'active' "
            "WHERE p.zone_id = ? AND p.status = 'active' AND (p.valid_until IS NULL OR p.valid_until >= ?)",
            (zone_id, AccessService._iso(generated)),
        ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _require_grant_dependencies(
        connection: sqlite3.Connection, zone_id: int, schedule_id: int,
        student_id: int | None, card_id: int | None,
    ) -> None:
        """验证授权依赖对象均有效。"""
        if not connection.execute("SELECT 1 FROM access_zones WHERE id = ? AND active = 1", (zone_id,)).fetchone():
            raise ValueError("有效门禁区域不存在")
        if not connection.execute("SELECT 1 FROM access_schedules WHERE id = ? AND active = 1", (schedule_id,)).fetchone():
            raise ValueError("有效门禁时段不存在")
        if student_id is not None and not connection.execute(
            "SELECT 1 FROM students WHERE id = ? AND status = 'active'", (student_id,)
        ).fetchone():
            raise ValueError("活动学生不存在")
        if card_id is not None and not connection.execute(
            "SELECT 1 FROM cards WHERE id = ? AND status = 'active'", (card_id,)
        ).fetchone():
            raise ValueError("活动卡片不存在")

    @staticmethod
    def _validate_schedule(weekday_mask: int, start_time: str, end_time: str) -> None:
        """校验时段位掩码和时间格式。"""
        if not isinstance(weekday_mask, int) or not 1 <= weekday_mask <= 127:
            raise ValueError("星期位掩码必须在 1 到 127 之间")
        try:
            start = datetime.strptime(start_time, "%H:%M")
            end = datetime.strptime(end_time, "%H:%M")
        except ValueError as error:
            raise ValueError("时段时间必须使用 HH:MM 格式") from error
        if start >= end:
            raise ValueError("时段结束时间必须晚于开始时间")

    @staticmethod
    def _deny(device: sqlite3.Row | None, card_public_id: str, reason: str) -> AccessDecision:
        """构造拒绝结果。"""
        return AccessDecision(False, reason, device["id"] if device else 0, card_public_id)

    @staticmethod
    def _audit(connection, username, role, action, entity_type, entity_id, details) -> None:
        """在调用方事务中追加门禁管理审计。"""
        db._insert_audit_log(
            connection, audit_service.build_entry(username, role, action, entity_type, details, entity_id)
        )

    @staticmethod
    def _iso(value: datetime) -> str:
        """规范化带时区时间。"""
        if value.tzinfo is None:
            raise ValueError("门禁时间必须包含时区")
        return value.isoformat(timespec="microseconds")

    @staticmethod
    def _now() -> str:
        """返回当前带时区时间。"""
        return AccessService._iso(datetime.now().astimezone())


access_service = AccessService()
