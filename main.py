"""KPSS / kamu personel alımı ilan takipçisi.

Kullanım:
  python main.py                 # normal çalıştırma (GitHub Actions bunu çağırır)
  python main.py --dry-run       # Telegram'a göndermeden mesajları ekrana yazar, kayıt tutmaz
  python main.py --site kamuilan # sadece bir siteyi çalıştır
  python main.py --debug         # liste sayfalarının HTML + ekran görüntüsünü debug/ altına kaydeder
  python main.py --test-telegram # bot ayarlarını test eden bir mesaj gönderir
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
from notifier import TelegramNotifier, format_first_run, format_full, format_resmi_gazete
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


def baseline(site_key: str, name: str, cands: list[Candidate], store: SeenStore, notifier: TelegramNotifier,
             show_items: bool = True, quiet: bool = False):
    """İlk tarama: mevcut ilanlar kaydedilir, tek tek bildirilmez; tek bir özet mesajı gider."""
    for c in cands:
        store.add(c.id, site_key, c.title, c.url, "baseline")
    store.mark_initialized(site_key)
    log.info("[%s] İLK ÇALIŞTIRMA: %d mevcut ilan kaydedildi, tek tek bildirilmedi.", site_key, len(cands))
    if config.FIRST_RUN_SUMMARY_ITEMS > 0 and not quiet:
        active = [c for c in cands if not is_expired(c.deadline)] if show_items else []
        active.sort(key=lambda c: (c.deadline is None, c.deadline.toordinal() if c.deadline else 0))
        notifier.send(format_first_run(name, len(cands), active[: config.FIRST_RUN_SUMMARY_ITEMS]))


def pdf_filename(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', " ", title)
    return one_line(name, 80).rstrip(" .…") + ".pdf"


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


def process_resmi_gazete(br: Browser, store: SeenStore, notifier: TelegramNotifier, backfill_limit: int) -> int:
    key, name = config.RESMI_GAZETE["key"], config.RESMI_GAZETE["name"]
    cands = [c for c in scrape_resmi_gazete(br) if "/ilanlar/" in c.url.lower()]
    if not cands:
        log.warning("[%s] Çeşitli İlanlar bölümünde kayıt bulunamadı.", key)
        return 0
    if not store.is_initialized(key):
        # Resmi Gazete başlıkları yalnızca kurum adıdır; özet listesi anlamlı olmaz
        baseline(key, name, cands, store, notifier, show_items=False)
        return 0
    sent = 0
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
        if status == "academic":  # akademik ilan: bildirilmez, web sayfasında ayrı tutulur
            store.add(c.id, key, c.title, c.url, "academic", ad_info(c, details, c.url, heading))
            continue
        if status != "ok":
            store.add(c.id, key, c.title, c.url, status)
            continue
        if notifier.send(format_resmi_gazete(heading, c.url, details, c.context)):
            store.add(c.id, key, c.title, c.url, "notified", ad_info(c, details, c.url, heading))
            sent += 1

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
    log.info("[%s] %d bildirim gönderildi", name, sent)
    return sent


# ---------------------------------------------------------------------------
# Diğer siteler
# ---------------------------------------------------------------------------
def evaluate(br: Browser, site: dict, c: Candidate) -> tuple[str, AdDetails | None, bytes | None]:
    """İlanın detayını okuyup değerlendirir → (durum, ayrıntı, PDF).
    Durum: ok / academic / irrelevant / expired. Detay sayfası alınamazsa istisna yükseltir."""
    if title_rejected(c.title, True):  # sonuç, iptal, ihale vb. (akademik ayrımı aşağıda)
        return "irrelevant", None, None
    if is_expired(c.deadline):
        return "expired", None, None
    text, pdf = "", None
    if site.get("fetch_details", True):
        if site.get("referer"):
            text, pdf = br.get_detail_with_referer(c.url, site["referer"])
        else:
            text = br.get_detail_text(c.url)
    return evaluate_text(site, c, text, pdf)


def evaluate_text(site: dict, c: Candidate, text: str, pdf: bytes | None = None):
    if site["keyword_filter"] and not has_keyword(f"{c.title}\n{text[:6000]}"):
        return "irrelevant", None, None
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
        return "expired", details, pdf
    if site.get("stale_days") and details.end is None:
        # Bakanlık duyuru sayfalarında eski duyurular aylarca listede kalır: son başvuru tarihi
        # bulunamadıysa ve metindeki en yeni tarih çok eskiyse (ileri tarih de yoksa) süresi geçmiş say.
        blob = f"{c.title}\n{c.context}\n{text}"
        limit = today() - timedelta(days=site["stale_days"])
        published = newest_past_date(c.title)  # başlıkta yayın tarihi varsa o belirleyicidir
        if published and published < limit:
            return "expired", details, pdf
        newest = newest_past_date(blob)
        if not published and newest and newest < limit and not has_future_date(blob):
            return "expired", details, pdf
    # Akademik ilanlar (öğretim üyesi vb.) KPSS dışıdır: bildirilmez, web sayfasında ayrı tutulur
    academic = not config.INCLUDE_ACADEMIC and (c.academic or is_academic(c.title))
    return ("academic" if academic else "ok"), details, pdf


def process_site(br: Browser, site: dict, store: SeenStore, notifier: TelegramNotifier, backfill_limit: int) -> int:
    key = site["key"]
    link_of = lambda c: site.get("public_url") or c.url  # noqa: E731
    cands = scrape_site_list(br, site)
    if not cands and site.get("title_regex"):
        # Bakanlık duyuru sayfalarında o an açık alım ilanı olmaması normaldir. Kaynak yine de
        # "takipte" sayılır ki ileride çıkan ilk ilan kaydedilip geçilmesin, bildirilsin.
        log.info("[%s] şu an alım ilanı yok", key)
        if not store.is_initialized(key):
            store.mark_initialized(key)
        return 0
    if not cands:
        log.warning("[%s] Hiç ilan linki bulunamadı — site yapısı değişmiş olabilir "
                    "(python main.py --debug --site %s ile kontrol edin).", key, key)
        return 0
    if not store.is_initialized(key):
        baseline(key, site["name"], cands, store, notifier, quiet=site.get("quiet_baseline", False))
        return 0

    for c in cands:
        store.touch(c.id, c.url)
    new = [c for c in cands if not store.has(c.id)]
    log.info("[%s] %d aday, %d yeni", key, len(cands), len(new))
    sent = 0
    for c in new[: config.MAX_DETAILS_PER_SITE]:
        try:
            status, details, pdf = evaluate(br, site, c)
        except Exception as e:  # noqa: BLE001
            n = store.fail(c.id)
            log.warning("[%s] detay alınamadı (%d. deneme) %s: %s", key, n, c.url, str(e)[:200])
            if n < 3:
                continue  # sonraki çalıştırmada tekrar denenecek
            status, details, pdf = evaluate_text(site, c, "")  # 3 denemeden sonra liste bilgisiyle bildir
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
        if dup:  # aynı ilan başka kaynaktan zaten geldi: tekrar bildirme, sayfada tek kart olarak görünür
            log.info("[%s] başka kaynakta var (%s), bildirilmedi: %s", key, dup.get("site"), c.title[:70])
            store.add(c.id, key, c.title, c.url, "duplicate", info)
            continue

        attach = pdf if site.get("attach_pdf") else None
        msg = format_full(site["name"], c.title, link_of(c), details,
                          link_label="Kaynak siteyi aç" if site.get("public_url") else None,
                          note="📎 İlan metni (PDF) bu mesajın altında." if attach else
                          ("ℹ️ İlanı sitede başlığından bulabilirsiniz." if site.get("public_url") else None))
        if notifier.send(msg):
            if attach:
                notifier.send_document(attach, pdf_filename(c.title), one_line(c.title, 200))
            store.add(c.id, key, c.title, c.url, "notified", ad_info(c, details, link_of(c)))
            sent += 1
    if len(new) > config.MAX_DETAILS_PER_SITE:
        log.info("[%s] %d ilan sonraki çalıştırmaya bırakıldı", key, len(new) - config.MAX_DETAILS_PER_SITE)

    # Web sayfası için: daha önce kaydedilmiş ama ayrıntısı olmayan ilanları tamamla (bildirim gönderilmez)
    pending = [c for c in cands if store.needs_info(c.id)]
    for c in pending[:backfill_limit]:
        try:
            status, details, _ = evaluate(br, site, c)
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
    return sent


def main():
    ap = argparse.ArgumentParser(description="KPSS kamu ilanı takipçisi")
    ap.add_argument("--dry-run", action="store_true", help="Telegram yerine ekrana yaz, kayıt tutma")
    ap.add_argument("--site", help="Sadece bu siteyi çalıştır (key)")
    ap.add_argument("--debug", action="store_true", help="Liste sayfalarını debug/ klasörüne kaydet")
    ap.add_argument("--test-telegram", action="store_true", help="Test mesajı gönder")
    ap.add_argument("--reset-site", help="Bu sitenin kayıtlarını sil (ilk çalıştırma moduna döner)")
    ap.add_argument("--backfill", action="store_true", help="Kayıtlı tüm ilanların ayrıntısını tek seferde tamamla")
    ap.add_argument("--build-page", action="store_true", help="Sadece web sayfasını yeniden üret")
    args = ap.parse_args()

    setup_logging()
    if args.build_page:
        n = webpage.build(SeenStore(config.SEEN_FILE), config.PAGE_FILE)
        print(f"{config.PAGE_FILE} üretildi: {n} ilan")
        return

    notifier = TelegramNotifier(config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID, args.dry_run)
    if args.test_telegram:
        ok = notifier.send("✅ KPSS ilan takip botu çalışıyor. Yeni ilanlar bu sohbete gönderilecek.")
        print("Gönderildi" if ok else "Gönderilemedi, logs/kpss.log dosyasına bakın")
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
                total += process_site(br, site, store, notifier, backfill_limit)
            except Exception as e:  # noqa: BLE001 — bir site çökerse diğerlerine devam
                log.exception("[%s] site atlandı: %s", site["key"], e)
            if not args.dry_run:
                store.save()

        if not args.site or args.site == config.RESMI_GAZETE["key"]:
            try:
                total += process_resmi_gazete(br, store, notifier, backfill_limit)
            except Exception as e:  # noqa: BLE001
                log.exception("[resmigazete] atlandı: %s", e)

    store.prune(config.PRUNE_DAYS)
    if not args.dry_run:
        store.save()
        try:
            n = webpage.build(store, config.PAGE_FILE)
            log.info("Web sayfası güncellendi: %s (%d ilan)", config.PAGE_FILE, n)
        except Exception as e:  # noqa: BLE001 — sayfa üretilemese de bildirimler etkilenmesin
            log.exception("Web sayfası üretilemedi: %s", e)
    log.info("Bitti: %d bildirim, %.0f sn", total, time.time() - started)


if __name__ == "__main__":
    main()
