"""KPSS / kamu personel alımı ilan takipçisi.

Yeni ilanlar kaydedilir ve web sayfasında (docs/) gösterilir; dışarıya bildirim gönderilmez.

Kullanım:
  python main.py                 # normal çalıştırma (calistir.bat bunu çağırır)
  python main.py --dry-run       # yeni ilanları yalnızca log'a yazar, kayıt tutmaz, sayfa üretmez
  python main.py --site kamuilan # sadece bir siteyi çalıştır
  python main.py --debug         # liste sayfalarının HTML + ekran görüntüsünü debug/ altına kaydeder
  python main.py --reset-site iskur  # bir sitenin kaydını silip ilk çalıştırma moduna alır
  python main.py --backfill      # kayıtlı tüm ilanların ayrıntısını (web sayfası için) tek seferde tamamlar
  python main.py --build-page    # siteleri taramadan sadece docs/index.html sayfasını yeniden üretir
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time

import config
import webpage
from datetime import timedelta

from ad_parser import (NOT_SPECIFIED, AdDetails, analyze, dedupe_key, has_future_date, has_keyword, is_academic,
                       is_expired, newest_past_date, one_line, rg_kind, title_rejected, today)
from scraper import Browser, Candidate, scrape_resmi_gazete, scrape_site_list
from storage import SeenStore

log = logging.getLogger("kpss")


def setup_logging():
    for stream in (sys.stdout, sys.stderr):  # Windows konsolunda Türkçe/→ karakterleri
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    os.makedirs("logs", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("logs/kpss.log", encoding="utf-8")],
    )


def baseline(site_key: str, cands: list[Candidate], store: SeenStore):
    """İlk tarama: o an yayında olan ilanlar "baseline" olarak kaydedilir (yeni sayılmaz);
    ayrıntıları sonraki çalıştırmalarda kademeli tamamlanır."""
    for c in cands:
        store.add(c.id, site_key, c.title, c.url, "baseline")
    store.mark_initialized(site_key)
    log.info("[%s] İLK ÇALIŞTIRMA: %d mevcut ilan kaydedildi.", site_key, len(cands))


# Kayıt durumları (seen_ads.json): "notified" = tarama sırasında yeni bulunan ilan (adı eski
# Telegram dönemindendir, kayıtlarla uyum için korunur), "baseline" = kaynağın ilk taramasında
# zaten yayında olan ilan, "duplicate" = başka kaynakta daha önce kaydedilmiş aynı ilan,
# "academic", "irrelevant", "expired".
NEW = "notified"


def find_duplicate(store: SeenStore, site_key: str, dkey: str | None) -> dict | None:
    """Aynı ilan başka bir kaynaktan daha önce kaydedilmiş mi? (kurum + son tarih + eğitim düzeyi)"""
    if not dkey:
        return None
    for rec in store.data["ads"].values():
        info = rec.get("info")
        if (info and rec.get("site") != site_key and rec.get("status") in ("notified", "baseline", "duplicate")
                and dedupe_key(info.get("institution"), info.get("end"), info.get("education")) == dkey):
            return rec
    return None


def _clean(value: str) -> str:
    return "" if not value or value == NOT_SPECIFIED else value


def ad_info(c: Candidate, d: AdDetails, link: str, title: str | None = None) -> dict:
    """Web sayfasında gösterilecek ayrıntılar (seen_ads.json içine yazılır)."""
    cities = [x.strip() for x in c.cities.split(",") if x.strip()] if c.cities else list(d.city_list)
    return {
        "title": one_line(re.sub(r"(?i)\s*duyuru detayı için tıklayın\W*$", "", title or c.title), 300),
        "institution": _clean(one_line(d.institution, 150)),
        "positions": _clean(d.positions),
        "education": _clean(d.education),
        "cities": cities,
        "start": d.start.isoformat() if d.start else None,
        "end": d.end.isoformat() if d.end else None,
        "link": link,
    }


# ---------------------------------------------------------------------------
# Resmi Gazete
# ---------------------------------------------------------------------------
def rg_heading(title: str, text: str) -> str:
    """İlan metninde kurum satırından sonraki büyük harfli başlık ("... GİRİŞ SINAVI İLANI")."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lines[:15]):
        if ln.rstrip().endswith(":"):
            head = []
            for nxt in lines[i + 1: i + 4]:
                if nxt.upper() == nxt and any(ch.isalpha() for ch in nxt) and len(nxt) < 120:
                    head.append(nxt)
                else:
                    break
            if head:
                return " ".join(head)
            break
    return title.rstrip(": ")


def evaluate_rg(br: Browser, c: Candidate) -> tuple[str, AdDetails | None, str]:
    """Resmi Gazete ilanını okuyup değerlendirir → (durum, ayrıntı, başlık).
    Başlık sadece kurum adıdır ("... Rektörlüğünden:"); personel alımı olup olmadığı
    ancak ilan metninden anlaşılır. Metin alınamazsa istisna yükseltir."""
    text = br.get_detail_text(c.url)
    kind = rg_kind(f"{c.title}\n{text}")
    if kind == "academic" and config.INCLUDE_ACADEMIC:
        kind = "ok"
    if title_rejected(c.title, True) or not kind:
        return "irrelevant", None, ""
    institution = c.title.rstrip(": ")
    if institution.lower().endswith(("ndan", "nden")):  # "Rektörlüğünden" → "Rektörlüğü"
        institution = institution[:-4]
    details = analyze(c.title, "", text)
    details.institution = institution
    return ("expired" if details.expired else kind), details, rg_heading(c.title, text)


def process_resmi_gazete(br: Browser, store: SeenStore, backfill_limit: int) -> int:
    key = config.RESMI_GAZETE["key"]
    cands = [c for c in scrape_resmi_gazete(br) if "/ilanlar/" in c.url.lower()]
    if not cands:
        log.warning("[%s] Çeşitli İlanlar bölümünde kayıt bulunamadı.", key)
        return 0
    if not store.is_initialized(key):
        baseline(key, cands, store)
        return 0
    found = 0
    for c in cands:
        if store.has(c.id):
            store.touch(c.id)
            continue
        try:
            status, details, heading = evaluate_rg(br, c)
        except Exception as e:  # noqa: BLE001
            n = store.fail(c.id)
            log.warning("[%s] ilan metni alınamadı (%d. deneme) %s: %s", key, n, c.url, str(e)[:200])
            if n >= 3:
                store.add(c.id, key, c.title, c.url, "irrelevant")
            continue
        if status == "academic":  # akademik ilan: web sayfasında ayrı tutulur
            store.add(c.id, key, c.title, c.url, "academic", ad_info(c, details, c.url, heading))
            continue
        if status != "ok":
            store.add(c.id, key, c.title, c.url, status)
            continue
        log.info("[%s] yeni ilan: %s", key, heading[:90])
        store.add(c.id, key, c.title, c.url, NEW, ad_info(c, details, c.url, heading))
        found += 1

    # Web sayfası için: daha önce kaydedilmiş ama ayrıntısı olmayan ilanları tamamla
    done = 0
    for c in cands:
        if done >= backfill_limit or not store.needs_info(c.id):
            continue
        done += 1
        try:
            status, details, heading = evaluate_rg(br, c)
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] ayrıntı tamamlanamadı %s: %s", key, c.url, str(e)[:150])
            continue
        if status in ("ok", "academic"):
            store.update(c.id, status="academic" if status == "academic" else None,
                         info=ad_info(c, details, c.url, heading))
        else:
            store.update(c.id, status=status)
    log.info("[%s] %d yeni ilan", key, found)
    return found


# ---------------------------------------------------------------------------
# Diğer siteler
# ---------------------------------------------------------------------------
def evaluate(br: Browser, site: dict, c: Candidate) -> tuple[str, AdDetails | None]:
    """İlanın detayını okuyup değerlendirir → (durum, ayrıntı).
    Durum: ok / academic / irrelevant / expired. Detay sayfası alınamazsa istisna yükseltir."""
    if title_rejected(c.title, True):  # sonuç, iptal, ihale vb. (akademik ayrımı aşağıda)
        return "irrelevant", None
    if is_expired(c.deadline):
        return "expired", None
    text = ""
    if site.get("fetch_details", True):
        if site.get("referer"):
            text, _ = br.get_detail_with_referer(c.url, site["referer"])
        else:
            text = br.get_detail_text(c.url)
    return evaluate_text(site, c, text)


def evaluate_text(site: dict, c: Candidate, text: str) -> tuple[str, AdDetails | None]:
    if site["keyword_filter"] and not has_keyword(f"{c.title}\n{text[:6000]}"):
        return "irrelevant", None
    details = analyze(c.title, c.context, text)
    if c.deadline:  # liste sayfasındaki tarih/il, metinden tahmin edilenden güvenilir
        if details.start and details.start > c.deadline:
            details.start = None
        details.end = c.deadline
    if c.cities:
        details.cities = c.cities
    if details.institution == NOT_SPECIFIED and site.get("default_institution"):
        details.institution = site["default_institution"]
    if details.expired:
        return "expired", details
    if site.get("stale_days") and details.end is None:
        # Bakanlık duyuru sayfalarında eski duyurular aylarca listede kalır: son başvuru tarihi
        # bulunamadıysa ve metindeki en yeni tarih çok eskiyse (ileri tarih de yoksa) süresi geçmiş say.
        blob = f"{c.title}\n{c.context}\n{text}"
        limit = today() - timedelta(days=site["stale_days"])
        published = newest_past_date(c.title)  # başlıkta yayın tarihi varsa o belirleyicidir
        if published and published < limit:
            return "expired", details
        newest = newest_past_date(blob)
        if not published and newest and newest < limit and not has_future_date(blob):
            return "expired", details
    # Akademik ilanlar (öğretim üyesi vb.) KPSS dışıdır: web sayfasında ayrı tutulur
    academic = not config.INCLUDE_ACADEMIC and (c.academic or is_academic(c.title))
    return ("academic" if academic else "ok"), details


def process_site(br: Browser, site: dict, store: SeenStore, backfill_limit: int) -> int:
    key = site["key"]
    link_of = lambda c: site.get("public_url") or c.url  # noqa: E731
    cands = scrape_site_list(br, site)
    if not cands and site.get("title_regex"):
        # Bakanlık duyuru sayfalarında o an açık alım ilanı olmaması normaldir. Kaynak yine de
        # "takipte" sayılır ki ileride çıkan ilk ilan "baseline" değil yeni ilan olarak kaydedilsin.
        log.info("[%s] şu an alım ilanı yok", key)
        if not store.is_initialized(key):
            store.mark_initialized(key)
        return 0
    if not cands:
        log.warning("[%s] Hiç ilan linki bulunamadı — site yapısı değişmiş olabilir "
                    "(python main.py --debug --site %s ile kontrol edin).", key, key)
        return 0
    if not store.is_initialized(key):
        baseline(key, cands, store)
        return 0

    for c in cands:
        store.touch(c.id, c.url)
    new = [c for c in cands if not store.has(c.id)]
    log.info("[%s] %d aday, %d yeni", key, len(cands), len(new))
    found = 0
    for c in new[: config.MAX_DETAILS_PER_SITE]:
        try:
            status, details = evaluate(br, site, c)
        except Exception as e:  # noqa: BLE001
            n = store.fail(c.id)
            log.warning("[%s] detay alınamadı (%d. deneme) %s: %s", key, n, c.url, str(e)[:200])
            if n < 3:
                continue  # sonraki çalıştırmada tekrar denenecek
            status, details = evaluate_text(site, c, "")  # 3 denemeden sonra liste bilgisiyle kaydet
        if status == "academic":
            store.add(c.id, key, c.title, c.url, "academic", ad_info(c, details, link_of(c)))
            continue
        if status != "ok":
            if status == "expired":
                log.info("[%s] süresi geçmiş, atlandı: %s", key, c.title[:80])
            store.add(c.id, key, c.title, c.url, status)
            continue

        info = ad_info(c, details, link_of(c))
        dup = find_duplicate(store, key, dedupe_key(info["institution"], info["end"], info["education"]))
        if dup:  # aynı ilan başka kaynaktan zaten geldi: sayfada tek kart olarak görünür
            log.info("[%s] başka kaynakta var (%s): %s", key, dup.get("site"), c.title[:70])
            store.add(c.id, key, c.title, c.url, "duplicate", info)
            continue

        log.info("[%s] yeni ilan: %s", key, c.title[:90])
        store.add(c.id, key, c.title, c.url, NEW, info)
        found += 1
    if len(new) > config.MAX_DETAILS_PER_SITE:
        log.info("[%s] %d ilan sonraki çalıştırmaya bırakıldı", key, len(new) - config.MAX_DETAILS_PER_SITE)

    # Web sayfası için: daha önce kaydedilmiş ama ayrıntısı olmayan ilanları tamamla
    pending = [c for c in cands if store.needs_info(c.id)]
    for c in pending[:backfill_limit]:
        try:
            status, details = evaluate(br, site, c)
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] ayrıntı tamamlanamadı %s: %s", key, c.url[:80], str(e)[:150])
            continue
        if status in ("ok", "academic"):
            store.update(c.id, status="academic" if status == "academic" else None,
                         info=ad_info(c, details, link_of(c)))
        else:
            store.update(c.id, status=status)
    if pending:
        log.info("[%s] %d ilanın ayrıntısı tamamlandı, %d kaldı", key,
                 min(len(pending), backfill_limit), max(0, len(pending) - backfill_limit))
    return found


def main():
    ap = argparse.ArgumentParser(description="KPSS kamu ilanı takipçisi")
    ap.add_argument("--dry-run", action="store_true", help="Yeni ilanları yalnızca log'a yaz, kayıt tutma")
    ap.add_argument("--site", help="Sadece bu siteyi çalıştır (key)")
    ap.add_argument("--debug", action="store_true", help="Liste sayfalarını debug/ klasörüne kaydet")
    ap.add_argument("--reset-site", help="Bu sitenin kayıtlarını sil (ilk çalıştırma moduna döner)")
    ap.add_argument("--backfill", action="store_true", help="Kayıtlı tüm ilanların ayrıntısını tek seferde tamamla")
    ap.add_argument("--build-page", action="store_true", help="Sadece web sayfasını yeniden üret")
    args = ap.parse_args()

    setup_logging()
    if args.build_page:
        n = webpage.build(SeenStore(config.SEEN_FILE), config.PAGE_FILE)
        print(f"{config.PAGE_FILE} üretildi: {n} ilan")
        return

    store = SeenStore(config.SEEN_FILE)
    if args.reset_site:
        store.reset_site(args.reset_site)
        store.save()
        print(f"{args.reset_site} sıfırlandı.")
        return

    backfill_limit = 0 if args.dry_run else (10**6 if args.backfill else config.BACKFILL_PER_RUN)
    started = time.time()
    total = 0
    with Browser(debug=args.debug) as br:
        for site in config.SITES:
            if args.site and site["key"] != args.site:
                continue
            try:
                total += process_site(br, site, store, backfill_limit)
            except Exception as e:  # noqa: BLE001 — bir site çökerse diğerlerine devam
                log.exception("[%s] site atlandı: %s", site["key"], e)
            if not args.dry_run:
                store.save()

        if not args.site or args.site == config.RESMI_GAZETE["key"]:
            try:
                total += process_resmi_gazete(br, store, backfill_limit)
            except Exception as e:  # noqa: BLE001
                log.exception("[resmigazete] atlandı: %s", e)

    store.prune(config.PRUNE_DAYS)
    if not args.dry_run:
        store.save()
        try:
            n = webpage.build(store, config.PAGE_FILE)
            log.info("Web sayfası güncellendi: %s (%d ilan)", config.PAGE_FILE, n)
        except Exception as e:  # noqa: BLE001 — sayfa üretilemese de kayıtlar korunur
            log.exception("Web sayfası üretilemedi: %s", e)
    log.info("Bitti: %d yeni ilan, %.0f sn", total, time.time() - started)


if __name__ == "__main__":
    main()
