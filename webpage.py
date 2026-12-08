"""seen_ads.json içindeki yayındaki ilanlardan tek dosyalık web sayfası (docs/index.html) üretir."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import config
from ad_parser import TZ, dedupe_key, today

HERE = os.path.dirname(os.path.abspath(__file__))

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
        if not info or rec.get("status") not in ("baseline", "notified", "duplicate", "academic"):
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
            "academic": rec.get("status") == "academic",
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


def dedupe(items: list[dict], names: dict) -> list[dict]:
    """Aynı ilan (kurum + son başvuru tarihi + eğitim düzeyi) birden fazla kaynaktan geldiyse yalnızca
    öncelikli kaynaktakiler kalır; elenenlerin kaynak adı ve linki kalan kartta "also" olarak tutulur.
    Aynı kaynağın aynı anahtarlı ilanları elenmez (aynı kurumun aynı gün biten farklı ilanları olabilir)."""
    groups, out = {}, []
    for it in items:
        key = dedupe_key(it["inst"], it["end"], it["edu"])
        if key is None:
            out.append(it)
        else:
            groups.setdefault((it["academic"], key), []).append(it)
    for group in groups.values():
        best = min(config.source_rank(i["site"]) for i in group)
        keep = [i for i in group if config.source_rank(i["site"]) == best]
        keep_site = keep[0]["site"]
        keep = [i for i in keep if i["site"] == keep_site]
        seen, also = {keep_site}, []
        for i in group:
            if i["site"] not in seen:
                seen.add(i["site"])
                also.append({"name": names.get(i["site"], i["site"]), "link": i["link"]})
        first = min((i["first"] for i in group if i["first"]), default="")
        for i in keep:
            i["also"] = also
            # ilan başka bir kaynakta daha önce görüldüyse "yeni" sayılmasın
            if first:
                i["first"] = first
        out.extend(keep)
    return out


EDU_LEVEL_KEYS = ("P3", "P93", "P94", "İlköğretim")


def is_incomplete(item: dict) -> bool:
    """Eğitim düzeyi ya da son başvuru tarihi çıkarılamamış ilan (elle incelenecek).
    Yalnızca "KPSS Şartsız" bilinip düzey (lise/önlisans/lisans) bilinmiyorsa da eksik sayılır."""
    return not any(k in item["edu"] for k in EDU_LEVEL_KEYS) or not item["end"]


def _dump(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def _write(path: str, html: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    os.replace(tmp, path)


def _read(name: str) -> str:
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def build(store, path: str) -> int:
    """Üç sayfa üretir:
      <path>                       → açılış sayfası: iki büyük buton (KPSS / Memuriyet, Akademik Alım)
      <klasör>/kpss/index.html     → Türkiye haritası + ilanlar; eksik bilgili ilanlar sağ panelde
      <klasör>/akademik/index.html → aynı düzen, akademik personel ilanları
    """
    items = dedupe(collect(store), {s["key"]: s["name"] for s in _sources()})
    for i in items:
        i["eksik"] = not i["academic"] and is_incomplete(i)
    academic = [i for i in items if i["academic"]]
    normal = [i for i in items if not i["academic"]]
    base = {"generated": datetime.now(TZ).strftime("%d.%m.%Y %H:%M"), "sources": _sources()}
    folder = os.path.dirname(path) or "."

    page = _read("page_template.html")
    assert "/*__DATA__*/null" in page and "/*__MAP__*/null" in page, "page_template.html yer tutucuları eksik"
    page = page.replace("/*__MAP__*/null", _read("turkiye_harita.json").replace("</", "<\\/"))
    for view, ads in (("kpss", normal), ("akademik", academic)):
        _write(os.path.join(folder, view, "index.html"),
               page.replace("/*__DATA__*/null", _dump({**base, "view": view, "ads": ads})))

    landing = _read("landing_template.html")
    assert "/*__DATA__*/null" in landing, "landing_template.html içinde veri yer tutucusu yok"
    _write(path, landing.replace("/*__DATA__*/null", _dump({
        "generated": base["generated"],
        "kpss": {"total": len(normal), "eksik": sum(1 for i in normal if i["eksik"])},
        "akademik": {"total": len(academic)},
    })))

    old = os.path.join(folder, "eksik", "index.html")  # eski ayrı "eksik" sayfası artık kpss sayfasının paneli
    if os.path.exists(old):
        os.remove(old)
        try:
            os.rmdir(os.path.dirname(old))
        except OSError:
            pass
    return len(items)
