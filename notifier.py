"""Telegram Bot API ile bildirim gönderme."""
from __future__ import annotations

import html
import logging
import time

import requests

from ad_parser import NOT_SPECIFIED, AdDetails, fmt_date, one_line

log = logging.getLogger(__name__)


def _e(s: str) -> str:
    return html.escape(s or "", quote=False)


def format_full(source: str, title: str, url: str, d: AdDetails,
                link_label: str | None = None, note: str | None = None) -> str:
    if d.start or d.end:
        dates = f"{fmt_date(d.start)} → <b>{fmt_date(d.end)}</b>"
    else:
        dates = NOT_SPECIFIED
    return (
        "🔔 <b>YENİ KAMU PERSONEL İLANI</b>\n\n"
        f"🌐 <b>Kaynak:</b> {_e(source)}\n"
        f"🏛 <b>Kurum:</b> {_e(one_line(d.institution, 150))}\n"
        f"📌 <b>İlan / Kadro:</b> {_e(one_line(title, 300))}\n"
        f"💼 <b>Pozisyonlar:</b> {_e(one_line(d.positions, 300))}\n"
        f"📍 <b>Şehir:</b> {_e(d.cities)}\n"
        f"🎓 <b>Eğitim / KPSS:</b> {_e(d.education)}\n"
        f"📅 <b>Başvuru:</b> {dates}\n\n"
        + (f"{note}\n" if note else "")
        + f'🔗 <a href="{html.escape(url, quote=True)}">{_e(link_label or "İlana / Başvuruya Git")}</a>'
    )


def format_first_run(source: str, total: int, items: list) -> str:
    lines = [
        "🆕 <b>KAYNAK TAKİBE ALINDI</b>\n",
        f"🌐 <b>{_e(source)}</b>",
        f"Şu an yayında olan <b>{total}</b> ilan kaydedildi. Bundan sonra yalnızca "
        "<b>yeni çıkan</b> ilanlar ayrıntılı olarak bildirilecek.",
    ]
    if items:
        lines.append("\n<b>Mevcut ilanlardan bazıları:</b>")
        for c in items:
            extra = " · ".join(
                x for x in (c.cities, f"son: {c.deadline:%d.%m.%Y}" if c.deadline else "") if x
            )
            lines.append(
                f'• <a href="{html.escape(c.url, quote=True)}">{_e(one_line(c.title, 110))}</a>'
                + (f" ({_e(extra)})" if extra else "")
            )
    return "\n".join(lines)


def format_resmi_gazete(title: str, url: str, d: AdDetails, gazette_date: str) -> str:
    if d.start or d.end:
        dates = f"{fmt_date(d.start)} → <b>{fmt_date(d.end)}</b>"
    else:
        dates = NOT_SPECIFIED
    return (
        "📰 <b>RESMİ GAZETE – PERSONEL ALIM İLANI</b>\n\n"
        f"🗓 <b>Gazete Tarihi:</b> {_e(gazette_date)}\n"
        f"🏛 <b>Kurum:</b> {_e(one_line(d.institution, 150))}\n"
        f"📌 <b>İlan:</b> {_e(one_line(title, 300))}\n"
        f"💼 <b>Pozisyonlar:</b> {_e(one_line(d.positions, 300))}\n"
        f"📍 <b>Şehir:</b> {_e(d.cities)}\n"
        f"🎓 <b>Eğitim / KPSS:</b> {_e(d.education)}\n"
        f"📅 <b>Başvuru:</b> {dates}\n\n"
        f'🔗 <a href="{html.escape(url, quote=True)}">İlan Metni (Resmi Gazete)</a>'
    )


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, dry_run: bool = False):
        self.token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        if not dry_run and not (token and chat_id):
            raise SystemExit(
                "TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID tanımlı değil (.env veya ortam değişkeni). "
                "Deneme için --dry-run kullanın."
            )

    def send_document(self, data: bytes, filename: str, caption: str = "") -> bool:
        """Dosya (ilan PDF'i) gönderir. Telegram bot sınırı 50 MB."""
        if self.dry_run:
            print(f"[dosya eki] {filename} ({len(data) // 1024} KB)")
            return True
        if len(data) > 49 * 1024 * 1024:
            log.warning("PDF çok büyük, eklenmedi: %s", filename)
            return False
        url = f"https://api.telegram.org/bot{self.token}/sendDocument"
        for attempt in range(3):
            try:
                r = requests.post(
                    url,
                    data={"chat_id": self.chat_id, "caption": caption[:1000]},
                    files={"document": (filename, data, "application/pdf")},
                    timeout=120,
                )
                if r.status_code == 200:
                    time.sleep(1.1)
                    return True
                if r.status_code == 429:
                    time.sleep(r.json().get("parameters", {}).get("retry_after", 5) + 1)
                    continue
                log.error("Telegram dosya hatası %s: %s", r.status_code, r.text[:300])
                return False
            except requests.RequestException as e:
                log.error("Telegram bağlantı hatası (dosya): %s", e)
                time.sleep(3)
        return False

    def send(self, text: str) -> bool:
        if self.dry_run:
            print("\n" + "=" * 60 + "\n" + text + "\n" + "=" * 60)
            return True
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": text[:4096],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        for attempt in range(4):
            try:
                r = requests.post(url, json=payload, timeout=20)
                if r.status_code == 200:
                    time.sleep(1.1)  # Telegram hız sınırı (~1 mesaj/sn/sohbet)
                    return True
                if r.status_code == 429:
                    wait = r.json().get("parameters", {}).get("retry_after", 5)
                    log.warning("Telegram hız sınırı, %s sn bekleniyor", wait)
                    time.sleep(wait + 1)
                    continue
                log.error("Telegram hatası %s: %s", r.status_code, r.text[:300])
                if r.status_code == 400 and "parse" in r.text.lower():
                    payload.pop("parse_mode", None)  # HTML sorunu varsa düz metin dene
                    continue
                return False
            except requests.RequestException as e:
                log.error("Telegram bağlantı hatası: %s", e)
                time.sleep(3)
        return False
