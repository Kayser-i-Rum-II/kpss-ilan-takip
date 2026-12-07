"""seen_ads.json: daha önce görülen/bildirilen ilanların kaydı."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta

from ad_parser import TZ

log = logging.getLogger(__name__)


class SeenStore:
    def __init__(self, path: str):
        self.path = path
        self.data = {"version": 1, "initialized_sites": [], "ads": {}, "failures": {}}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except (OSError, json.JSONDecodeError) as e:
                log.error("seen_ads.json okunamadı, sıfırdan başlanıyor: %s", e)
        self.dirty = False

    # ---- site başlatma (ilk çalıştırma) ----
    def is_initialized(self, site: str) -> bool:
        return site in self.data["initialized_sites"]

    def mark_initialized(self, site: str):
        if site not in self.data["initialized_sites"]:
            self.data["initialized_sites"].append(site)
            self.dirty = True

    def reset_site(self, site: str):
        self.data["initialized_sites"] = [s for s in self.data["initialized_sites"] if s != site]
        self.data["ads"] = {k: v for k, v in self.data["ads"].items() if v.get("site") != site}
        self.dirty = True

    # ---- ilanlar ----
    def has(self, ad_id: str) -> bool:
        return ad_id in self.data["ads"]

    def add(self, ad_id: str, site: str, title: str, url: str, status: str, info: dict | None = None):
        now = datetime.now(TZ)
        self.data["ads"][ad_id] = {
            "site": site,
            "title": title[:200],
            "url": url,
            "status": status,
            "first_seen": now.isoformat(timespec="seconds"),
            "last_seen": now.date().isoformat(),
        }
        if info:
            self.data["ads"][ad_id]["info"] = info
        self.data["failures"].pop(ad_id, None)
        self.dirty = True

    def touch(self, ad_id: str, url: str | None = None):
        """İlan bugün de listede görüldü (web sayfası "hâlâ yayında mı" için kullanır)."""
        rec = self.data["ads"].get(ad_id)
        if rec is None:
            return
        today = datetime.now(TZ).date().isoformat()
        if rec.get("last_seen") != today:
            rec["last_seen"] = today
            if url:
                rec["url"] = url
            self.dirty = True

    def needs_info(self, ad_id: str) -> bool:
        rec = self.data["ads"].get(ad_id)
        return bool(rec) and rec.get("status") in ("baseline", "notified", "academic") and "info" not in rec

    def update(self, ad_id: str, status: str | None = None, info: dict | None = None):
        rec = self.data["ads"].get(ad_id)
        if rec is None:
            return
        if status:
            rec["status"] = status
        if info:
            rec["info"] = info
        self.dirty = True

    def fail(self, ad_id: str) -> int:
        n = self.data["failures"].get(ad_id, 0) + 1
        self.data["failures"][ad_id] = n
        self.dirty = True
        return n

    def prune(self, days: int):
        limit = datetime.now(TZ) - timedelta(days=days)
        before = len(self.data["ads"])
        keep = {}
        for k, v in self.data["ads"].items():
            try:
                if datetime.fromisoformat(v["first_seen"]) >= limit:
                    keep[k] = v
            except (KeyError, ValueError):
                keep[k] = v
        self.data["ads"] = keep
        if len(keep) != before:
            self.dirty = True
            log.info("%d eski kayıt temizlendi", before - len(keep))

    def save(self):
        if not self.dirty:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, self.path)
        self.dirty = False
