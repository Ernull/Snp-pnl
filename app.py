#!/usr/bin/env python3
"""
BandarFleet Taxi (بندرفلیت تاکسی)
Multi-Account Snapp Taxi Pre-Ride & Discount Fleet Manager for Bandar Abbas.
Supports Railway.com cloud deployment (0.0.0.0, PORT, PostgreSQL/SQLite, ADMIN_PASSWORD)
as well as zero-dependency local execution.
"""

from __future__ import annotations

import base64
import concurrent.futures
import hmac
import json
import math
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from db import DatabaseStore

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "bandarfleet.db")))

LICENSE_API_PRIMARY = "https://testtok-production2.up.railway.app/api/snapp/get-license/"
SNAPP_PRICE_URL = "https://app.snapp.taxi/api/v3/price"
SNAPP_PIN_URL = "https://locations.snapp.site/v1/passenger/pin/service"
SNAPP_ROUTE_BASE = "https://app.snapp.taxi/api/routing/api/v1/route/mapbox/driving-traffic/"
SNAPP_RIDE_REQUEST_URL = "https://app.snapp.taxi/api/api-base/v2/passenger/ride"
SNAPP_ACTIVE_RIDES_URL = "https://app.snapp.taxi/api/v1/passenger/rides"
SNAPP_CANCEL_WAITING_TMPL = "https://app.snapp.taxi/api/api-base/v2/passenger/ride/{ride_id}/cancel/waiting"
SNAPP_CANCEL_INRIDE_TMPL = "https://app.snapp.taxi/api/api-base/v2/passenger/ride/{ride_id}/cancel/inride"
SNAPP_EXTRA_INFO_TMPL = "https://app.snapp.taxi/api/v1/passenger/ride/{ride_id}/extra-info"
SMAPP_KEY = "e734d9fb9d1dc400bbafaedb8afa3dba"

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
)

BANDAR_ABBAS_HUBS: List[Dict[str, Any]] = [
    {"name": "بلوار امام خمینی - سیتی سنتر", "lat": 27.180024, "lng": 56.278761},
    {"name": "چهارراه فاطمیه", "lat": 27.186420, "lng": 56.283910},
    {"name": "سه راه پلنگ صورتی", "lat": 27.189750, "lng": 56.288420},
    {"name": "محله گلشهر جنوبی - بلوار رسالت", "lat": 27.197840, "lng": 56.322150},
    {"name": "گلشهر شمالی - بلوار دانشگاه", "lat": 27.206310, "lng": 56.328440},
    {"name": "کوی فرهنگیان", "lat": 27.189400, "lng": 56.266500},
    {"name": "محله سورو قدیم", "lat": 27.167920, "lng": 56.229840},
    {"name": "نخل ناخدا", "lat": 27.188640, "lng": 56.348920},
    {"name": "شهرک پیامبر اعظم", "lat": 27.221840, "lng": 56.245120},
    {"name": "محله آزادگان", "lat": 27.196510, "lng": 56.299430},
    {"name": "ششصد دستگاه", "lat": 27.193200, "lng": 56.258700},
    {"name": "محله داماهی", "lat": 27.194120, "lng": 56.311850},
    {"name": "بیمارستان شهید محمدی", "lat": 27.201540, "lng": 56.306720},
    {"name": "فرودگاه بین‌المللی بندرعباس", "lat": 27.218310, "lng": 56.377840},
    {"name": "اسکله شهید حقانی", "lat": 27.175830, "lng": 56.271240},
    {"name": "دانشگاه هرمزگان (پردیس)", "lat": 27.215400, "lng": 56.352600},
    {"name": "محله شاه حسینی", "lat": 27.184150, "lng": 56.271890},
    {"name": "بلوار طالقانی - پارک دلفین", "lat": 27.178200, "lng": 56.261400},
    {"name": "شهرک نور", "lat": 27.210450, "lng": 56.274120},
    {"name": "بلوار ساحلی - شیلات", "lat": 27.182900, "lng": 56.305100},
    {"name": "ترمینال مسافربری خلیج فارس", "lat": 27.209800, "lng": 56.309400},
    {"name": "بازار روز و خیابان بهشتی", "lat": 27.183500, "lng": 56.286900},
]


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def jitter_point(hub: Dict[str, Any], max_offset_deg: float = 0.0028) -> Dict[str, Any]:
    lat = round(hub["lat"] + random.uniform(-max_offset_deg, max_offset_deg), 6)
    lng = round(hub["lng"] + random.uniform(-max_offset_deg, max_offset_deg), 6)
    return {"name": hub["name"], "lat": lat, "lng": lng}


def pick_bandar_abbas_pair(min_km: float = 5.5, max_km: float = 13.5) -> Tuple[Dict[str, Any], Dict[str, Any], float]:
    for _ in range(80):
        h1, h2 = random.sample(BANDAR_ABBAS_HUBS, 2)
        p1 = jitter_point(h1)
        p2 = jitter_point(h2)
        d = haversine_km(p1["lat"], p1["lng"], p2["lat"], p2["lng"])
        if min_km <= d <= max_km:
            return p1, p2, round(d, 2)
    h1, h2 = BANDAR_ABBAS_HUBS[6], BANDAR_ABBAS_HUBS[3]
    p1, p2 = jitter_point(h1, 0.001), jitter_point(h2, 0.001)
    return p1, p2, round(haversine_km(p1["lat"], p1["lng"], p2["lat"], p2["lng"]), 2)


def http_json(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
) -> Tuple[int, Dict[str, Any]]:
    body_bytes = None
    req_headers = dict(headers or {})
    if payload is not None:
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return err.code, parsed
    except Exception as exc:
        return 0, {"error": str(exc)}


def snapp_headers(access_token: str, referer: str = "https://app.snapp.taxi/pre-ride") -> Dict[str, str]:
    return {
        "App-Version": "pwa",
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Origin": "https://app.snapp.taxi",
        "Referer": referer,
        "User-Agent": MOBILE_UA,
        "accept": "*/*",
        "accept-language": "fa-IR,fa;q=0.9,en-US;q=0.8",
        "locale": "fa-IR",
        "x-app-name": "passenger-pwa",
        "x-app-version": "v18.49.0",
    }


class FleetStore:
    def __init__(self, db: DatabaseStore) -> None:
        self.db = db

    @staticmethod
    def _public_account(acc: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in acc.items() if k not in ("local_storage", "access_token")}

    def snapshot(self) -> Dict[str, Any]:
        cfg = self.db.get_config()
        accs = [self._public_account(a) for a in self.db.list_accounts()]
        return {"config": cfg, "db_engine": self.db.engine_name, "accounts": accs}

    def add_or_update_license(self, license_key: str, demo_mode: bool = False) -> Dict[str, Any]:
        key = license_key.strip()
        if not key:
            raise ValueError("کلید لایسنس خالی است")

        cfg = self.db.get_config()
        existing = self.db.get_account_by_license(key)
        acc_id = existing["id"] if existing else f"acc_{uuid.uuid4().hex[:8]}"
        sort_order = existing["sort_order"] if existing else self.db.next_sort_order()

        if demo_mode:
            fake_phone = f"0917{random.randint(1000000, 9999999)}"
            acc = {
                "id": acc_id,
                "sort_order": sort_order,
                "license_key": key,
                "phone_number": fake_phone,
                "access_token": f"DEMO_TOKEN_{uuid.uuid4().hex[:16]}",
                "local_storage": {"accessToken": f"DEMO_{key}", "locale": "fa-IR"},
                "status": "loaded",
                "status_label": "لایسنس دمو بارگذاری شد",
                "error": None,
                "origin": None,
                "destination": None,
                "distance_km": None,
                "duration_min": None,
                "selected_service_id": 1,
                "services": [],
                "price_before_rial": None,
                "price_after_rial": None,
                "discount_rial": 0,
                "voucher_code": cfg["voucher_code"],
                "voucher_applied": False,
                "voucher_message": None,
                "ride_id": None,
                "demo": True,
                "updated_at": time.strftime("%H:%M:%S"),
            }
        else:
            encoded = urllib.parse.quote(key, safe="")
            code, resp = http_json(
                f"{LICENSE_API_PRIMARY}{encoded}",
                method="GET",
                headers={"Accept": "application/json", "User-Agent": MOBILE_UA},
            )
            if not (200 <= code < 300 and resp.get("success")):
                detail = resp.get("detail") or resp.get("error") or f"خطای سرور لایسنس (کد {code})"
                acc = {
                    "id": acc_id,
                    "sort_order": sort_order,
                    "license_key": key,
                    "phone_number": "نامشخص",
                    "access_token": "",
                    "local_storage": {},
                    "status": "error",
                    "status_label": "خطا در لایسنس",
                    "error": detail,
                    "origin": None,
                    "destination": None,
                    "distance_km": None,
                    "duration_min": None,
                    "selected_service_id": 1,
                    "services": [],
                    "price_before_rial": None,
                    "price_after_rial": None,
                    "discount_rial": 0,
                    "voucher_code": cfg["voucher_code"],
                    "voucher_applied": False,
                    "voucher_message": None,
                    "ride_id": None,
                    "demo": False,
                    "updated_at": time.strftime("%H:%M:%S"),
                }
            else:
                data_obj = resp.get("data", {})
                ls_raw = data_obj.get("local_storage", "{}")
                try:
                    ls_dict = json.loads(ls_raw) if isinstance(ls_raw, str) else (ls_raw or {})
                except Exception:
                    ls_dict = {}
                token = str(ls_dict.get("accessToken") or "").strip()
                phone = str(data_obj.get("phone_number") or "نامشخص")
                acc = {
                    "id": acc_id,
                    "sort_order": sort_order,
                    "license_key": key,
                    "phone_number": phone,
                    "access_token": token,
                    "local_storage": ls_dict,
                    "status": "loaded" if token else "error",
                    "status_label": "سشن فعال آماده" if token else "توکن در لایسنس یافت نشد",
                    "error": None if token else "accessToken در local_storage موجود نیست",
                    "origin": None,
                    "destination": None,
                    "distance_km": None,
                    "duration_min": None,
                    "selected_service_id": 1,
                    "services": [],
                    "price_before_rial": None,
                    "price_after_rial": None,
                    "discount_rial": 0,
                    "voucher_code": cfg["voucher_code"],
                    "voucher_applied": False,
                    "voucher_message": None,
                    "ride_id": None,
                    "demo": False,
                    "updated_at": time.strftime("%H:%M:%S"),
                }

        self.db.upsert_account(acc)
        return self._public_account(acc)

    def prepare_account(
        self, acc_id: str, voucher_code: Optional[str] = None, target_toman: Optional[int] = None
    ) -> Dict[str, Any]:
        acc = self.db.get_account(acc_id)
        if not acc:
            raise KeyError("اکانت یافت نشد")
        cfg = self.db.get_config()
        v_code = (voucher_code or cfg["voucher_code"] or "Snapp").strip()
        t_toman = int(target_toman or cfg["target_toman"] or 250000)
        tol_toman = int(cfg.get("tolerance_toman", 45000))
        is_demo = bool(acc.get("demo")) or bool(cfg.get("demo_mode"))
        token = acc.get("access_token", "")

        if not is_demo and not token:
            acc["status"] = "error"
            acc["status_label"] = "فاقد توکن معتبر"
            acc["error"] = "ابتدا لایسنس معتبر بارگذاری کنید"
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return self._public_account(acc)

        if is_demo:
            return self._prepare_demo(acc, v_code, t_toman)
        return self._prepare_live(acc, token, v_code, t_toman, tol_toman)

    def _prepare_demo(self, acc: Dict[str, Any], v_code: str, t_toman: int) -> Dict[str, Any]:
        origin, dest, dist_km = pick_bandar_abbas_pair(7.0, 12.0)
        base_toman = round((t_toman + random.randint(-28000, 28000)) / 1000) * 1000
        base_rial = base_toman * 10
        eco_plus_rial = round((base_toman * 1.28) / 1000) * 10000
        discount_rial = min(base_rial, 500000)
        final_rial = max(0, base_rial - discount_rial)
        duration_min = max(10, round(dist_km * 2.4 + random.randint(2, 6)))

        acc.update({
            "origin": origin,
            "destination": dest,
            "distance_km": dist_km,
            "duration_min": duration_min,
            "selected_service_id": 1,
            "services": [
                {
                    "id": 1,
                    "name": "اسنپ",
                    "description": "به صرفه",
                    "price_rial": final_rial,
                    "raw_price_rial": base_rial,
                },
                {
                    "id": 2,
                    "name": "اسنپ اکوپلاس",
                    "description": "ویژه",
                    "price_rial": max(0, eco_plus_rial - discount_rial),
                    "raw_price_rial": eco_plus_rial,
                },
            ],
            "price_before_rial": base_rial,
            "price_after_rial": final_rial,
            "discount_rial": discount_rial,
            "voucher_code": v_code,
            "voucher_applied": True,
            "voucher_message": f"کد تخفیف «{v_code}» با موفقیت اعمال شد ({discount_rial // 10:,} تومان تخفیف)",
            "status": "ready",
            "status_label": "آماده تایید نهایی",
            "error": None,
            "updated_at": time.strftime("%H:%M:%S"),
        })
        self.db.upsert_account(acc)
        return self._public_account(acc)

    def _prepare_live(
        self, acc: Dict[str, Any], token: str, v_code: str, t_toman: int, tol_toman: int
    ) -> Dict[str, Any]:
        target_rial = t_toman * 10
        tol_rial = tol_toman * 10
        headers = snapp_headers(token)

        best_candidate: Optional[Dict[str, Any]] = None
        best_diff = float("inf")
        last_error: Optional[str] = None

        for _ in range(8):
            origin, dest, dist_km = pick_bandar_abbas_pair(5.5, 13.5)
            price_payload = {
                "points": [
                    {"lat": str(origin["lat"]), "lng": str(origin["lng"])},
                    {"lat": str(dest["lat"]), "lng": str(dest["lng"])},
                ],
                "price_ride_recom": False,
                "options": {},
                "locale": "fa-IR",
                "os": 6,
                "version": 0,
                "categories": [1],
                "voucher_code": "",
                "flexi_step": 0,
            }
            code, p_resp = http_json(SNAPP_PRICE_URL, method="POST", headers=headers, payload=price_payload)
            if code != 200 or p_resp.get("status") != 200:
                last_error = (
                    (p_resp.get("data") or {}).get("message")
                    or p_resp.get("error")
                    or f"خطای استعلام قیمت اسنپ (HTTP {code})"
                )
                if code in (401, 403):
                    break
                continue

            services = (p_resp.get("data") or {}).get("services") or []
            eco = next((s for s in services if s.get("id") == 1), services[0] if services else None)
            if not eco:
                continue

            raw_rial = int((eco.get("price") or {}).get("final") or 0)
            diff = abs(raw_rial - target_rial)
            if diff < best_diff:
                best_diff = diff
                best_candidate = {
                    "origin": origin,
                    "destination": dest,
                    "distance_km": dist_km,
                    "raw_rial": raw_rial,
                    "services": services,
                }
            if diff <= tol_rial:
                break

        if not best_candidate:
            acc["status"] = "error"
            acc["status_label"] = "خطا در محاسبه مسیر"
            acc["error"] = last_error or "پاسخ معتبری از سرویس قیمت اسنپ دریافت نشد"
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return self._public_account(acc)

        origin = best_candidate["origin"]
        dest = best_candidate["destination"]
        raw_rial = best_candidate["raw_rial"]

        for ctx, pt in ((1, origin), (2, dest)):
            pin_code, pin_resp = http_json(
                SNAPP_PIN_URL,
                method="POST",
                headers=headers,
                payload={
                    "formatted_address": 1,
                    "lat": pt["lat"],
                    "lng": pt["lng"],
                    "service_type": 1,
                    "vehicles": 1,
                    "pickup_suggestions": 1,
                    "zoom_level": 15,
                    "context": ctx,
                    "sessionId": uuid.uuid4().hex,
                    "timeStamp": int(time.time() * 1000),
                },
                timeout=10,
            )
            if pin_code == 200 and isinstance(pin_resp.get("data"), dict):
                addr = pin_resp["data"].get("formatted_address")
                if addr:
                    pt["address"] = addr

        duration_min = max(8, round(best_candidate["distance_km"] * 2.4))
        dist_km = best_candidate["distance_km"]
        route_url = (
            f"{SNAPP_ROUTE_BASE}{origin['lng']},{origin['lat']};{dest['lng']},{dest['lat']}"
            "?geometries=polyline?no_traffic=false%27"
        )
        r_headers = dict(headers)
        r_headers["X-Smapp-Key"] = SMAPP_KEY
        r_code, r_resp = http_json(route_url, method="GET", headers=r_headers, timeout=10)
        if r_code == 200 and r_resp.get("routes"):
            r0 = r_resp["routes"][0]
            dist_km = round(float(r0.get("distance", dist_km * 1000)) / 1000.0, 2)
            duration_min = max(1, round(float(r0.get("duration", duration_min * 60)) / 60.0))

        v_payload = {
            "points": [
                {"lat": str(origin["lat"]), "lng": str(origin["lng"])},
                {"lat": str(dest["lat"]), "lng": str(dest["lng"])},
            ],
            "price_ride_recom": False,
            "options": {},
            "locale": "fa-IR",
            "os": 6,
            "version": 0,
            "categories": [1],
            "voucher_code": v_code,
            "flexi_step": 0,
        }
        v_code_http, v_resp = http_json(SNAPP_PRICE_URL, method="POST", headers=headers, payload=v_payload)

        voucher_applied = False
        voucher_msg = ""
        final_rial = raw_rial
        discount_rial = 0
        final_services = best_candidate["services"]

        if v_code_http == 200 and v_resp.get("status") == 200:
            v_data = v_resp.get("data") or {}
            final_services = v_data.get("services") or final_services
            eco_v = next((s for s in final_services if s.get("id") == 1), final_services[0] if final_services else None)
            if eco_v:
                final_rial = int((eco_v.get("price") or {}).get("final") or raw_rial)
                discount_rial = max(0, raw_rial - final_rial)
            voucher_applied = True
            voucher_msg = (
                f"کد تخفیف «{v_code}» اعمال شد ({discount_rial // 10:,} تومان تخفیف)"
                if discount_rial > 0
                else f"کد تخفیف «{v_code}» ثبت شد"
            )
        else:
            voucher_msg = (
                (v_resp.get("data") or {}).get("message")
                or v_resp.get("error")
                or f"کد تخفیف اعمال نشد (کد {v_resp.get('status') or v_code_http})"
            )

        parsed_services = []
        for s in final_services:
            info = s.get("info") or {}
            pr = s.get("price") or {}
            parsed_services.append({
                "id": s.get("id"),
                "name": info.get("name", "اسنپ"),
                "description": info.get("description", ""),
                "price_rial": int(pr.get("final") or 0),
                "raw_price_rial": int(pr.get("raw_fare") or raw_rial),
            })

        acc.update({
            "origin": origin,
            "destination": dest,
            "distance_km": dist_km,
            "duration_min": duration_min,
            "selected_service_id": parsed_services[0]["id"] if parsed_services else 1,
            "services": parsed_services,
            "price_before_rial": raw_rial,
            "price_after_rial": final_rial,
            "discount_rial": discount_rial,
            "voucher_code": v_code,
            "voucher_applied": voucher_applied,
            "voucher_message": voucher_msg,
            "status": "ready",
            "status_label": "آماده تایید نهایی",
            "error": None if voucher_applied else voucher_msg,
            "updated_at": time.strftime("%H:%M:%S"),
        })
        self.db.upsert_account(acc)
        return self._public_account(acc)

    def confirm_ride(self, acc_id: str, service_id: Optional[int] = None) -> Dict[str, Any]:
        acc = self.db.get_account(acc_id)
        if not acc:
            raise KeyError("اکانت یافت نشد")
        if not acc.get("origin") or not acc.get("destination"):
            raise ValueError("ابتدا مبدا و مقصد باید انتخاب شوند")

        cfg = self.db.get_config()
        svc_id = int(service_id or acc.get("selected_service_id") or 1)
        is_demo = bool(acc.get("demo")) or bool(cfg.get("demo_mode"))
        token = acc.get("access_token", "")
        origin = acc["origin"]
        dest = acc["destination"]
        v_code = acc.get("voucher_code") or ""

        if is_demo:
            ride_id = f"DEMO-RIDE-{random.randint(100000, 999999)}"
            acc["status"] = "confirmed"
            acc["status_label"] = f"درخواست تاکسی ثبت شد ({ride_id})"
            acc["ride_id"] = ride_id
            acc["selected_service_id"] = svc_id
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return {"ok": True, "ride_id": ride_id, "account": self._public_account(acc)}

        payload = {
            "origin_lat": origin["lat"],
            "origin_lng": origin["lng"],
            "destination_lat": dest["lat"],
            "destination_lng": dest["lng"],
            "preferences": {},
            "service_type": svc_id,
            "is_paid_by_recipient": False,
        }
        if v_code:
            payload["voucher_code"] = v_code
        code, resp = http_json(SNAPP_RIDE_REQUEST_URL, method="POST", headers=snapp_headers(token), payload=payload)
        if 200 <= code < 300 and resp.get("status", 200) == 200:
            ride_id = str((resp.get("data") or {}).get("ride_id") or f"SNAPP-{int(time.time())}")
            acc["status"] = "confirmed"
            acc["status_label"] = f"درخواست تاکسی ثبت شد ({ride_id})"
            acc["ride_id"] = ride_id
            acc["selected_service_id"] = svc_id
            acc["error"] = None
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return {"ok": True, "ride_id": ride_id, "account": self._public_account(acc)}

        msg = (resp.get("data") or {}).get("message") or resp.get("error") or f"خطا در ثبت درخواست (کد {code})"
        acc["error"] = msg
        acc["updated_at"] = time.strftime("%H:%M:%S")
        self.db.upsert_account(acc)
        return {"ok": False, "message": msg, "account": self._public_account(acc)}

    def check_active_ride(self, acc_id: str) -> Dict[str, Any]:
        acc = self.db.get_account(acc_id)
        if not acc:
            raise KeyError("اکانت یافت نشد")
        cfg = self.db.get_config()
        is_demo = bool(acc.get("demo")) or bool(cfg.get("demo_mode"))
        if is_demo:
            has_ride = bool(acc.get("ride_id")) and acc.get("status") == "confirmed"
            return {
                "ok": True,
                "active": has_ride,
                "message": "سفر فعال (دمو)" if has_ride else "سفر فعالی وجود ندارد",
                "account": self._public_account(acc),
            }

        token = acc.get("access_token", "")
        if not token:
            return {"ok": False, "message": "توکن اکانت موجود نیست", "account": self._public_account(acc)}

        code, resp = http_json(SNAPP_ACTIVE_RIDES_URL, method="GET", headers=snapp_headers(token))
        rides = ((resp.get("data") or {}).get("rides") or []) if isinstance(resp, dict) else []
        if not rides:
            if acc.get("status") == "confirmed":
                acc["status"] = "ready"
                acc["status_label"] = "سفر فعالی وجود ندارد"
                acc["ride_id"] = ""
            acc["driver_info"] = None
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return {"ok": True, "active": False, "message": "سفر فعالی روی این اکانت نیست", "account": self._public_account(acc)}

        ride = rides[0] if isinstance(rides[0], dict) else {}
        ride_id = str(ride.get("ride_id") or ride.get("human_readable_id") or acc.get("ride_id") or "")
        ride_state = ride.get("state") or ride.get("ride_state") or ""
        acc["ride_id"] = ride_id
        acc["status"] = "confirmed"

        # Try fetching driver info if available
        driver_info = None
        if ride_id:
            ec, eresp = http_json(
                SNAPP_EXTRA_INFO_TMPL.format(ride_id=urllib.parse.quote(ride_id)),
                method="GET",
                headers=snapp_headers(token, referer="https://app.snapp.taxi/in-ride"),
            )
            if 200 <= ec < 300 and isinstance(eresp, dict):
                di = (eresp.get("data") or {}).get("driver_info") or {}
                if di.get("first_name") or di.get("last_name"):
                    driver_info = {
                        "name": f"{di.get('first_name', '')} {di.get('last_name', '')}".strip(),
                        "rating": di.get("rating"),
                    }
        acc["driver_info"] = driver_info
        acc["status_label"] = (
            f"سفیر قبول کرد: {driver_info['name']}" if driver_info else f"در حال جست‌وجوی سفیر ({ride_id})"
        )
        acc["error"] = None
        acc["updated_at"] = time.strftime("%H:%M:%S")
        self.db.upsert_account(acc)
        return {
            "ok": True,
            "active": True,
            "ride_id": ride_id,
            "ride_state": ride_state,
            "driver_info": driver_info,
            "message": acc["status_label"],
            "account": self._public_account(acc),
        }

    def cancel_ride(
        self,
        acc_id: str,
        mode: str = "auto",
        reason_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        acc = self.db.get_account(acc_id)
        if not acc:
            raise KeyError("اکانت یافت نشد")
        cfg = self.db.get_config()
        is_demo = bool(acc.get("demo")) or bool(cfg.get("demo_mode"))

        if is_demo:
            acc["status"] = "cancelled"
            acc["status_label"] = "سفر لغو شد (دمو)"
            acc["ride_id"] = ""
            acc["driver_info"] = None
            acc["error"] = None
            acc["updated_at"] = time.strftime("%H:%M:%S")
            self.db.upsert_account(acc)
            return {"ok": True, "stage": mode, "message": "سفر با موفقیت لغو شد (دمو)", "account": self._public_account(acc)}

        token = acc.get("access_token", "")
        if not token:
            return {"ok": False, "message": "توکن اکانت موجود نیست", "account": self._public_account(acc)}

        ride_id = (acc.get("ride_id") or "").strip()
        if not ride_id:
            # Discover active ride directly from Snapp
            _, r_resp = http_json(SNAPP_ACTIVE_RIDES_URL, method="GET", headers=snapp_headers(token))
            rides = ((r_resp.get("data") or {}).get("rides") or []) if isinstance(r_resp, dict) else []
            if rides and isinstance(rides[0], dict):
                ride_id = str(rides[0].get("ride_id") or rides[0].get("human_readable_id") or "")

        if not ride_id:
            return {"ok": False, "message": "هیچ سفر فعالی برای لغو روی این اکانت پیدا نشد", "account": self._public_account(acc)}

        encoded_id = urllib.parse.quote(ride_id)
        attempts: List[Tuple[str, str, int, str]] = []
        if mode == "waiting":
            attempts.append(("waiting", SNAPP_CANCEL_WAITING_TMPL.format(ride_id=encoded_id), int(reason_id or 102), "https://app.snapp.taxi/waiting-visualization"))
        elif mode == "inride":
            attempts.append(("inride", SNAPP_CANCEL_INRIDE_TMPL.format(ride_id=encoded_id), int(reason_id or 202), "https://app.snapp.taxi/in-ride"))
        else:
            # auto: try before-accept first, then after-accept
            attempts.append(("waiting", SNAPP_CANCEL_WAITING_TMPL.format(ride_id=encoded_id), int(reason_id or 102), "https://app.snapp.taxi/waiting-visualization"))
            attempts.append(("inride", SNAPP_CANCEL_INRIDE_TMPL.format(ride_id=encoded_id), int(reason_id or 202), "https://app.snapp.taxi/in-ride"))

        last_msg = "خطا در لغو سفر"
        for stage, url, rid, ref in attempts:
            c_code, c_resp = http_json(
                url,
                method="PATCH",
                headers=snapp_headers(token, referer=ref),
                payload={"cancellation_reason_id": rid},
            )
            if 200 <= c_code < 300 and (not isinstance(c_resp, dict) or c_resp.get("status", 200) == 200):
                msg = (c_resp.get("data") or {}).get("message") if isinstance(c_resp, dict) else None
                stage_fa = "قبل از قبول سفیر" if stage == "waiting" else "بعد از قبول سفیر"
                acc["status"] = "cancelled"
                acc["status_label"] = f"لغو شد ({stage_fa})"
                acc["ride_id"] = ""
                acc["driver_info"] = None
                acc["error"] = None
                acc["updated_at"] = time.strftime("%H:%M:%S")
                self.db.upsert_account(acc)
                return {
                    "ok": True,
                    "stage": stage,
                    "ride_id": ride_id,
                    "message": msg or f"سفر با موفقیت لغو شد ({stage_fa})",
                    "account": self._public_account(acc),
                }
            if isinstance(c_resp, dict):
                last_msg = (c_resp.get("data") or {}).get("message") or c_resp.get("message") or c_resp.get("error") or f"کد خطا {c_code}"

        acc["error"] = last_msg
        acc["updated_at"] = time.strftime("%H:%M:%S")
        self.db.upsert_account(acc)
        return {"ok": False, "message": last_msg, "account": self._public_account(acc)}


DB = DatabaseStore(DB_PATH)
STORE = FleetStore(DB)


class FleetHandler(BaseHTTPRequestHandler):
    server_version = "BandarFleetTaxi/2.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _check_auth(self) -> bool:
        admin_pw = os.environ.get("ADMIN_PASSWORD", "").strip()
        if not admin_pw:
            return True
        auth_hdr = self.headers.get("Authorization", "")
        if auth_hdr.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8")
                _, _, pw = decoded.partition(":")
                if hmac.compare_digest(pw, admin_pw):
                    return True
            except Exception:
                pass
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="BandarFleet Taxi"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("ورود غیرمجاز: رمز عبور صحیح را وارد کنید.".encode("utf-8"))
        return False

    def _send_json(self, status: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "app": "BandarFleet Taxi", "db": DB.engine_name})
            return
        if not self._check_auth():
            return
        if parsed.path == "/api/state":
            self._send_json(HTTPStatus.OK, STORE.snapshot())
            return
        if parsed.path in ("/m", "/mobile", "/mobile.html"):
            mob_file = STATIC_DIR / "mobile.html"
            if not mob_file.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "mobile.html missing"})
                return
            body = mob_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path in ("/", "/index.html"):
            index_file = STATIC_DIR / "index.html"
            if not index_file.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html missing"})
                return
            body = index_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._check_auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"JSON نامعتبر: {exc}"})
            return

        if path == "/api/config":
            cfg = DB.update_config(body)
            self._send_json(HTTPStatus.OK, {"ok": True, "config": cfg})
            return

        if path == "/api/licenses/load":
            raw_list = body.get("licenses") or []
            if isinstance(raw_list, str):
                raw_list = [x.strip() for x in raw_list.replace(",", "\n").splitlines() if x.strip()]
            keys = [str(x).strip() for x in raw_list if str(x).strip()][:100]
            if not keys:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "حداقل یک لایسنس وارد کنید (۱ تا ۱۰۰ لایسنس)"})
                return

            cfg = DB.get_config()
            demo_mode = bool(body.get("demo_mode", cfg.get("demo_mode", False)))
            cfg_updates: Dict[str, Any] = {"demo_mode": demo_mode}
            if body.get("voucher_code"):
                cfg_updates["voucher_code"] = str(body["voucher_code"]).strip()
            if body.get("target_toman"):
                cfg_updates["target_toman"] = int(body["target_toman"])
            DB.update_config(cfg_updates)

            results: List[Dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                futs = [pool.submit(STORE.add_or_update_license, k, demo_mode) for k in keys]
                for fut in futs:
                    try:
                        results.append(fut.result())
                    except Exception as exc:
                        results.append({"error": str(exc)})

            self._send_json(HTTPStatus.OK, {"ok": True, "count": len(results), "state": STORE.snapshot()})
            return

        if path == "/api/accounts/prepare-all":
            v_code = body.get("voucher_code")
            t_toman = body.get("target_toman")
            ids = [a["id"] for a in DB.list_accounts()]
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                futs = [pool.submit(STORE.prepare_account, aid, v_code, t_toman) for aid in ids]
                for fut in futs:
                    try:
                        fut.result()
                    except Exception:
                        pass
            self._send_json(HTTPStatus.OK, {"ok": True, "state": STORE.snapshot()})
            return

        if path == "/api/accounts/clear":
            DB.clear_accounts()
            self._send_json(HTTPStatus.OK, {"ok": True, "state": STORE.snapshot()})
            return

        if path.startswith("/api/accounts/") and path.endswith("/prepare"):
            acc_id = path.split("/")[3]
            try:
                acc = STORE.prepare_account(acc_id, body.get("voucher_code"), body.get("target_toman"))
                self._send_json(HTTPStatus.OK, {"ok": True, "account": acc})
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "اکانت یافت نشد"})
            return

        if path.startswith("/api/accounts/") and path.endswith("/select-service"):
            acc_id = path.split("/")[3]
            acc = DB.get_account(acc_id)
            if not acc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "اکانت یافت نشد"})
                return
            svc_id = int(body.get("service_id", 1))
            acc["selected_service_id"] = svc_id
            svc = next((s for s in acc.get("services", []) if s.get("id") == svc_id), None)
            if svc:
                acc["price_after_rial"] = svc["price_rial"]
            DB.upsert_account(acc)
            self._send_json(HTTPStatus.OK, {"ok": True, "account": STORE._public_account(acc)})
            return

        if path.startswith("/api/accounts/") and path.endswith("/confirm-ride"):
            acc_id = path.split("/")[3]
            try:
                res = STORE.confirm_ride(acc_id, body.get("service_id"))
                self._send_json(HTTPStatus.OK, res)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "اکانت یافت نشد"})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path.startswith("/api/accounts/") and path.endswith("/cancel-ride"):
            acc_id = path.split("/")[3]
            try:
                res = STORE.cancel_ride(
                    acc_id,
                    mode=str(body.get("mode") or "auto"),
                    reason_id=body.get("reason_id"),
                )
                self._send_json(HTTPStatus.OK, res)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "اکانت یافت نشد"})
            return

        if path.startswith("/api/accounts/") and path.endswith("/check-ride"):
            acc_id = path.split("/")[3]
            try:
                res = STORE.check_active_ride(acc_id)
                self._send_json(HTTPStatus.OK, res)
            except KeyError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "اکانت یافت نشد"})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer((host, port), FleetHandler)
    print(f"BandarFleet Taxi ({DB.engine_name}) running at http://{host}:{port}/")
    is_cloud = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("PORT"))
    if os.environ.get("NO_BROWSER") != "1" and not is_cloud:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
