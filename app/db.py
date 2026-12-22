"""SQLite 持久化层：渠道管理、探测历史、状态聚合与上游突变告警。"""

from __future__ import annotations

import ipaddress
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.enums import AlertSeverity, GatewayKind, ProbeStatus, ProtocolType
from app.probe.attribution import default_builtin_rules, evaluate_upstream_attribution
from app.schemas import (
    BenchmarkHistorySummary,
    BenchmarkRunResult,
    ChannelCreate,
    ChannelPublic,
    ChannelStatusOverview,
    ChannelUpdate,
    CustomBenchmarkCase,
    CustomBenchmarkCaseCreate,
    DriftAlertItem,
    FailureWindowItem,
    HistorySummaryItem,
    LeaderboardEntry,
    LegendEntry,
    MonitorGroupCreate,
    MonitorGroupDashboard,
    MonitorGroupPublic,
    MonitorGroupUpdate,
    ProbeResult,
    PromptAuditHistorySummary,
    PromptAuditReport,
    ProtocolMonitorCard,
    ProtocolTimelineRow,
    SwitchChangelogItem,
    TimelineSlot,
    UpstreamRule,
    UpstreamRuleUpsert,
)
from app.security import mask_proxy_url, mask_secret, normalize_base_url

PROTOCOL_UI_META: dict[ProtocolType, tuple[str, str]] = {
    ProtocolType.OPENAI_CHAT: ("Chat Completions", "/v1/chat/completions"),
    ProtocolType.OPENAI_RESPONSES: ("Responses", "/v1/responses"),
    ProtocolType.ANTHROPIC_MESSAGES: ("Anthropic Messages", "/v1/messages"),
    ProtocolType.GEMINI_NATIVE: ("Gemini Native", "/v1beta/models/:generateContent"),
}


def _format_duration_cn(since_iso: str | None) -> str:
    if not since_iso:
        return "尚无观测"
    try:
        since_dt = datetime.fromisoformat(since_iso.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - since_dt.astimezone(timezone.utc)
        total_sec = max(0, int(delta.total_seconds()))
        days, rem = divmod(total_sec, 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days > 0:
            return f"持续 {days} 天 {hours} 小时"
        if hours > 0:
            return f"持续 {hours} 小时 {minutes} 分钟"
        if minutes > 0:
            return f"持续 {minutes} 分钟"
        return "刚刚确认"
    except Exception:
        return "持续观测中"


def _same_ip_subnet(ip_a: str | None, ip_b: str | None) -> bool:
    """判断两个 IP 是否属于同一 CDN/边缘网段（IPv4 同 /24 或 IPv6 同 /32）。"""
    if not ip_a or not ip_b:
        return False
    try:
        a = ipaddress.ip_address(ip_a)
        b = ipaddress.ip_address(ip_b)
        if a.version != b.version:
            return False
        if a.version == 4:
            return ipaddress.ip_network(f"{ip_a}/24", strict=False) == ipaddress.ip_network(
                f"{ip_b}/24", strict=False
            )
        return ipaddress.ip_network(f"{ip_a}/32", strict=False) == ipaddress.ip_network(
            f"{ip_b}/32", strict=False
        )
    except ValueError:
        return False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


_OBSOLETE_PROVIDER_LABELS = {"中转重写层 (od-* 脱敏)"}


def _sanitize_providers(providers: list[str]) -> list[str]:
    return [p for p in providers if p and p not in _OBSOLETE_PROVIDER_LABELS]


@dataclass
class ChannelRecord:
    """内部渠道记录（包含完整凭证，仅在后端发起探测时使用，绝不直接序列化返回前端）。"""

    id: str
    name: str
    protocol: ProtocolType
    base_url: str
    api_key: str
    default_model: str
    models: list[str]
    proxy_url: str | None
    custom_headers: dict[str, str]
    notes: str
    monitor_enabled: bool
    monitor_interval_sec: int
    created_at: str
    updated_at: str

    def to_public(self) -> ChannelPublic:
        """转换为脱敏后的公开渠道模型。"""
        return ChannelPublic(
            id=self.id,
            name=self.name,
            protocol=self.protocol,
            base_url=self.base_url,
            api_key_masked=mask_secret(self.api_key),
            has_api_key=bool(self.api_key),
            default_model=self.default_model,
            models=self.models,
            proxy_url_masked=mask_proxy_url(self.proxy_url),
            has_proxy=bool(self.proxy_url),
            custom_headers=self.custom_headers,
            notes=self.notes,
            monitor_enabled=self.monitor_enabled,
            monitor_interval_sec=self.monitor_interval_sec,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class ProbeDatabase:
    """线程安全的轻量 SQLite 存储封装（启用 WAL 模式）。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS channels (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    api_key TEXT NOT NULL DEFAULT '',
                    default_model TEXT NOT NULL DEFAULT '',
                    models_json TEXT NOT NULL DEFAULT '[]',
                    proxy_url TEXT,
                    custom_headers_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    monitor_enabled INTEGER NOT NULL DEFAULT 0,
                    monitor_interval_sec INTEGER NOT NULL DEFAULT 300,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS probe_results (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    channel_id TEXT,
                    channel_name TEXT,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model TEXT NOT NULL,
                    route_label TEXT NOT NULL DEFAULT 'direct',
                    status TEXT NOT NULL,
                    status_reason TEXT NOT NULL,
                    http_status INTEGER,
                    resolved_ip TEXT,
                    gateway_kind TEXT NOT NULL,
                    gateway_label TEXT NOT NULL,
                    response_model TEXT,
                    model_match INTEGER,
                    ttft_ms REAL,
                    total_ms REAL NOT NULL DEFAULT 0,
                    tps REAL,
                    suspected_fake_stream INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_probe_created ON probe_results(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_probe_channel ON probe_results(channel_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_probe_target ON probe_results(base_url, model, created_at DESC);

                CREATE TABLE IF NOT EXISTS drift_alerts (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    channel_id TEXT,
                    channel_name TEXT,
                    model TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    alert_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    previous_value TEXT,
                    current_value TEXT,
                    probe_id TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_alerts_created ON drift_alerts(created_at DESC);

                CREATE TABLE IF NOT EXISTS upstream_rules (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT '#2563eb',
                    priority INTEGER NOT NULL DEFAULT 50,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    rule_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monitor_groups (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    protocols_json TEXT NOT NULL,
                    interval_sec INTEGER NOT NULL DEFAULT 600,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS monitor_observations (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    probe_id TEXT NOT NULL,
                    succeeded INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    http_status INTEGER,
                    latency_ms REAL NOT NULL DEFAULT 0,
                    response_id TEXT,
                    response_id_shape TEXT,
                    system_fingerprint TEXT,
                    service_tier TEXT,
                    provider_id TEXT NOT NULL DEFAULT 'unclassified',
                    provider_name TEXT NOT NULL DEFAULT '未判定',
                    provider_color TEXT NOT NULL DEFAULT '#94a3b8',
                    evidences_json TEXT NOT NULL DEFAULT '[]',
                    error_note TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_mon_obs_group_proto
                    ON monitor_observations(group_id, protocol, created_at DESC);

                CREATE TABLE IF NOT EXISTS switch_events (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    from_provider_id TEXT NOT NULL,
                    from_provider_name TEXT NOT NULL,
                    from_provider_color TEXT NOT NULL,
                    to_provider_id TEXT NOT NULL,
                    to_provider_name TEXT NOT NULL,
                    to_provider_color TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    probe_id TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_switch_group ON switch_events(group_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS benchmark_runs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    channel_id TEXT,
                    channel_name TEXT,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model TEXT NOT NULL,
                    overall_score REAL NOT NULL,
                    grade TEXT NOT NULL,
                    passed_cases INTEGER NOT NULL,
                    total_cases INTEGER NOT NULL,
                    avg_latency_ms REAL NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_bench_created ON benchmark_runs(created_at DESC);

                CREATE TABLE IF NOT EXISTS custom_benchmark_cases (
                    id TEXT PRIMARY KEY,
                    pack_id TEXT NOT NULL DEFAULT 'custom',
                    pack_name TEXT NOT NULL DEFAULT '自定义题库',
                    category TEXT NOT NULL DEFAULT 'domain_custom',
                    category_label TEXT NOT NULL DEFAULT '特定领域题库',
                    title TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    source_tag TEXT NOT NULL DEFAULT 'user',
                    case_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prompt_audits (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    normalcy_level TEXT NOT NULL,
                    transparency_score INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_prompt_audits_created ON prompt_audits(created_at DESC);
                """
            )
            # 幂等补齐 switch_events 扩展列（ID 形态 Diff 与人工备注）
            sw_cols = {r["name"] for r in conn.execute("PRAGMA table_info(switch_events)").fetchall()}
            if "from_id_shape" not in sw_cols:
                conn.execute("ALTER TABLE switch_events ADD COLUMN from_id_shape TEXT")
            if "to_id_shape" not in sw_cols:
                conn.execute("ALTER TABLE switch_events ADD COLUMN to_id_shape TEXT")
            if "user_note" not in sw_cols:
                conn.execute("ALTER TABLE switch_events ADD COLUMN user_note TEXT NOT NULL DEFAULT ''")

            # 清理已废弃的特定中转改写伪上游内置规则（避免把网关改写层伪装成算力上游）
            conn.execute("DELETE FROM upstream_rules WHERE id = 'builtin-gateway-rewritten-od' AND is_builtin = 1")
            # 幂等同步内置归属规则：首次初始化写入，已有旧内置规则则补齐新增穿透特征且保留用户启停状态
            now = _utc_now()
            existing_rows = {
                r["id"]: (bool(r["enabled"]), bool(r["is_builtin"]), r["rule_json"])
                for r in conn.execute("SELECT id, enabled, is_builtin, rule_json FROM upstream_rules").fetchall()
            }
            for rule in default_builtin_rules():
                if rule.id not in existing_rows:
                    conn.execute(
                        """
                        INSERT INTO upstream_rules (id, name, color, priority, enabled, is_builtin, rule_json, updated_at)
                        VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (
                            rule.id,
                            rule.name,
                            rule.color,
                            rule.priority,
                            1 if rule.enabled else 0,
                            rule.model_dump_json(),
                            now,
                        ),
                    )
                else:
                    was_enabled, is_builtin, old_json = existing_rows[rule.id]
                    if is_builtin:
                        old_obj = UpstreamRule.model_validate_json(old_json)
                        # 若旧规则缺少新穿透字段（signature_patterns / item_id_patterns / usage_field_names），自动补全
                        needs_upgrade = (
                            (not old_obj.signature_patterns and bool(rule.signature_patterns))
                            or (not old_obj.item_id_patterns and bool(rule.item_id_patterns))
                            or (not old_obj.usage_field_names and bool(rule.usage_field_names))
                        )
                        if needs_upgrade:
                            upgraded = rule.model_copy(update={"enabled": was_enabled})
                            conn.execute(
                                """
                                UPDATE upstream_rules
                                SET name = ?, color = ?, priority = ?, rule_json = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    upgraded.name,
                                    upgraded.color,
                                    upgraded.priority,
                                    upgraded.model_dump_json(),
                                    now,
                                    rule.id,
                                ),
                            )

            # 找出历史上仍残留已废弃伪上游 builtin-gateway-rewritten-od 的监控组，初始化完成后自动按现行规则重算
            stale_group_rows = conn.execute(
                """
                SELECT DISTINCT group_id FROM monitor_observations WHERE provider_id = 'builtin-gateway-rewritten-od'
                UNION
                SELECT DISTINCT group_id FROM switch_events
                WHERE from_provider_id = 'builtin-gateway-rewritten-od' OR to_provider_id = 'builtin-gateway-rewritten-od'
                """
            ).fetchall()
            stale_groups = [r["group_id"] for r in stale_group_rows]

        for gid in stale_groups:
            self.recompute_monitor_group(gid)

    # ======================== 渠道 CRUD ========================

    def _row_to_channel(self, row: sqlite3.Row) -> ChannelRecord:
        return ChannelRecord(
            id=row["id"],
            name=row["name"],
            protocol=ProtocolType(row["protocol"]),
            base_url=row["base_url"],
            api_key=row["api_key"],
            default_model=row["default_model"],
            models=json.loads(row["models_json"] or "[]"),
            proxy_url=row["proxy_url"],
            custom_headers=json.loads(row["custom_headers_json"] or "{}"),
            notes=row["notes"],
            monitor_enabled=bool(row["monitor_enabled"]),
            monitor_interval_sec=int(row["monitor_interval_sec"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_channel(self, data: ChannelCreate) -> ChannelRecord:
        now = _utc_now()
        cid = uuid.uuid4().hex[:12]
        base_url = normalize_base_url(data.base_url)
        models = list(dict.fromkeys(m.strip() for m in data.models if m.strip()))
        default_model = data.default_model.strip() or (models[0] if models else "")
        if default_model and default_model not in models:
            models.insert(0, default_model)
        proxy_url = data.proxy_url.strip() if data.proxy_url and data.proxy_url.strip() else None

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channels (
                    id, name, protocol, base_url, api_key, default_model, models_json,
                    proxy_url, custom_headers_json, notes, monitor_enabled,
                    monitor_interval_sec, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    data.name.strip(),
                    data.protocol.value,
                    base_url,
                    data.api_key.strip(),
                    default_model,
                    json.dumps(models, ensure_ascii=False),
                    proxy_url,
                    json.dumps(data.custom_headers, ensure_ascii=False),
                    data.notes.strip(),
                    1 if data.monitor_enabled else 0,
                    data.monitor_interval_sec,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM channels WHERE id = ?", (cid,)).fetchone()
            assert row is not None
            return self._row_to_channel(row)

    def list_channels(self) -> list[ChannelRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM channels ORDER BY updated_at DESC").fetchall()
            return [self._row_to_channel(r) for r in rows]

    def get_channel(self, channel_id: str) -> ChannelRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM channels WHERE id = ?", (channel_id,)).fetchone()
            return self._row_to_channel(row) if row else None

    def update_channel(self, channel_id: str, patch: ChannelUpdate) -> ChannelRecord | None:
        existing = self.get_channel(channel_id)
        if existing is None:
            return None

        name = patch.name.strip() if patch.name is not None else existing.name
        protocol = patch.protocol if patch.protocol is not None else existing.protocol
        base_url = normalize_base_url(patch.base_url) if patch.base_url is not None else existing.base_url
        # 空字符串表示保持原 Key 不覆盖；如需清空应显式传入 "__CLEAR__"
        if patch.api_key is None or patch.api_key == "":
            api_key = existing.api_key
        elif patch.api_key == "__CLEAR__":
            api_key = ""
        else:
            api_key = patch.api_key.strip()

        models = (
            list(dict.fromkeys(m.strip() for m in patch.models if m.strip()))
            if patch.models is not None
            else existing.models
        )
        default_model = (
            patch.default_model.strip() if patch.default_model is not None else existing.default_model
        )
        if default_model and default_model not in models:
            models.insert(0, default_model)

        if patch.proxy_url is None:
            proxy_url = existing.proxy_url
        else:
            proxy_url = patch.proxy_url.strip() or None

        custom_headers = (
            patch.custom_headers if patch.custom_headers is not None else existing.custom_headers
        )
        notes = patch.notes.strip() if patch.notes is not None else existing.notes
        monitor_enabled = (
            patch.monitor_enabled if patch.monitor_enabled is not None else existing.monitor_enabled
        )
        monitor_interval_sec = (
            patch.monitor_interval_sec
            if patch.monitor_interval_sec is not None
            else existing.monitor_interval_sec
        )
        now = _utc_now()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE channels SET
                    name = ?, protocol = ?, base_url = ?, api_key = ?, default_model = ?,
                    models_json = ?, proxy_url = ?, custom_headers_json = ?, notes = ?,
                    monitor_enabled = ?, monitor_interval_sec = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    protocol.value,
                    base_url,
                    api_key,
                    default_model,
                    json.dumps(models, ensure_ascii=False),
                    proxy_url,
                    json.dumps(custom_headers, ensure_ascii=False),
                    notes,
                    1 if monitor_enabled else 0,
                    monitor_interval_sec,
                    now,
                    channel_id,
                ),
            )
            row = conn.execute("SELECT * FROM channels WHERE id = ?", (channel_id,)).fetchone()
            assert row is not None
            return self._row_to_channel(row)

    def delete_channel(self, channel_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
            return cur.rowcount > 0

    # ======================== 探测记录与突变告警 ========================

    def save_probe_result(self, result: ProbeResult) -> list[str]:
        """落盘探测结果，并与上一次同目标记录比对，自动触发上游变更/漂移告警。"""
        triggered_messages: list[str] = []

        with self._lock, self._connect() as conn:
            prev_row = conn.execute(
                """
                SELECT status, resolved_ip, gateway_kind, gateway_label, response_model
                FROM probe_results
                WHERE base_url = ? AND model = ? AND route_label = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (result.base_url, result.model, result.route_label),
            ).fetchone()

            alerts_to_insert: list[tuple[AlertSeverity, str, str, str | None, str | None]] = []

            if result.status == ProbeStatus.MODEL_DRIFT:
                alerts_to_insert.append(
                    (
                        AlertSeverity.CRITICAL,
                        "model_drift",
                        result.fingerprint.model_drift_reason
                        or f"模型名漂移：请求 {result.model}，实际返回 {result.fingerprint.response_model}",
                        result.model,
                        result.fingerprint.response_model,
                    )
                )

            if prev_row is not None:
                prev_model = prev_row["response_model"]
                cur_model = result.fingerprint.response_model
                if prev_model and cur_model and prev_model != cur_model:
                    alerts_to_insert.append(
                        (
                            AlertSeverity.WARNING,
                            "response_model_changed",
                            f"返回模型快照变化：{prev_model} → {cur_model}",
                            prev_model,
                            cur_model,
                        )
                    )

                prev_gw = prev_row["gateway_kind"]
                cur_gw = result.fingerprint.gateway_kind.value
                if prev_gw and cur_gw and prev_gw != cur_gw:
                    alerts_to_insert.append(
                        (
                            AlertSeverity.WARNING,
                            "gateway_changed",
                            f"上游网关指纹变更：{prev_row['gateway_label']} → {result.fingerprint.gateway_label}",
                            prev_row["gateway_label"],
                            result.fingerprint.gateway_label,
                        )
                    )

                prev_ip = prev_row["resolved_ip"]
                cur_ip = result.network.resolved_ip
                is_cdn_edge = "cf-ray" in {k.lower() for k in result.fingerprint.key_headers.keys()}
                # Cloudflare 等 CDN Anycast 边缘节点例行轮换同网段 IP 不产生噪音告警
                if (
                    prev_ip
                    and cur_ip
                    and prev_ip != cur_ip
                    and not is_cdn_edge
                    and not _same_ip_subnet(prev_ip, cur_ip)
                ):
                    alerts_to_insert.append(
                        (
                            AlertSeverity.INFO,
                            "upstream_ip_changed",
                            f"目标解析 IP 变更：{prev_ip} → {cur_ip}",
                            prev_ip,
                            cur_ip,
                        )
                    )

                prev_ok = prev_row["status"] in {ProbeStatus.HEALTHY.value, ProbeStatus.DEGRADED.value}
                cur_ok = result.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED}
                if prev_ok and not cur_ok and result.status != ProbeStatus.MODEL_DRIFT:
                    alerts_to_insert.append(
                        (
                            AlertSeverity.CRITICAL,
                            "availability_drop",
                            f"渠道状态由正常跌落为 {result.status.value}：{result.status_reason}",
                            prev_row["status"],
                            result.status.value,
                        )
                    )

            for sev, atype, msg, prev_val, cur_val in alerts_to_insert:
                triggered_messages.append(msg)
                conn.execute(
                    """
                    INSERT INTO drift_alerts (
                        id, created_at, channel_id, channel_name, model, severity,
                        alert_type, message, previous_value, current_value, probe_id, acknowledged
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        uuid.uuid4().hex[:14],
                        result.created_at,
                        result.channel_id,
                        result.channel_name,
                        result.model,
                        sev.value,
                        atype,
                        msg,
                        prev_val,
                        cur_val,
                        result.id,
                    ),
                )

            result.alerts_triggered = triggered_messages

            model_match_int: int | None = None
            if result.fingerprint.model_match is True:
                model_match_int = 1
            elif result.fingerprint.model_match is False:
                model_match_int = 0

            conn.execute(
                """
                INSERT INTO probe_results (
                    id, created_at, channel_id, channel_name, protocol, base_url, model,
                    route_label, status, status_reason, http_status, resolved_ip,
                    gateway_kind, gateway_label, response_model, model_match,
                    ttft_ms, total_ms, tps, suspected_fake_stream, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.id,
                    result.created_at,
                    result.channel_id,
                    result.channel_name,
                    result.protocol.value,
                    result.base_url,
                    result.model,
                    result.route_label,
                    result.status.value,
                    result.status_reason,
                    result.http_status,
                    result.network.resolved_ip,
                    result.fingerprint.gateway_kind.value,
                    result.fingerprint.gateway_label,
                    result.fingerprint.response_model,
                    model_match_int,
                    result.metrics.ttft_ms,
                    result.metrics.total_ms,
                    result.metrics.tps,
                    1 if result.metrics.suspected_fake_stream else 0,
                    result.model_dump_json(),
                ),
            )

        return triggered_messages

    def _row_to_summary(self, row: sqlite3.Row) -> HistorySummaryItem:
        mm_raw = row["model_match"]
        model_match = True if mm_raw == 1 else (False if mm_raw == 0 else None)
        return HistorySummaryItem(
            id=row["id"],
            created_at=row["created_at"],
            channel_id=row["channel_id"],
            channel_name=row["channel_name"],
            protocol=ProtocolType(row["protocol"]),
            base_url=row["base_url"],
            model=row["model"],
            route_label=row["route_label"],
            status=ProbeStatus(row["status"]),
            status_reason=row["status_reason"],
            http_status=row["http_status"],
            resolved_ip=row["resolved_ip"],
            gateway_kind=GatewayKind(row["gateway_kind"]),
            gateway_label=row["gateway_label"],
            response_model=row["response_model"],
            model_match=model_match,
            ttft_ms=row["ttft_ms"],
            total_ms=row["total_ms"],
            tps=row["tps"],
            suspected_fake_stream=bool(row["suspected_fake_stream"]),
        )

    def list_history(
        self,
        *,
        channel_id: str | None = None,
        model: str | None = None,
        status: ProbeStatus | None = None,
        limit: int = 100,
    ) -> list[HistorySummaryItem]:
        clauses: list[str] = []
        params: list[object] = []
        if channel_id:
            clauses.append("channel_id = ?")
            params.append(channel_id)
        if model:
            clauses.append("model = ?")
            params.append(model)
        if status:
            clauses.append("status = ?")
            params.append(status.value)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, created_at, channel_id, channel_name, protocol, base_url, model,
                   route_label, status, status_reason, http_status, resolved_ip,
                   gateway_kind, gateway_label, response_model, model_match,
                   ttft_ms, total_ms, tps, suspected_fake_stream
            FROM probe_results
            {where}
            ORDER BY created_at DESC
            LIMIT ?
        """
        params.append(max(1, min(limit, 500)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_summary(r) for r in rows]

    def get_probe_detail(self, probe_id: str) -> ProbeResult | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM probe_results WHERE id = ?", (probe_id,)
            ).fetchone()
            if row is None:
                return None
            return ProbeResult.model_validate_json(row["payload_json"])

    def list_alerts(self, *, only_unacked: bool = False, limit: int = 100) -> list[DriftAlertItem]:
        where = "WHERE acknowledged = 0" if only_unacked else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM drift_alerts {where} ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 300)),),
            ).fetchall()
            return [
                DriftAlertItem(
                    id=r["id"],
                    created_at=r["created_at"],
                    channel_id=r["channel_id"],
                    channel_name=r["channel_name"],
                    model=r["model"],
                    severity=AlertSeverity(r["severity"]),
                    alert_type=r["alert_type"],
                    message=r["message"],
                    previous_value=r["previous_value"],
                    current_value=r["current_value"],
                    probe_id=r["probe_id"],
                    acknowledged=bool(r["acknowledged"]),
                )
                for r in rows
            ]

    def acknowledge_alert(self, alert_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE drift_alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
            return cur.rowcount > 0

    def acknowledge_all_alerts(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE drift_alerts SET acknowledged = 1 WHERE acknowledged = 0")
            return cur.rowcount

    def get_status_overview(self, points_limit: int = 30) -> list[ChannelStatusOverview]:
        """汇总每个已配置渠道的近 N 次可用率条、平均延迟与未确认告警数。"""
        channels = self.list_channels()
        overviews: list[ChannelStatusOverview] = []

        with self._lock, self._connect() as conn:
            for ch in channels:
                rows = conn.execute(
                    """
                    SELECT id, created_at, channel_id, channel_name, protocol, base_url, model,
                           route_label, status, status_reason, http_status, resolved_ip,
                           gateway_kind, gateway_label, response_model, model_match,
                           ttft_ms, total_ms, tps, suspected_fake_stream
                    FROM probe_results
                    WHERE channel_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (ch.id, points_limit),
                ).fetchall()
                summaries = [self._row_to_summary(r) for r in rows]
                latest = summaries[0] if summaries else None
                # 时间轴从旧到新展示更符合 Status Page 习惯
                recent_points = list(reversed(summaries))

                uptime_ratio: float | None = None
                avg_ttft: float | None = None
                avg_total: float | None = None
                if summaries:
                    ok_cnt = sum(
                        1
                        for s in summaries
                        if s.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED}
                    )
                    uptime_ratio = round(ok_cnt / len(summaries), 4)
                    ttfts = [s.ttft_ms for s in summaries if s.ttft_ms is not None]
                    totals = [s.total_ms for s in summaries if s.total_ms > 0]
                    if ttfts:
                        avg_ttft = round(sum(ttfts) / len(ttfts), 1)
                    if totals:
                        avg_total = round(sum(totals) / len(totals), 1)

                alert_cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM drift_alerts WHERE channel_id = ? AND acknowledged = 0",
                    (ch.id,),
                ).fetchone()
                unacked = int(alert_cnt_row["cnt"]) if alert_cnt_row else 0

                overviews.append(
                    ChannelStatusOverview(
                        channel=ch.to_public(),
                        latest_probe=latest,
                        uptime_ratio=uptime_ratio,
                        avg_ttft_ms=avg_ttft,
                        avg_total_ms=avg_total,
                        recent_points=recent_points,
                        unacked_alerts=unacked,
                    )
                )

        return overviews

    # ======================== 上游归属规则 CRUD ========================

    def list_upstream_rules(self) -> list[UpstreamRule]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT rule_json FROM upstream_rules ORDER BY priority DESC, name ASC"
            ).fetchall()
            return [UpstreamRule.model_validate_json(r["rule_json"]) for r in rows]

    def create_upstream_rule(self, payload: UpstreamRuleUpsert) -> UpstreamRule:
        rule = UpstreamRule(
            id=f"custom-{uuid.uuid4().hex[:10]}",
            is_builtin=False,
            **payload.model_dump(),
        )
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO upstream_rules (id, name, color, priority, enabled, is_builtin, rule_json, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (rule.id, rule.name, rule.color, rule.priority, 1 if rule.enabled else 0, rule.model_dump_json(), now),
            )
        return rule

    def update_upstream_rule(self, rule_id: str, payload: UpstreamRuleUpsert) -> UpstreamRule | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT is_builtin FROM upstream_rules WHERE id = ?", (rule_id,)).fetchone()
            if row is None:
                return None
            rule = UpstreamRule(
                id=rule_id,
                is_builtin=bool(row["is_builtin"]),
                **payload.model_dump(),
            )
            conn.execute(
                """
                UPDATE upstream_rules
                SET name = ?, color = ?, priority = ?, enabled = ?, rule_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (rule.name, rule.color, rule.priority, 1 if rule.enabled else 0, rule.model_dump_json(), _utc_now(), rule_id),
            )
            return rule

    def delete_upstream_rule(self, rule_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM upstream_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    def reset_builtin_rules(self) -> list[UpstreamRule]:
        """恢复所有内置预置规则为默认状态（保留用户自定义规则）。"""
        now = _utc_now()
        with self._lock, self._connect() as conn:
            for rule in default_builtin_rules():
                conn.execute(
                    """
                    INSERT INTO upstream_rules (id, name, color, priority, enabled, is_builtin, rule_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        color = excluded.color,
                        priority = excluded.priority,
                        enabled = excluded.enabled,
                        is_builtin = 1,
                        rule_json = excluded.rule_json,
                        updated_at = excluded.updated_at
                    """,
                    (rule.id, rule.name, rule.color, rule.priority, 1 if rule.enabled else 0, rule.model_dump_json(), now),
                )
        return self.list_upstream_rules()

    # ======================== 通用上游切换监控组 ========================

    def _hydrate_monitor_group(self, row: sqlite3.Row, ch_map: dict[str, ChannelRecord]) -> MonitorGroupPublic:
        ch = ch_map.get(row["channel_id"])
        protocols = [ProtocolType(p) for p in json.loads(row["protocols_json"] or "[]")]
        return MonitorGroupPublic(
            id=row["id"],
            name=row["name"],
            channel_id=row["channel_id"],
            channel_name=ch.name if ch else "已删除渠道",
            base_url=ch.base_url if ch else "",
            model=row["model"],
            protocols=protocols,
            interval_sec=int(row["interval_sec"]),
            enabled=bool(row["enabled"]),
            notes=row["notes"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_monitor_groups(self) -> list[MonitorGroupPublic]:
        ch_map = {c.id: c for c in self.list_channels()}
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM monitor_groups ORDER BY updated_at DESC").fetchall()
            return [self._hydrate_monitor_group(r, ch_map) for r in rows]

    def get_monitor_group(self, group_id: str) -> MonitorGroupPublic | None:
        ch_map = {c.id: c for c in self.list_channels()}
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM monitor_groups WHERE id = ?", (group_id,)).fetchone()
            return self._hydrate_monitor_group(row, ch_map) if row else None

    def create_monitor_group(self, payload: MonitorGroupCreate) -> MonitorGroupPublic:
        ch = self.get_channel(payload.channel_id)
        if ch is None:
            raise ValueError(f"渠道不存在: {payload.channel_id}")
        gid = f"mg-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        dedup_protos = list(dict.fromkeys(payload.protocols))
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO monitor_groups (
                    id, name, channel_id, model, protocols_json, interval_sec,
                    enabled, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gid,
                    payload.name.strip(),
                    payload.channel_id,
                    payload.model.strip(),
                    json.dumps([p.value for p in dedup_protos]),
                    payload.interval_sec,
                    1 if payload.enabled else 0,
                    payload.notes.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM monitor_groups WHERE id = ?", (gid,)).fetchone()
            assert row is not None
            return self._hydrate_monitor_group(row, {ch.id: ch})

    def update_monitor_group(self, group_id: str, patch: MonitorGroupUpdate) -> MonitorGroupPublic | None:
        existing = self.get_monitor_group(group_id)
        if existing is None:
            return None
        channel_id = patch.channel_id if patch.channel_id is not None else existing.channel_id
        ch = self.get_channel(channel_id)
        if ch is None:
            raise ValueError(f"渠道不存在: {channel_id}")

        name = patch.name.strip() if patch.name is not None else existing.name
        model = patch.model.strip() if patch.model is not None else existing.model
        protocols = list(dict.fromkeys(patch.protocols)) if patch.protocols is not None else existing.protocols
        interval_sec = patch.interval_sec if patch.interval_sec is not None else existing.interval_sec
        enabled = patch.enabled if patch.enabled is not None else existing.enabled
        notes = patch.notes.strip() if patch.notes is not None else existing.notes
        now = _utc_now()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE monitor_groups
                SET name = ?, channel_id = ?, model = ?, protocols_json = ?,
                    interval_sec = ?, enabled = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    channel_id,
                    model,
                    json.dumps([p.value for p in protocols]),
                    interval_sec,
                    1 if enabled else 0,
                    notes,
                    now,
                    group_id,
                ),
            )
            row = conn.execute("SELECT * FROM monitor_groups WHERE id = ?", (group_id,)).fetchone()
            assert row is not None
            return self._hydrate_monitor_group(row, {ch.id: ch})

    def delete_monitor_group(self, group_id: str) -> bool:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM monitor_observations WHERE group_id = ?", (group_id,))
            conn.execute("DELETE FROM switch_events WHERE group_id = ?", (group_id,))
            cur = conn.execute("DELETE FROM monitor_groups WHERE id = ?", (group_id,))
            return cur.rowcount > 0

    def record_monitor_observation(
        self,
        group_id: str,
        result: ProbeResult,
    ) -> SwitchChangelogItem | None:
        """记录监控组单条协议的一次观测，并在归属发生真实切换时生成 SwitchChangelog。

        遵循严格判定边界：本次探测失败时只记录失败，不覆盖上次有效归属，也不伪造切换事件。
        """
        succeeded = result.status in {ProbeStatus.HEALTHY, ProbeStatus.DEGRADED, ProbeStatus.MODEL_DRIFT}
        fp = result.fingerprint
        prov_id = fp.inferred_provider_id if succeeded else "unclassified"
        prov_name = fp.inferred_provider_name if succeeded else "未判定"
        prov_color = fp.inferred_provider_color if succeeded else "#94a3b8"
        error_note = None if succeeded else (
            f"HTTP {result.http_status}：{result.status_reason}" if result.http_status else result.status_reason
        )

        switch_event: SwitchChangelogItem | None = None

        with self._lock, self._connect() as conn:
            if succeeded and prov_id != "unclassified":
                prev_attr = conn.execute(
                    """
                    SELECT provider_id, provider_name, provider_color, response_id_shape
                    FROM monitor_observations
                    WHERE group_id = ? AND protocol = ? AND succeeded = 1 AND provider_id != 'unclassified'
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (group_id, result.protocol.value),
                ).fetchone()

                if prev_attr is not None and prev_attr["provider_id"] != prov_id:
                    reason_parts: list[str] = []
                    if prev_attr["response_id_shape"] or fp.response_id_shape:
                        reason_parts.append(
                            f"ID 形态由 {prev_attr['response_id_shape'] or '无'} 变为 {fp.response_id_shape or '无'}"
                        )
                    if fp.attribution_evidences:
                        reason_parts.append("；".join(fp.attribution_evidences[:2]))
                    reason_text = "；".join(reason_parts) or "上游客户端特征归属发生变化"

                    ev_id = f"sw-{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        """
                        INSERT INTO switch_events (
                            id, created_at, group_id, protocol,
                            from_provider_id, from_provider_name, from_provider_color,
                            to_provider_id, to_provider_name, to_provider_color,
                            from_id_shape, to_id_shape, reason, user_note, probe_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?)
                        """,
                        (
                            ev_id,
                            result.created_at,
                            group_id,
                            result.protocol.value,
                            prev_attr["provider_id"],
                            prev_attr["provider_name"],
                            prev_attr["provider_color"],
                            prov_id,
                            prov_name,
                            prov_color,
                            prev_attr["response_id_shape"],
                            fp.response_id_shape,
                            reason_text,
                            result.id,
                        ),
                    )
                    switch_event = SwitchChangelogItem(
                        id=ev_id,
                        created_at=result.created_at,
                        group_id=group_id,
                        protocol=result.protocol,
                        from_provider_id=prev_attr["provider_id"],
                        from_provider_name=prev_attr["provider_name"],
                        from_provider_color=prev_attr["provider_color"],
                        to_provider_id=prov_id,
                        to_provider_name=prov_name,
                        to_provider_color=prov_color,
                        from_id_shape=prev_attr["response_id_shape"],
                        to_id_shape=fp.response_id_shape,
                        reason=reason_text,
                        user_note="",
                        probe_id=result.id,
                    )
                    # 同时写入全局突变告警，确保顶部通知同步提示
                    conn.execute(
                        """
                        INSERT INTO drift_alerts (
                            id, created_at, channel_id, channel_name, model, severity,
                            alert_type, message, previous_value, current_value, probe_id, acknowledged
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """,
                        (
                            uuid.uuid4().hex[:14],
                            result.created_at,
                            result.channel_id,
                            result.channel_name,
                            result.model,
                            AlertSeverity.WARNING.value,
                            "upstream_switched",
                            f"[{result.protocol.value}] 上游切换：{prev_attr['provider_name']} → {prov_name}（{reason_text}）",
                            prev_attr["provider_name"],
                            prov_name,
                            result.id,
                        ),
                    )

            conn.execute(
                """
                INSERT INTO monitor_observations (
                    id, created_at, group_id, protocol, probe_id, succeeded, status,
                    http_status, latency_ms, response_id, response_id_shape,
                    system_fingerprint, service_tier, provider_id, provider_name,
                    provider_color, evidences_json, error_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex[:14],
                    result.created_at,
                    group_id,
                    result.protocol.value,
                    result.id,
                    1 if succeeded else 0,
                    result.status.value,
                    result.http_status,
                    result.metrics.total_ms,
                    fp.response_id,
                    fp.response_id_shape,
                    fp.system_fingerprint,
                    fp.service_tier,
                    prov_id,
                    prov_name,
                    prov_color,
                    json.dumps(fp.attribution_evidences, ensure_ascii=False),
                    error_note,
                ),
            )

        return switch_event

    def get_monitor_dashboard(
        self,
        group_id: str,
        *,
        hours: int = 24,
        slot_minutes: int = 10,
    ) -> MonitorGroupDashboard | None:
        """聚合生成多协议上游切换监控看板（Sticky 当前卡片 + Changelog + 24h 分桶时间轴）。"""
        group = self.get_monitor_group(group_id)
        if group is None:
            return None

        now = datetime.now(timezone.utc)
        total_slots = max(12, min(288, int((hours * 60) // slot_minutes)))
        window_start = now - timedelta(minutes=total_slots * slot_minutes)
        window_start_iso = window_start.isoformat()

        protocol_cards: list[ProtocolMonitorCard] = []
        timeline_rows: list[ProtocolTimelineRow] = []
        legend_map: dict[str, LegendEntry] = {}

        with self._lock, self._connect() as conn:
            obs_24h = conn.execute(
                """
                SELECT * FROM monitor_observations
                WHERE group_id = ? AND created_at >= ?
                ORDER BY created_at ASC
                """,
                (group_id, window_start_iso),
            ).fetchall()

            total_probes_24h = len(obs_24h)
            failed_probes_24h = sum(1 for r in obs_24h if not r["succeeded"])
            latest_probe_at = obs_24h[-1]["created_at"] if obs_24h else None

            switch_rows = conn.execute(
                """
                SELECT * FROM switch_events
                WHERE group_id = ?
                ORDER BY created_at DESC
                LIMIT 50
                """,
                (group_id,),
            ).fetchall()
            changelog = [
                SwitchChangelogItem(
                    id=r["id"],
                    created_at=r["created_at"],
                    group_id=r["group_id"],
                    protocol=ProtocolType(r["protocol"]),
                    from_provider_id=r["from_provider_id"],
                    from_provider_name=r["from_provider_name"],
                    from_provider_color=r["from_provider_color"],
                    to_provider_id=r["to_provider_id"],
                    to_provider_name=r["to_provider_name"],
                    to_provider_color=r["to_provider_color"],
                    from_id_shape=r["from_id_shape"],
                    to_id_shape=r["to_id_shape"],
                    reason=r["reason"],
                    user_note=r["user_note"] or "",
                    probe_id=r["probe_id"],
                )
                for r in switch_rows
            ]
            switch_count_24h = sum(1 for c in changelog if c.created_at >= window_start_iso)
            failure_windows: list[FailureWindowItem] = []

            for proto in group.protocols:
                p_label, p_hint = PROTOCOL_UI_META.get(proto, (proto.value, ""))

                # 取该协议最近 200 条历史以精确回溯 Sticky 归属及持续起点
                proto_hist = conn.execute(
                    """
                    SELECT * FROM monitor_observations
                    WHERE group_id = ? AND protocol = ?
                    ORDER BY created_at DESC
                    LIMIT 200
                    """,
                    (group_id, proto.value),
                ).fetchall()

                latest_row = proto_hist[0] if proto_hist else None
                last_good = next(
                    (r for r in proto_hist if r["succeeded"] and r["provider_id"] != "unclassified"),
                    None,
                )
                if last_good is None:
                    last_good = next((r for r in proto_hist if r["succeeded"]), None)

                since_at: str | None = None
                if last_good is not None:
                    target_pid = last_good["provider_id"]
                    since_at = last_good["created_at"]
                    for r in proto_hist:
                        if not r["succeeded"]:
                            continue
                        if r["provider_id"] == target_pid:
                            since_at = r["created_at"]
                        else:
                            break

                if last_good is not None and last_good["provider_id"] != "unclassified":
                    legend_map[last_good["provider_id"]] = LegendEntry(
                        provider_id=last_good["provider_id"],
                        provider_name=last_good["provider_name"],
                        color=last_good["provider_color"],
                    )

                card = ProtocolMonitorCard(
                    protocol=proto,
                    protocol_label=p_label,
                    endpoint_hint=p_hint,
                    current_provider_id=last_good["provider_id"] if last_good else "unclassified",
                    current_provider_name=last_good["provider_name"] if last_good else "未判定",
                    current_provider_color=last_good["provider_color"] if last_good else "#94a3b8",
                    since_at=since_at,
                    duration_text=_format_duration_cn(since_at),
                    response_id=last_good["response_id"] if last_good else None,
                    response_id_shape=last_good["response_id_shape"] if last_good else None,
                    system_fingerprint=last_good["system_fingerprint"] if last_good else None,
                    service_tier=last_good["service_tier"] if last_good else None,
                    evidences=json.loads(last_good["evidences_json"] or "[]") if last_good else [],
                    latest_status=ProbeStatus(latest_row["status"]) if latest_row else None,
                    latest_http_status=latest_row["http_status"] if latest_row else None,
                    latest_latency_ms=latest_row["latency_ms"] if latest_row else None,
                    latest_probe_id=latest_row["probe_id"] if latest_row else None,
                    latest_probe_at=latest_row["created_at"] if latest_row else None,
                    latest_failed=bool(latest_row and not latest_row["succeeded"]),
                    latest_error_note=latest_row["error_note"] if (latest_row and not latest_row["succeeded"]) else None,
                )
                protocol_cards.append(card)

                # 生成该协议的 24 小时时间桶（每 slot_minutes 1 格）
                proto_24h = [r for r in obs_24h if r["protocol"] == proto.value]
                buckets: list[list[sqlite3.Row]] = [[] for _ in range(total_slots)]
                slot_span_sec = slot_minutes * 60
                for row in proto_24h:
                    try:
                        dt = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
                        offset = (dt.astimezone(timezone.utc) - window_start).total_seconds()
                        idx = int(offset // slot_span_sec)
                        if 0 <= idx < total_slots:
                            buckets[idx].append(row)
                    except Exception:
                        continue

                slots: list[TimelineSlot] = []
                for idx, items in enumerate(buckets):
                    s_start = window_start + timedelta(minutes=idx * slot_minutes)
                    s_end = s_start + timedelta(minutes=slot_minutes)
                    if not items:
                        slots.append(
                            TimelineSlot(
                                slot_index=idx,
                                start_at=s_start.isoformat(),
                                end_at=s_end.isoformat(),
                                state="empty",
                            )
                        )
                        continue
                    fail_cnt = sum(1 for it in items if not it["succeeded"])
                    good_items = [it for it in items if it["succeeded"]]
                    latencies = [float(it["latency_ms"]) for it in items if it["latency_ms"]]
                    avg_lat = round(sum(latencies) / len(latencies), 1) if latencies else None
                    latest_in_slot = items[-1]

                    if not good_items:
                        slots.append(
                            TimelineSlot(
                                slot_index=idx,
                                start_at=s_start.isoformat(),
                                end_at=s_end.isoformat(),
                                state="failed",
                                provider_name="探测失败",
                                provider_color="#ef4444",
                                probe_count=len(items),
                                fail_count=fail_cnt,
                                latest_probe_id=latest_in_slot["probe_id"],
                                avg_latency_ms=avg_lat,
                            )
                        )
                    else:
                        chosen = good_items[-1]
                        if chosen["provider_id"] != "unclassified":
                            legend_map[chosen["provider_id"]] = LegendEntry(
                                provider_id=chosen["provider_id"],
                                provider_name=chosen["provider_name"],
                                color=chosen["provider_color"],
                            )
                            slots.append(
                                TimelineSlot(
                                    slot_index=idx,
                                    start_at=s_start.isoformat(),
                                    end_at=s_end.isoformat(),
                                    state="attributed",
                                    provider_id=chosen["provider_id"],
                                    provider_name=chosen["provider_name"],
                                    provider_color=chosen["provider_color"],
                                    probe_count=len(items),
                                    fail_count=fail_cnt,
                                    latest_probe_id=chosen["probe_id"],
                                    avg_latency_ms=avg_lat,
                                )
                            )
                        else:
                            slots.append(
                                TimelineSlot(
                                    slot_index=idx,
                                    start_at=s_start.isoformat(),
                                    end_at=s_end.isoformat(),
                                    state="unclassified",
                                    provider_id="unclassified",
                                    provider_name="未判定",
                                    provider_color="#94a3b8",
                                    probe_count=len(items),
                                    fail_count=fail_cnt,
                                    latest_probe_id=chosen["probe_id"],
                                    avg_latency_ms=avg_lat,
                                )
                            )

                timeline_rows.append(
                    ProtocolTimelineRow(protocol=proto, protocol_label=p_label, slots=slots)
                )

                # 合并连续探测失败时间槽，生成失败区间汇总
                run_start_slot: TimelineSlot | None = None
                run_end_slot: TimelineSlot | None = None
                run_slot_count = 0
                run_fail_total = 0
                for sl in slots:
                    if sl.fail_count > 0:
                        if run_start_slot is None:
                            run_start_slot = sl
                        run_end_slot = sl
                        run_slot_count += 1
                        run_fail_total += sl.fail_count
                    elif run_start_slot is not None and run_end_slot is not None:
                        failure_windows.append(
                            FailureWindowItem(
                                protocol=proto,
                                protocol_label=p_label,
                                start_at=run_start_slot.start_at,
                                end_at=run_end_slot.end_at,
                                duration_minutes=run_slot_count * slot_minutes,
                                fail_count=run_fail_total,
                            )
                        )
                        run_start_slot = None
                        run_end_slot = None
                        run_slot_count = 0
                        run_fail_total = 0
                if run_start_slot is not None and run_end_slot is not None:
                    failure_windows.append(
                        FailureWindowItem(
                            protocol=proto,
                            protocol_label=p_label,
                            start_at=run_start_slot.start_at,
                            end_at=run_end_slot.end_at,
                            duration_minutes=run_slot_count * slot_minutes,
                            fail_count=run_fail_total,
                        )
                    )

        failure_windows.sort(key=lambda w: w.end_at, reverse=True)

        return MonitorGroupDashboard(
            group=group,
            window_hours=hours,
            total_probes_24h=total_probes_24h,
            failed_probes_24h=failed_probes_24h,
            switch_count_24h=switch_count_24h,
            latest_probe_at=latest_probe_at,
            protocol_cards=protocol_cards,
            changelog=changelog,
            failure_windows=failure_windows[:12],
            timeline_rows=timeline_rows,
            legend=list(legend_map.values()),
            slot_minutes=slot_minutes,
            total_slots=total_slots,
        )

    def delete_switch_event(self, event_id: str) -> bool:
        """删除单条误报或过期的上游切换记录。"""
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM switch_events WHERE id = ?", (event_id,))
            return cur.rowcount > 0

    def update_switch_event_note(self, event_id: str, user_note: str) -> SwitchChangelogItem | None:
        """更新单条上游切换记录的人工备注。"""
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE switch_events SET user_note = ? WHERE id = ?",
                (user_note.strip(), event_id),
            )
            if cur.rowcount == 0:
                return None
            r = conn.execute("SELECT * FROM switch_events WHERE id = ?", (event_id,)).fetchone()
            if r is None:
                return None
            return SwitchChangelogItem(
                id=r["id"],
                created_at=r["created_at"],
                group_id=r["group_id"],
                protocol=ProtocolType(r["protocol"]),
                from_provider_id=r["from_provider_id"],
                from_provider_name=r["from_provider_name"],
                from_provider_color=r["from_provider_color"],
                to_provider_id=r["to_provider_id"],
                to_provider_name=r["to_provider_name"],
                to_provider_color=r["to_provider_color"],
                from_id_shape=r["from_id_shape"],
                to_id_shape=r["to_id_shape"],
                reason=r["reason"],
                user_note=r["user_note"] or "",
                probe_id=r["probe_id"],
            )

    def recompute_monitor_group(self, group_id: str) -> dict[str, int] | None:
        """按当前生效的归属规则重算监控组全部历史观测，并干净重建真实切换日志。"""
        group = self.get_monitor_group(group_id)
        if group is None:
            return None
        rules = self.list_upstream_rules()
        active_rule_ids = {r.id for r in rules if r.enabled}

        with self._lock, self._connect() as conn:
            obs_rows = conn.execute(
                """
                SELECT o.*, p.payload_json AS probe_payload
                FROM monitor_observations o
                LEFT JOIN probe_results p ON p.id = o.probe_id
                WHERE o.group_id = ?
                ORDER BY o.created_at ASC
                """,
                (group_id,),
            ).fetchall()

            existing_notes: dict[tuple[str, str], str] = {
                (r["protocol"], r["probe_id"]): (r["user_note"] or "")
                for r in conn.execute(
                    "SELECT protocol, probe_id, user_note FROM switch_events WHERE group_id = ?",
                    (group_id,),
                ).fetchall()
                if (r["user_note"] or "").strip()
            }

            recomputed: list[dict] = []
            for r in obs_rows:
                succeeded = bool(r["succeeded"])
                proto = ProtocolType(r["protocol"])
                prov_id = r["provider_id"]
                prov_name = r["provider_name"]
                prov_color = r["provider_color"]
                evidences: list[str] = json.loads(r["evidences_json"] or "[]")
                id_shape = r["response_id_shape"]

                if not succeeded:
                    prov_id, prov_name, prov_color = "unclassified", "未判定", "#94a3b8"
                elif r["probe_payload"]:
                    try:
                        pr = ProbeResult.model_validate_json(r["probe_payload"])
                        fp = pr.fingerprint
                        id_shape = fp.response_id_shape or id_shape
                        pid, pname, pcolor, pevs, _ = evaluate_upstream_attribution(
                            rules=rules,
                            protocol=pr.protocol,
                            network=pr.network,
                            response_headers=pr.raw.response_headers,
                            response_id=fp.response_id,
                            request_id=fp.request_id,
                            system_fingerprint=fp.system_fingerprint,
                            service_tier=fp.service_tier,
                            extra_fields=fp.extra_signals,
                            item_ids=fp.item_ids,
                            thinking_signatures=fp.thinking_signatures,
                            usage_fields=fp.usage_fields,
                            prompt_cache_key=fp.prompt_cache_key,
                            reasoning_style=fp.reasoning_style,
                        )
                        if pid == "unclassified":
                            # 若原始探测本身曾通过穿透（非已废弃规则）命中现行有效规则，保留该穿透结论
                            for pen in fp.penetration_evidences:
                                if (
                                    pen.status == "hit"
                                    and pen.inferred_provider_id
                                    and pen.inferred_provider_id in active_rule_ids
                                ):
                                    pid = pen.inferred_provider_id
                                    pname = pen.inferred_provider_name or pname
                                    pcolor = pen.inferred_provider_color or pcolor
                                    if pen.summary:
                                        pevs = list(dict.fromkeys([pen.summary, *pevs]))[:8]
                                    break
                        prov_id, prov_name, prov_color, evidences = pid, pname, pcolor, pevs
                    except Exception:
                        if prov_id == "builtin-gateway-rewritten-od":
                            prov_id, prov_name, prov_color = (
                                "unclassified",
                                "未暴露底层上游（ID 已改写）",
                                "#64748b",
                            )
                elif prov_id == "builtin-gateway-rewritten-od":
                    prov_id, prov_name, prov_color = (
                        "unclassified",
                        "未暴露底层上游（ID 已改写）",
                        "#64748b",
                    )

                try:
                    ts = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = 0.0

                recomputed.append(
                    {
                        "id": r["id"],
                        "created_at": r["created_at"],
                        "ts": ts,
                        "protocol": proto,
                        "probe_id": r["probe_id"],
                        "succeeded": succeeded,
                        "response_id_shape": id_shape,
                        "provider_id": prov_id,
                        "provider_name": prov_name,
                        "provider_color": prov_color,
                        "evidences": evidences,
                    }
                )

            # 同轮跨协议归属关联（45 秒窗口内同组多协议协同穿透）
            rounds: list[list[dict]] = []
            for item in recomputed:
                if not rounds or abs(item["ts"] - rounds[-1][0]["ts"]) > 45.0:
                    rounds.append([item])
                else:
                    rounds[-1].append(item)

            for batch in rounds:
                direct_hits = [
                    x for x in batch if x["succeeded"] and x["provider_id"] != "unclassified"
                ]
                unique_ids = {x["provider_id"] for x in direct_hits}
                if len(unique_ids) == 1 and direct_hits:
                    ref = direct_hits[0]
                    peer_names = ", ".join(dict.fromkeys(x["protocol"].value for x in direct_hits))
                    for x in batch:
                        if x["succeeded"] and x["provider_id"] == "unclassified":
                            x["provider_id"] = ref["provider_id"]
                            x["provider_name"] = ref["provider_name"]
                            x["provider_color"] = ref["provider_color"]
                            note = (
                                f"本协议顶层 ID 被改写，经同轮 {peer_names} 协议穿透确认底层上游为 "
                                f"{ref['provider_name']}"
                            )
                            x["evidences"] = list(dict.fromkeys([note, *x["evidences"]]))[:8]

            # 写回观测归属，并按时间顺序干净重建切换记录
            updated_obs = 0
            for x in recomputed:
                conn.execute(
                    """
                    UPDATE monitor_observations
                    SET provider_id = ?, provider_name = ?, provider_color = ?, evidences_json = ?
                    WHERE id = ?
                    """,
                    (
                        x["provider_id"],
                        x["provider_name"],
                        x["provider_color"],
                        json.dumps(x["evidences"], ensure_ascii=False),
                        x["id"],
                    ),
                )
                updated_obs += 1

            conn.execute("DELETE FROM switch_events WHERE group_id = ?", (group_id,))
            last_good_by_proto: dict[str, dict] = {}
            switches_rebuilt = 0
            for x in recomputed:
                if not x["succeeded"] or x["provider_id"] == "unclassified":
                    continue
                pkey = x["protocol"].value
                prev = last_good_by_proto.get(pkey)
                if prev is not None and prev["provider_id"] != x["provider_id"]:
                    reason_parts: list[str] = []
                    if prev["response_id_shape"] or x["response_id_shape"]:
                        reason_parts.append(
                            f"ID 形态由 {prev['response_id_shape'] or '无'} 变为 {x['response_id_shape'] or '无'}"
                        )
                    if x["evidences"]:
                        reason_parts.append("；".join(x["evidences"][:2]))
                    reason_text = "；".join(reason_parts) or "上游客户端特征归属发生变化"
                    saved_note = existing_notes.get((pkey, x["probe_id"]), "")
                    conn.execute(
                        """
                        INSERT INTO switch_events (
                            id, created_at, group_id, protocol,
                            from_provider_id, from_provider_name, from_provider_color,
                            to_provider_id, to_provider_name, to_provider_color,
                            from_id_shape, to_id_shape, reason, user_note, probe_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"sw-{uuid.uuid4().hex[:10]}",
                            x["created_at"],
                            group_id,
                            pkey,
                            prev["provider_id"],
                            prev["provider_name"],
                            prev["provider_color"],
                            x["provider_id"],
                            x["provider_name"],
                            x["provider_color"],
                            prev["response_id_shape"],
                            x["response_id_shape"],
                            reason_text,
                            saved_note,
                            x["probe_id"],
                        ),
                    )
                    switches_rebuilt += 1
                last_good_by_proto[pkey] = x

            # 同步清理对应监控组历史告警中残留的废弃伪上游告警
            conn.execute(
                """
                DELETE FROM drift_alerts
                WHERE alert_type = 'upstream_switched'
                  AND (previous_value = '中转重写层 (od-* 脱敏)' OR current_value = '中转重写层 (od-* 脱敏)')
                """
            )

        return {"observations_recomputed": updated_obs, "switches_rebuilt": switches_rebuilt}

    def export_monitor_observations(self, group_id: str, limit: int = 500) -> list[dict]:
        """导出某监控组的原始观测时间序列（供 history.json 下载）。"""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM monitor_observations
                WHERE group_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (group_id, max(1, min(limit, 2000))),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "created_at": r["created_at"],
                    "protocol": r["protocol"],
                    "probe_id": r["probe_id"],
                    "succeeded": bool(r["succeeded"]),
                    "status": r["status"],
                    "http_status": r["http_status"],
                    "latency_ms": r["latency_ms"],
                    "response_id": r["response_id"],
                    "response_id_shape": r["response_id_shape"],
                    "system_fingerprint": r["system_fingerprint"],
                    "service_tier": r["service_tier"],
                    "provider_id": r["provider_id"],
                    "provider_name": r["provider_name"],
                    "evidences": json.loads(r["evidences_json"] or "[]"),
                    "error_note": r["error_note"],
                }
                for r in rows
            ]

    # ======================== 智力评测历史持久化 ========================

    def save_benchmark_run(self, result: BenchmarkRunResult) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO benchmark_runs (
                    id, created_at, channel_id, channel_name, protocol, base_url, model,
                    overall_score, grade, passed_cases, total_cases, avg_latency_ms, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.id,
                    result.created_at,
                    result.channel_id,
                    result.channel_name,
                    result.protocol.value,
                    result.base_url,
                    result.model,
                    result.overall_score,
                    result.grade,
                    result.passed_cases,
                    result.total_cases,
                    result.avg_latency_ms,
                    result.model_dump_json(),
                ),
            )

    def list_benchmark_history(self, limit: int = 50) -> list[BenchmarkHistorySummary]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM benchmark_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
            out: list[BenchmarkHistorySummary] = []
            for r in rows:
                full = BenchmarkRunResult.model_validate_json(r["payload_json"])
                out.append(
                    BenchmarkHistorySummary(
                        id=full.id,
                        created_at=full.created_at,
                        channel_id=full.channel_id,
                        channel_name=full.channel_name,
                        base_url=full.base_url,
                        model=full.model,
                        protocol=full.protocol,
                        overall_score=full.overall_score,
                        grade=full.grade,
                        passed_cases=full.passed_cases,
                        total_cases=full.total_cases,
                        avg_latency_ms=full.avg_latency_ms,
                        providers_seen=_sanitize_providers(full.providers_seen),
                        downgrade_signals=full.downgrade_signals,
                        category_scores={c.category: c.score for c in full.categories},
                    )
                )
            return out

    def get_benchmark_detail(self, run_id: str) -> BenchmarkRunResult | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM benchmark_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if not row:
                return None
            full = BenchmarkRunResult.model_validate_json(row["payload_json"])
            full.providers_seen = _sanitize_providers(full.providers_seen)
            for c in full.cases:
                if c.inferred_provider_name in _OBSOLETE_PROVIDER_LABELS:
                    c.inferred_provider_name = "未暴露底层上游（ID 已改写）"
            return full

    def delete_benchmark_run(self, run_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM benchmark_runs WHERE id = ?", (run_id,))
            return cur.rowcount > 0

    def get_benchmark_leaderboard(
        self,
        *,
        sort_by: str = "best_score",
        model_filter: str | None = None,
        limit: int = 50,
    ) -> list[LeaderboardEntry]:
        """按（渠道 + 模型 + 协议）聚合历史智力评测并生成实时排行榜。"""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM benchmark_runs ORDER BY created_at DESC LIMIT 500"
            ).fetchall()

        grouped: dict[tuple[str, str, str, str], list[BenchmarkRunResult]] = {}
        keyword = (model_filter or "").strip().lower()
        for r in rows:
            full = BenchmarkRunResult.model_validate_json(r["payload_json"])
            ch_label = (full.channel_name or full.base_url).strip()
            if keyword and keyword not in full.model.lower() and keyword not in ch_label.lower():
                continue
            key = (ch_label, full.base_url, full.model, full.protocol.value)
            grouped.setdefault(key, []).append(full)

        entries: list[LeaderboardEntry] = []
        for (ch_label, base_url, model, _), runs in grouped.items():
            # runs 已按 created_at DESC 排序
            latest = runs[0]
            scores = [x.overall_score for x in runs]
            latencies = [x.avg_latency_ms for x in runs if x.avg_latency_ms > 0]
            total_passed = sum(x.passed_cases for x in runs)
            total_cases = sum(x.total_cases for x in runs)
            providers: list[str] = []
            for x in runs:
                for p in _sanitize_providers(x.providers_seen):
                    if p not in providers:
                        providers.append(p)
            # 按维度取最近一次有效评测得分，避免早期参数未调优的历史拉低当前画像
            cat_scores: dict[str, float] = {}
            for x in runs:
                for cat in x.categories:
                    if cat.category not in cat_scores:
                        cat_scores[cat.category] = cat.score

            entries.append(
                LeaderboardEntry(
                    rank=0,
                    channel_name=ch_label,
                    base_url=base_url,
                    model=model,
                    protocol=latest.protocol,
                    best_score=round(max(scores), 1),
                    avg_score=round(sum(scores) / len(scores), 1),
                    latest_score=round(latest.overall_score, 1),
                    latest_grade=latest.grade,
                    avg_latency_ms=round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                    pass_rate=round((total_passed / max(1, total_cases)) * 100.0, 1),
                    runs_count=len(runs),
                    latest_run_id=latest.id,
                    latest_at=latest.created_at,
                    providers_seen=providers,
                    downgrade_count=sum(1 for x in runs if len(x.downgrade_signals) > 0),
                    category_scores=cat_scores,
                )
            )

        if sort_by == "speed":
            entries.sort(key=lambda e: (e.avg_latency_ms if e.avg_latency_ms > 0 else 999999.0, -e.best_score))
        elif sort_by == "avg_score":
            entries.sort(key=lambda e: (-e.avg_score, -e.best_score, e.avg_latency_ms))
        elif sort_by == "latest_score":
            entries.sort(key=lambda e: (-e.latest_score, -e.best_score, e.avg_latency_ms))
        elif sort_by == "pass_rate":
            entries.sort(key=lambda e: (-e.pass_rate, -e.best_score, e.avg_latency_ms))
        elif sort_by.startswith("cat:"):
            target_cat = sort_by[4:]
            entries.sort(
                key=lambda e: (
                    -(e.category_scores.get(target_cat, -1.0)),
                    -e.best_score,
                    e.avg_latency_ms,
                )
            )
        else:
            entries.sort(key=lambda e: (-e.best_score, -e.latest_score, e.avg_latency_ms))

        trimmed = entries[: max(1, min(limit, 100))]
        for idx, item in enumerate(trimmed, start=1):
            item.rank = idx
        return trimmed

    # ======================== 15 路底裤透视历史持久化 ========================

    def save_prompt_audit(self, report: PromptAuditReport) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prompt_audits (
                    id, created_at, protocol, base_url, model, verdict,
                    normalcy_level, transparency_score, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.id,
                    report.created_at,
                    report.protocol.value,
                    report.base_url,
                    report.model,
                    report.verdict,
                    report.normalcy_level,
                    report.transparency_score,
                    report.model_dump_json(),
                ),
            )

    def list_prompt_audits(self, limit: int = 30) -> list[PromptAuditHistorySummary]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM prompt_audits ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
            out: list[PromptAuditHistorySummary] = []
            for r in rows:
                rep = PromptAuditReport.model_validate_json(r["payload_json"])
                out.append(
                    PromptAuditHistorySummary(
                        id=rep.id,
                        created_at=rep.created_at,
                        protocol=rep.protocol,
                        base_url=rep.base_url,
                        model=rep.model,
                        verdict=rep.verdict,
                        verdict_label=rep.verdict_label,
                        normalcy_level=rep.normalcy_level,
                        transparency_score=rep.transparency_score,
                        upstream_nature=rep.upstream_nature,
                        estimated_fixed_overhead_tokens=rep.estimated_fixed_overhead_tokens,
                        estimated_billing_multiplier=rep.estimated_billing_multiplier,
                        identity_mismatch=bool(rep.identity_mismatch_note),
                    )
                )
            return out

    def get_prompt_audit(self, audit_id: str) -> PromptAuditReport | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM prompt_audits WHERE id = ?", (audit_id,)
            ).fetchone()
            return PromptAuditReport.model_validate_json(row["payload_json"]) if row else None

    def delete_prompt_audit(self, audit_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM prompt_audits WHERE id = ?", (audit_id,))
            return cur.rowcount > 0

    # ======================== 自定义/远程同步智力题库 CRUD ========================

    def list_custom_benchmark_cases(self, *, only_enabled: bool = False) -> list[CustomBenchmarkCase]:
        where = "WHERE enabled = 1" if only_enabled else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT case_json FROM custom_benchmark_cases {where} ORDER BY updated_at DESC, title ASC"
            ).fetchall()
            return [CustomBenchmarkCase.model_validate_json(r["case_json"]) for r in rows]

    def create_custom_benchmark_case(self, payload: CustomBenchmarkCaseCreate) -> CustomBenchmarkCase:
        now = _utc_now()
        cid = f"case-{uuid.uuid4().hex[:10]}"
        item = CustomBenchmarkCase(id=cid, updated_at=now, **payload.model_dump())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO custom_benchmark_cases (
                    id, pack_id, pack_name, category, category_label, title,
                    enabled, source_tag, case_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.pack_id,
                    item.pack_name,
                    item.category,
                    item.category_label,
                    item.title,
                    1 if item.enabled else 0,
                    item.source_tag,
                    item.model_dump_json(),
                    now,
                ),
            )
        return item

    def update_custom_benchmark_case(
        self,
        case_id: str,
        payload: CustomBenchmarkCaseCreate,
    ) -> CustomBenchmarkCase | None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            exists = conn.execute(
                "SELECT id FROM custom_benchmark_cases WHERE id = ?", (case_id,)
            ).fetchone()
            if exists is None:
                return None
            item = CustomBenchmarkCase(id=case_id, updated_at=now, **payload.model_dump())
            conn.execute(
                """
                UPDATE custom_benchmark_cases
                SET pack_id = ?, pack_name = ?, category = ?, category_label = ?,
                    title = ?, enabled = ?, source_tag = ?, case_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    item.pack_id,
                    item.pack_name,
                    item.category,
                    item.category_label,
                    item.title,
                    1 if item.enabled else 0,
                    item.source_tag,
                    item.model_dump_json(),
                    now,
                    case_id,
                ),
            )
            return item

    def delete_custom_benchmark_case(self, case_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM custom_benchmark_cases WHERE id = ?", (case_id,))
            return cur.rowcount > 0

    def upsert_imported_benchmark_pack(
        self,
        cases: list[CustomBenchmarkCaseCreate],
        *,
        pack_id: str | None = None,
        pack_name: str | None = None,
        source_tag: str = "imported",
    ) -> list[CustomBenchmarkCase]:
        """批量导入或远程同步题库包，按 (pack_id, title) 幂等更新避免重复堆积。"""
        now = _utc_now()
        saved: list[CustomBenchmarkCase] = []
        with self._lock, self._connect() as conn:
            for raw in cases:
                eff_pack_id = (pack_id or raw.pack_id or "imported").strip()
                eff_pack_name = (pack_name or raw.pack_name or "同步题库包").strip()
                existing = conn.execute(
                    "SELECT id FROM custom_benchmark_cases WHERE pack_id = ? AND title = ?",
                    (eff_pack_id, raw.title.strip()),
                ).fetchone()
                cid = existing["id"] if existing else f"case-{uuid.uuid4().hex[:10]}"
                item = CustomBenchmarkCase(
                    id=cid,
                    updated_at=now,
                    **raw.model_copy(
                        update={
                            "pack_id": eff_pack_id,
                            "pack_name": eff_pack_name,
                            "source_tag": source_tag,
                        }
                    ).model_dump(),
                )
                conn.execute(
                    """
                    INSERT INTO custom_benchmark_cases (
                        id, pack_id, pack_name, category, category_label, title,
                        enabled, source_tag, case_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        pack_id = excluded.pack_id,
                        pack_name = excluded.pack_name,
                        category = excluded.category,
                        category_label = excluded.category_label,
                        title = excluded.title,
                        enabled = excluded.enabled,
                        source_tag = excluded.source_tag,
                        case_json = excluded.case_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        item.id,
                        item.pack_id,
                        item.pack_name,
                        item.category,
                        item.category_label,
                        item.title,
                        1 if item.enabled else 0,
                        item.source_tag,
                        item.model_dump_json(),
                        now,
                    ),
                )
                saved.append(item)
        return saved
