"""seen_ads.json içindeki yayındaki ilanlardan tek dosyalık web sayfası (docs/index.html) üretir."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import config
from ad_parser import TZ, today

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page_template.html")

# Bitiş tarihi bilinmeyen ilan, listede en son bu kadar gün önce görüldüyse hâlâ yayında sayılır
STALE_DAYS = 3
# Resmi Gazete ilanı yalnızca yayımlandığı günün sayısında listelenir; tarihi yoksa bu kadar gün gösterilir
RG_DAYS = 21


def _sources() -> list[dict]:
    out = [{"key": s["key"], "name": s["name"], "url": s.get("public_url") or s["list_urls"][0]} for s in config.SITES]
    rg = config.RESMI_GAZETE
    out.append({"key": rg["key"], "name": rg["name"], "url": rg["home_url"]})
    return out


def collect(store) -> list[dict]:
    t = today()
    items = []
    for ad_id, rec in store.data["ads"].items():
        info = rec.get("info")
        if not info or rec.get("status") not in ("baseline", "notified"):
            continue
        end = info.get("end")
        first = (rec.get("first_seen") or "")[:10]
        if end:
            if end < t.isoformat():
                continue
        elif rec.get("site") == config.RESMI_GAZETE["key"]:
            if first and first < (t - timedelta(days=RG_DAYS)).isoformat():
                continue
        else:
            last = rec.get("last_seen") or first
            if last and last < (t - timedelta(days=STALE_DAYS)).isoformat():
                continue
        items.append({
            "id": ad_id,
            "site": rec.get("site", ""),
            "title": info.get("title") or rec.get("title", ""),
            "inst": info.get("institution") or "",
            "pos": info.get("positions") or "",
            "edu": info.get("education") or "",
            "cities": info.get("cities") or [],
            "start": info.get("start"),
            "end": end,
            "first": first,
            "link": info.get("link") or rec.get("url", ""),
        })
    return items


EDU_LEVEL_KEYS = ("P3", "P93", "P94", "İlköğretim")


def is_incomplete(item: dict) -> bool:
    """Eğitim düzeyi ya da son başvuru tarihi çıkarılamamış ilan (elle incelenecek).
    Yalnızca "KPSS Şartsız" bilinip düzey (lise/önlisans/lisans) bilinmiyorsa da eksik sayılır."""
    return not any(k in item["edu"] for k in EDU_LEVEL_KEYS) or not item["end"]


def _write(path: str, template: str, data: dict):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = template.replace("/*__DATA__*/null", payload)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    os.replace(tmp, path)


def build(store, path: str) -> int:
    """İki sayfa üretir:
      <path>                    → bilgisi tam ilanlar
      <klasör>/eksik/index.html → eğitim ya da son başvuru tarihi boş olanlar (şehre göre gruplu)
    """
    items = collect(store)
    complete = [i for i in items if not is_incomplete(i)]
    incomplete = [i for i in items if is_incomplete(i)]
    with open(TEMPLATE, encoding="utf-8") as f:
        template = f.read()
    assert "/*__DATA__*/null" in template, "page_template.html içinde veri yer tutucusu yok"
    base = {"generated": datetime.now(TZ).strftime("%d.%m.%Y %H:%M"), "sources": _sources()}
    folder = os.path.dirname(path) or "."
    _write(path, template, {
        **base, "view": "main", "ads": complete,
        "other": {"href": "eksik/index.html", "label": "Eksik bilgili ilanlar", "count": len(incomplete)},
    })
    _write(os.path.join(folder, "eksik", "index.html"), template, {
        **base, "view": "eksik", "ads": incomplete,
        "other": {"href": "../index.html", "label": "Bilgisi tam ilanlar", "count": len(complete)},
    })
    return len(items)
