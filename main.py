"""KPSS / kamu personel alımı ilan takipçisi.

Kullanım:
  python main.py                 # normal çalıştırma (GitHub Actions bunu çağırır)
  python main.py --dry-run       # Telegram'a göndermeden mesajları ekrana yazar, kayıt tutmaz
  python main.py --site kamuilan # sadece bir siteyi çalıştır
  python main.py --debug         # liste sayfalarının HTML + ekran görüntüsünü debug/ altına kaydeder
  python main.py --test-telegram # bot ayarlarını test eden bir mesaj gönderir
  python main.py --reset-site iskur  # bir sitenin kaydını silip ilk çalıştırma moduna alır
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time

import config
from ad_parser import one_line
from ad_parser import analyze, extract_institution, has_keyword, is_expired, rg_relevant, title_rejected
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
             show_items: bool = True):
    """İlk tarama: mevcut ilanlar kaydedilir, tek tek bildirilmez; tek bir özet mesajı gider."""
    for c in cands:
        store.add(c.id, site_key, c.title, c.url, "baseline")
    store.mark_initialized(site_key)
    log.info("[%s] İLK ÇALIŞTIRMA: %d mevcut ilan kaydedildi, tek tek bildirilmedi.", site_key, len(cands))
    if config.FIRST_RUN_SUMMARY_ITEMS > 0:
        active = [c for c in cands if not is_expired(c.deadline)] if show_items else []
        active.sort(key=lambda c: (c.deadline is None, c.deadline.toordinal() if c.deadline else 0))
        notifier.send(format_first_run(name, len(cands), active[: config.FIRST_RUN_SUMMARY_ITEMS]))


def pdf_filename(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]+', " ", title)
    return one_line(name, 80).rstrip(" .…") + ".pdf"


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


def process_resmi_gazete(br: Browser, store: SeenStore, notifier: TelegramNotifier) -> int:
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
            continue
        # Başlık sadece kurum adıdır ("... Rektörlüğünden:"); personel alımı olup
        # olmadığı ancak ilan metninden anlaşılır.
        try:
            text = br.get_detail_text(c.url)
        except Exception as e:  # noqa: BLE001
            n = store.fail(c.id)
            log.warning("[%s] ilan metni alınamadı (%d. deneme) %s: %s", key, n, c.url, str(e)[:200])
            if n < 3:
                continue
            text = ""
        if title_rejected(c.title, config.INCLUDE_ACADEMIC) or not rg_relevant(
            f"{c.title}\n{text}", config.INCLUDE_ACADEMIC
        ):
            store.add(c.id, key, c.title, c.url, "irrelevant")
            continue
        institution = c.title.rstrip(": ")
        if institution.lower().endswith(("ndan", "nden")):  # "Rektörlüğünden" → "Rektörlüğü"
            institution = institution[:-4]
        details = analyze(c.title, "", text)
        if details.expired:
            store.add(c.id, key, c.title, c.url, "expired")
            continue
        details.institution = institution
        msg = format_resmi_gazete(rg_heading(c.title, text), c.url, details, c.context)
        if notifier.send(msg):
            store.add(c.id, key, c.title, c.url, "notified")
            sent += 1
    log.info("[%s] %d bildirim gönderildi", name, sent)
    return sent


def process_site(br: Browser, site: dict, store: SeenStore, notifier: TelegramNotifier) -> int:
    key = site["key"]
    cands = scrape_site_list(br, site)
    if not cands:
        log.warning("[%s] Hiç ilan linki bulunamadı — site yapısı değişmiş olabilir "
                    "(python main.py --debug --site %s ile kontrol edin).", key, key)
        return 0
    if not store.is_initialized(key):
        baseline(key, site["name"], cands, store, notifier)
        return 0

    new = [c for c in cands if not store.has(c.id)]
    log.info("[%s] %d aday, %d yeni", key, len(cands), len(new))
    sent = 0
    for c in new[: config.MAX_DETAILS_PER_SITE]:
        if title_rejected(c.title, config.INCLUDE_ACADEMIC):
            store.add(c.id, key, c.title, c.url, "irrelevant")
            continue
        if is_expired(c.deadline):
            store.add(c.id, key, c.title, c.url, "expired")
            continue
        pdf = None
        try:
            if not site.get("fetch_details", True):
                text = ""
            elif site.get("referer"):
                text, pdf = br.get_detail_with_referer(c.url, site["referer"])
            else:
                text = br.get_detail_text(c.url)
        except Exception as e:  # noqa: BLE001
            n = store.fail(c.id)
            log.warning("[%s] detay alınamadı (%d. deneme) %s: %s", key, n, c.url, str(e)[:200])
            if n < 3:
                continue  # sonraki çalıştırmada tekrar denenecek
            text = ""  # 3 denemeden sonra liste bilgisiyle bildir

        if site["keyword_filter"] and not has_keyword(f"{c.title}\n{text[:6000]}"):
            store.add(c.id, key, c.title, c.url, "irrelevant")
            continue

        details = analyze(c.title, c.context, text)
        if c.deadline:  # liste sayfasındaki tarih/il, metinden tahmin edilenden güvenilir
            if details.start and details.start > c.deadline:
                details.start = None
            details.end = c.deadline
        if c.cities:
            details.cities = c.cities
        if details.expired:
            log.info("[%s] süresi geçmiş, atlandı: %s", key, c.title[:80])
            store.add(c.id, key, c.title, c.url, "expired")
            continue

        attach = pdf if site.get("attach_pdf") else None
        msg = format_full(site["name"], c.title, site.get("public_url") or c.url, details,
                          link_label="Kaynak siteyi aç" if site.get("public_url") else None,
                          note="📎 İlan metni (PDF) bu mesajın altında." if attach else
                          ("ℹ️ İlanı sitede başlığından bulabilirsiniz." if site.get("public_url") else None))
        if notifier.send(msg):
            if attach:
                notifier.send_document(attach, pdf_filename(c.title), one_line(c.title, 200))
            store.add(c.id, key, c.title, c.url, "notified")
            sent += 1
    if len(new) > config.MAX_DETAILS_PER_SITE:
        log.info("[%s] %d ilan sonraki çalıştırmaya bırakıldı", key, len(new) - config.MAX_DETAILS_PER_SITE)
    return sent


def main():
    ap = argparse.ArgumentParser(description="KPSS kamu ilanı takipçisi")
    ap.add_argument("--dry-run", action="store_true", help="Telegram yerine ekrana yaz, kayıt tutma")
    ap.add_argument("--site", help="Sadece bu siteyi çalıştır (key)")
    ap.add_argument("--debug", action="store_true", help="Liste sayfalarını debug/ klasörüne kaydet")
    ap.add_argument("--test-telegram", action="store_true", help="Test mesajı gönder")
    ap.add_argument("--reset-site", help="Bu sitenin kayıtlarını sil (ilk çalıştırma moduna döner)")
    args = ap.parse_args()

    setup_logging()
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

    started = time.time()
    total = 0
    with Browser(debug=args.debug) as br:
        for site in config.SITES:
            if args.site and site["key"] != args.site:
                continue
            try:
                total += process_site(br, site, store, notifier)
            except Exception as e:  # noqa: BLE001 — bir site çökerse diğerlerine devam
                log.exception("[%s] site atlandı: %s", site["key"], e)
            if not args.dry_run:
                store.save()

        if not args.site or args.site == config.RESMI_GAZETE["key"]:
            try:
                total += process_resmi_gazete(br, store, notifier)
            except Exception as e:  # noqa: BLE001
                log.exception("[resmigazete] atlandı: %s", e)

    store.prune(config.PRUNE_DAYS)
    if not args.dry_run:
        store.save()
    log.info("Bitti: %d bildirim, %.0f sn", total, time.time() - started)


if __name__ == "__main__":
    main()
