"""
Database persistence layer for BandarFleet Taxi.
Automatically uses PostgreSQL when DATABASE_URL is set (e.g. on Railway.com),
and falls back to built-in SQLite (bandarfleet.db) for local / volume usage.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import psycopg2  # type: ignore
    import psycopg2.extras  # type: ignore
    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False


DEFAULT_CONFIG: Dict[str, Any] = {
    "target_toman": 250000,
    "tolerance_toman": 45000,
    "voucher_code": "Snapp",
    "demo_mode": False,
}


class DatabaseStore:
    def __init__(self, db_path: Path) -> None:
        self.database_url = os.environ.get("DATABASE_URL", "").strip()
        self.db_path = db_path
        self.lock = threading.RLock()
        self.use_postgres = bool(self.database_url and HAS_PSYCOPG2)
        self.engine_name = "PostgreSQL" if self.use_postgres else "SQLite"
        self._sqlite_conn: Optional[sqlite3.Connection] = None
        self._init_schema()

    def _connect(self):
        if self.use_postgres:
            return psycopg2.connect(self.database_url)
        if self._sqlite_conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._sqlite_conn = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                check_same_thread=False,
            )
            self._sqlite_conn.row_factory = sqlite3.Row
        return self._sqlite_conn

    def _ph(self) -> str:
        return "%s" if self.use_postgres else "?"

    def _init_schema(self) -> None:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS app_config (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS accounts (
                        id TEXT PRIMARY KEY,
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        license_key TEXT UNIQUE NOT NULL,
                        phone_number TEXT,
                        access_token TEXT,
                        local_storage_json TEXT,
                        status TEXT,
                        status_label TEXT,
                        error TEXT,
                        origin_json TEXT,
                        destination_json TEXT,
                        distance_km REAL,
                        duration_min INTEGER,
                        selected_service_id INTEGER DEFAULT 1,
                        services_json TEXT,
                        price_before_rial INTEGER,
                        price_after_rial INTEGER,
                        discount_rial INTEGER DEFAULT 0,
                        voucher_code TEXT,
                        voucher_applied INTEGER DEFAULT 0,
                        voucher_message TEXT,
                        ride_id TEXT,
                        demo INTEGER DEFAULT 0,
                        updated_at TEXT
                    )
                    """
                )
                conn.commit()
            finally:
                if self.use_postgres:
                    conn.close()

    def get_config(self) -> Dict[str, Any]:
        cfg = dict(DEFAULT_CONFIG)
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute("SELECT key, value FROM app_config")
                for k, v in cur.fetchall():
                    try:
                        cfg[k] = json.loads(v)
                    except Exception:
                        cfg[k] = v
            finally:
                if self.use_postgres:
                    conn.close()
        return cfg

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        ph = self._ph()
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                for k in ("target_toman", "tolerance_toman", "voucher_code", "demo_mode"):
                    if k in updates:
                        val = json.dumps(updates[k], ensure_ascii=False)
                        if self.use_postgres:
                            cur.execute(
                                f"INSERT INTO app_config (key, value) VALUES ({ph}, {ph}) "
                                f"ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                                (k, val),
                            )
                        else:
                            cur.execute(
                                f"INSERT OR REPLACE INTO app_config (key, value) VALUES ({ph}, {ph})",
                                (k, val),
                            )
                conn.commit()
            finally:
                if self.use_postgres:
                    conn.close()
        return self.get_config()

    @staticmethod
    def _row_to_dict(row: Any, cols: List[str]) -> Dict[str, Any]:
        d = dict(zip(cols, row)) if not isinstance(row, sqlite3.Row) else dict(row)
        return {
            "id": d["id"],
            "sort_order": d["sort_order"],
            "license_key": d["license_key"],
            "phone_number": d["phone_number"] or "نامشخص",
            "access_token": d["access_token"] or "",
            "local_storage": json.loads(d["local_storage_json"] or "{}"),
            "status": d["status"] or "loaded",
            "status_label": d["status_label"] or "",
            "error": d["error"],
            "origin": json.loads(d["origin_json"]) if d["origin_json"] else None,
            "destination": json.loads(d["destination_json"]) if d["destination_json"] else None,
            "distance_km": d["distance_km"],
            "duration_min": d["duration_min"],
            "selected_service_id": d["selected_service_id"] or 1,
            "services": json.loads(d["services_json"] or "[]"),
            "price_before_rial": d["price_before_rial"],
            "price_after_rial": d["price_after_rial"],
            "discount_rial": d["discount_rial"] or 0,
            "voucher_code": d["voucher_code"] or "Snapp",
            "voucher_applied": bool(d["voucher_applied"]),
            "voucher_message": d["voucher_message"],
            "ride_id": d["ride_id"],
            "demo": bool(d["demo"]),
            "updated_at": d["updated_at"] or "",
        }

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT id, sort_order, license_key, phone_number, access_token,
                           local_storage_json, status, status_label, error,
                           origin_json, destination_json, distance_km, duration_min,
                           selected_service_id, services_json, price_before_rial,
                           price_after_rial, discount_rial, voucher_code, voucher_applied,
                           voucher_message, ride_id, demo, updated_at
                    FROM accounts
                    ORDER BY sort_order ASC, id ASC
                    """
                )
                cols = [desc[0] for desc in cur.description]
                return [self._row_to_dict(r, cols) for r in cur.fetchall()]
            finally:
                if self.use_postgres:
                    conn.close()

    def get_account(self, acc_id: str) -> Optional[Dict[str, Any]]:
        ph = self._ph()
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    f"""
                    SELECT id, sort_order, license_key, phone_number, access_token,
                           local_storage_json, status, status_label, error,
                           origin_json, destination_json, distance_km, duration_min,
                           selected_service_id, services_json, price_before_rial,
                           price_after_rial, discount_rial, voucher_code, voucher_applied,
                           voucher_message, ride_id, demo, updated_at
                    FROM accounts WHERE id = {ph}
                    """,
                    (acc_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                cols = [desc[0] for desc in cur.description]
                return self._row_to_dict(row, cols)
            finally:
                if self.use_postgres:
                    conn.close()

    def get_account_by_license(self, license_key: str) -> Optional[Dict[str, Any]]:
        ph = self._ph()
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    f"SELECT id, sort_order FROM accounts WHERE license_key = {ph}",
                    (license_key,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return self.get_account(row[0])
            finally:
                if self.use_postgres:
                    conn.close()

    def next_sort_order(self) -> int:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM accounts")
                val = cur.fetchone()[0]
                return int(val or 1)
            finally:
                if self.use_postgres:
                    conn.close()

    def upsert_account(self, acc: Dict[str, Any]) -> None:
        ph = self._ph()
        params = (
            acc["id"],
            int(acc.get("sort_order", 0)),
            acc["license_key"],
            acc.get("phone_number", "نامشخص"),
            acc.get("access_token", ""),
            json.dumps(acc.get("local_storage") or {}, ensure_ascii=False),
            acc.get("status", "loaded"),
            acc.get("status_label", ""),
            acc.get("error"),
            json.dumps(acc["origin"], ensure_ascii=False) if acc.get("origin") else None,
            json.dumps(acc["destination"], ensure_ascii=False) if acc.get("destination") else None,
            acc.get("distance_km"),
            acc.get("duration_min"),
            int(acc.get("selected_service_id") or 1),
            json.dumps(acc.get("services") or [], ensure_ascii=False),
            acc.get("price_before_rial"),
            acc.get("price_after_rial"),
            int(acc.get("discount_rial") or 0),
            acc.get("voucher_code", "Snapp"),
            1 if acc.get("voucher_applied") else 0,
            acc.get("voucher_message"),
            acc.get("ride_id"),
            1 if acc.get("demo") else 0,
            acc.get("updated_at") or time.strftime("%H:%M:%S"),
        )
        placeholders = ", ".join([ph] * len(params))
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                if self.use_postgres:
                    cur.execute(
                        f"""
                        INSERT INTO accounts (
                            id, sort_order, license_key, phone_number, access_token,
                            local_storage_json, status, status_label, error,
                            origin_json, destination_json, distance_km, duration_min,
                            selected_service_id, services_json, price_before_rial,
                            price_after_rial, discount_rial, voucher_code, voucher_applied,
                            voucher_message, ride_id, demo, updated_at
                        ) VALUES ({placeholders})
                        ON CONFLICT (id) DO UPDATE SET
                            sort_order = EXCLUDED.sort_order,
                            license_key = EXCLUDED.license_key,
                            phone_number = EXCLUDED.phone_number,
                            access_token = EXCLUDED.access_token,
                            local_storage_json = EXCLUDED.local_storage_json,
                            status = EXCLUDED.status,
                            status_label = EXCLUDED.status_label,
                            error = EXCLUDED.error,
                            origin_json = EXCLUDED.origin_json,
                            destination_json = EXCLUDED.destination_json,
                            distance_km = EXCLUDED.distance_km,
                            duration_min = EXCLUDED.duration_min,
                            selected_service_id = EXCLUDED.selected_service_id,
                            services_json = EXCLUDED.services_json,
                            price_before_rial = EXCLUDED.price_before_rial,
                            price_after_rial = EXCLUDED.price_after_rial,
                            discount_rial = EXCLUDED.discount_rial,
                            voucher_code = EXCLUDED.voucher_code,
                            voucher_applied = EXCLUDED.voucher_applied,
                            voucher_message = EXCLUDED.voucher_message,
                            ride_id = EXCLUDED.ride_id,
                            demo = EXCLUDED.demo,
                            updated_at = EXCLUDED.updated_at
                        """,
                        params,
                    )
                else:
                    cur.execute(
                        f"""
                        INSERT OR REPLACE INTO accounts (
                            id, sort_order, license_key, phone_number, access_token,
                            local_storage_json, status, status_label, error,
                            origin_json, destination_json, distance_km, duration_min,
                            selected_service_id, services_json, price_before_rial,
                            price_after_rial, discount_rial, voucher_code, voucher_applied,
                            voucher_message, ride_id, demo, updated_at
                        ) VALUES ({placeholders})
                        """,
                        params,
                    )
                conn.commit()
            finally:
                if self.use_postgres:
                    conn.close()

    def clear_accounts(self) -> None:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute("DELETE FROM accounts")
                conn.commit()
            finally:
                if self.use_postgres:
                    conn.close()
