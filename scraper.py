"""Playwright (headless Chromium) + BeautifulSoup ile liste ve detay sayfası kazıma."""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup, NavigableString, Tag
from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

import config
from ad_parser import canonical_cities, clean_text, has_keyword, one_line, today, tr_lower

log = logging.getLogger(__name__)

GENERIC_LINK_TEXT = {
    "ilana git", "detay", "detaylar", "detaylı bilgi", "incele", "devamı", "devamını oku",
    "başvur", "hemen başvur", "tıklayınız", "tıklayın", "ilan detayı", "görüntüle", "pdf",
    "ilan metni", "indir", "oku", "daha fazla", "tümü", "tümünü gör",
}


@dataclass
class Candidate:
    site: str
    title: str
    url: str
    context: str = ""  # liste sayfasında ilanın çevresindeki metin (tarih vs. için)
    deadline: date | None = None  # liste sayfası son başvuru tarihini veriyorsa (kesin bilgi)
    cities: str = ""  # liste sayfası ili veriyorsa (kesin bilgi)
    academic: bool = False  # liste sayfası akademik personel ilanı olduğunu söylüyorsa
    source_list: str = ""  # hangi liste sayfasından geldiği (ör. İŞKUR memur / işçi)
    key: str = ""  # URL kararsızsa (her yüklemede değişiyorsa) kimlik için kullanılan anahtar

    @property
    def id(self) -> str:
        return f"{self.site}:{hashlib.sha1((self.key or self.url).encode()).hexdigest()[:16]}"


def title_key(title: str) -> str:
    return "t:" + re.sub(r"[^0-9a-zçğıöşü]+", "", tr_lower(title))


def normalize_url(url: str) -> str:
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    path = p.path.rstrip("/") or "/"
    return urlunparse((p.scheme, p.netloc.lower(), path, "", urlencode(q), ""))


def looks_pdf(url: str) -> bool:
    return bool(re.search(r"\.pdf($|\?)", url, re.I))


def pdf_to_text(data: bytes, max_pages: int = 15) -> str:
    """Metin tabanlı PDF'leri okur (OCR yok; taranmış PDF'te boş döner)."""
    if b"%PDF" not in data[:1024]:  # hata sayfası / HTML dönmüş
        return ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return clean_text("\n".join((p.extract_text() or "") for p in reader.pages[:max_pages]))
    except Exception as e:  # noqa: BLE001
        log.debug("PDF okunamadı: %s", e)
        return ""


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "header", "footer", "nav", "form"]):
        t.decompose()
    main = None
    for sel in ("main", "article", "[role=main]", "#content", ".content", ".ilan-detay", ".detail"):
        el = soup.select_one(sel)
        if el and len(el.get_text(strip=True)) > 300:
            main = el
            break
    return clean_text((main or soup).get_text("\n"))


# ---------------------------------------------------------------------------
class Browser:
    def __init__(self, timeout_ms: int = config.PAGE_TIMEOUT_MS, debug: bool = False):
        self.timeout = timeout_ms
        self.debug = debug

    def __enter__(self):
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        self.context = self.browser.new_context(
            user_agent=config.USER_AGENT,
            locale="tr-TR",
            timezone_id="Europe/Istanbul",
            ignore_https_errors=True,
            viewport={"width": 1366, "height": 900},
            accept_downloads=False,
        )
        self.context.set_default_timeout(self.timeout)

        def _block(route):
            if route.request.resource_type in ("image", "media", "font"):
                return route.abort()
            return route.continue_()

        self.context.route("**/*", _block)
        return self

    def __exit__(self, *exc):
        for closer in (self.context.close, self.browser.close, self._pw.stop):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass

    def get_html(self, url: str, wait_selector: str | None = None, scroll: bool = True,
                 debug_name: str | None = None, attempts: int = 2) -> tuple[str, str]:
        last_err = None
        for attempt in range(1, attempts + 1):
            page = self.context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except PWTimeout:
                    pass
                if wait_selector:
                    try:
                        page.wait_for_selector(wait_selector, timeout=15000)
                    except PWTimeout:
                        log.warning("Seçici bulunamadı (%s): %s", wait_selector, url)
                if scroll:  # tembel yüklenen listeler için
                    for _ in range(4):
                        page.mouse.wheel(0, 5000)
                        page.wait_for_timeout(600)
                html = page.content()
                if self.debug and debug_name:
                    os.makedirs("debug", exist_ok=True)
                    with open(f"debug/{debug_name}.html", "w", encoding="utf-8") as f:
                        f.write(html)
                    try:
                        page.screenshot(path=f"debug/{debug_name}.png", full_page=True)
                    except PWError:
                        pass
                return html, page.url
            except (PWTimeout, PWError) as e:
                last_err = e
                log.warning("Sayfa yüklenemedi (deneme %d/%d) %s: %s", attempt, attempts, url, str(e)[:200])
            finally:
                page.close()
        raise RuntimeError(f"Sayfa açılamadı: {url}: {last_err}")

    def get_bytes(self, url: str, referer: str | None = None) -> bytes:
        url = quote(url, safe=":/?&=%#+,;@~!$'()*[]")  # Türkçe karakterli dosya adları
        headers = {"Referer": referer} if referer else None
        resp = self.context.request.get(url, timeout=self.timeout, headers=headers)
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status}: {url}")
        return resp.body()

    def get_detail_with_referer(self, url: str, referer: str) -> tuple[str, bytes | None]:
        """Yalnızca site içinden tıklanınca açılan detay linkleri için: (metin, PDF baytları)."""
        data = self.get_bytes(url, referer)
        if b"%PDF" in data[:1024]:
            return pdf_to_text(data), data
        return html_to_text(data.decode("utf-8", "replace")), None

    def get_detail_text(self, url: str) -> str:
        """Detay sayfasının metni; PDF ise PDF metni; kısa sayfada ekli PDF'i de okur."""
        if looks_pdf(url):
            return pdf_to_text(self.get_bytes(url))
        try:
            html, final_url = self.get_html(url, scroll=False)
        except RuntimeError as e:
            if "download" in str(e).lower():  # link doğrudan dosya indiriyorsa
                return pdf_to_text(self.get_bytes(url))
            raise
        text = html_to_text(html)
        if len(text) < 800:
            soup = BeautifulSoup(html, "html.parser")
            for a in soup.find_all("a", href=True):
                pdf = urljoin(final_url, a["href"])
                if looks_pdf(pdf):
                    try:
                        text += "\n" + pdf_to_text(self.get_bytes(pdf))
                    except Exception as e:  # noqa: BLE001
                        log.debug("Ek PDF okunamadı %s: %s", pdf, e)
                    break
        return text


# ---------------------------------------------------------------------------
def _host_ok(url: str, domains: list[str]) -> bool:
    host = urlparse(url).netloc.lower().split(":")[0]
    return any(host == d or host.endswith("." + d) for d in domains)


def _is_meaningful(text: str) -> bool:
    t = tr_lower(text).strip(" .:»>-")
    return len(t) >= 12 and t not in GENERIC_LINK_TEXT and not re.fullmatch(r"[\d./\-\s:]+", t)


def _container_text(a: Tag) -> str:
    node = a
    for _ in range(5):
        if node.parent is None:
            break
        node = node.parent
        txt = clean_text(node.get_text("\n"))
        if 40 <= len(txt) <= 1500:
            return txt
        if len(txt) > 1500:
            break
    return ""


def harvest_links(html: str, base_url: str, site: dict) -> dict[str, Candidate]:
    soup = BeautifulSoup(html, "html.parser")
    patterns = [re.compile(p) for p in site["detail_patterns"]]
    list_urls = {normalize_url(u) for u in site["list_urls"]}
    title_rx = re.compile(site["title_regex"]) if site.get("title_regex") else None
    found: dict[str, Candidate] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = normalize_url(urljoin(base_url, href))
        if url in list_urls or not _host_ok(url, site["domains"]):
            continue
        text = one_line(a.get_text(" ") or a.get("title", ""), 400)
        by_pattern = any(p.search(url) for p in patterns)
        by_keyword = site["keyword_filter"] and has_keyword(text)
        if not (by_pattern or by_keyword):
            continue
        context = _container_text(a)
        title = text if _is_meaningful(text) else ""
        if not title:
            title = next((one_line(line, 300) for line in context.splitlines() if _is_meaningful(line)), "")
        if not title or (title_rx and not title_rx.search(tr_lower(title))):
            continue
        by_title = site.get("id_from") == "title"
        k = title_key(title) if by_title else url
        old = found.get(k)
        if old is None or (not by_title and len(title) > len(old.title)):
            found[k] = Candidate(site["key"], title, url, context or (old.context if old else ""),
                                 key=k if by_title else "")
    return found


_DMY = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2})(?!\d)")


def _parse_iskur_rows(html: str, page_url: str) -> list[tuple[str, str, date | None]]:
    """İl sayfasındaki ilan tablosu → (başlık, url, son başvuru tarihi)."""
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.select("table tr"):
        tds = tr.find_all("td")
        if len(tds) < 2:
            continue
        title = one_line(tds[1].get_text(" "), 300)
        if len(title) < 5:
            continue
        href = (tr.get("data-file-url") or "").strip()
        if not href:
            a = tr.find("a", href=True)
            href = a["href"].strip() if a else ""
        if href and not href.startswith(("javascript:", "#")):
            url = quote(urljoin(page_url, href), safe=":/?&=%#+,;@")
        else:  # dosyası olmayan ilan: il sayfasının kendisine bağla
            url = f"{page_url}&ilan={quote(title)}"
        deadline = None
        m = _DMY.search(tds[0].get_text(" "))
        if m:
            try:
                deadline = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                pass
        rows.append((title, url, deadline))
    return rows


def scrape_iskur(br: Browser, site: dict) -> list[Candidate]:
    """İŞKUR: ilanlar ancak haritadan il seçilince listelenir. Haritadaki il başına
    ilan sayısını (data-count) okur, ilanı olan her ilin sayfasını ayrı ayrı açar."""
    found: dict[str, Candidate] = {}
    city_map: dict[str, list[str]] = {}
    errors = []
    for i, base in enumerate(site["list_urls"]):
        try:
            html, _ = br.get_html(base, scroll=False, debug_name=f"{site['key']}_{i}")
        except Exception as e:  # noqa: BLE001
            errors.append(str(e)[:200])
            log.error("[%s] liste sayfası hatası %s: %s", site["key"], base, str(e)[:200])
            continue
        soup = BeautifulSoup(html, "html.parser")
        groups = soup.select("g[data-iladi]")
        if not groups:
            errors.append(f"harita bulunamadı: {base}")
            log.error("[%s] haritada il bulunamadı (site yapısı değişmiş olabilir): %s", site["key"], base)
            continue
        cities = [
            (g.get("id", ""), g["data-iladi"]) for g in groups
            if g.get("id") and (g.get("data-count") or "").strip() not in ("", "0")
        ]
        n_before = len(found)
        for cid, cname in cities:
            page_url = f"{base}?idId={quote(cid)}&il={quote(cname)}"
            try:
                rows = _parse_iskur_rows(br.get_bytes(page_url).decode("utf-8", "replace"), page_url)
                if not rows:  # tablo JS ile geliyorsa tarayıcıyla dene
                    rows = _parse_iskur_rows(br.get_html(page_url, scroll=False)[0], page_url)
            except Exception as e:  # noqa: BLE001
                errors.append(str(e)[:200])
                log.warning("[%s] %s sayfası alınamadı: %s", site["key"], cname, str(e)[:200])
                continue
            if not rows:
                log.warning("[%s] %s: haritada ilan görünüyor ama tablo boş", site["key"], cname)
            for title, url, deadline in rows:
                names = city_map.setdefault(url, [])
                if cname not in names:
                    names.append(cname)
                if url not in found:
                    found[url] = Candidate(site["key"], title, url, deadline=deadline, source_list=base)
        log.info("[%s] %s → %d ilde %d ilan", site["key"], base, len(cities), len(found) - n_before)
    for url, c in found.items():
        c.cities = ", ".join(city_map[url])
        end = f"Son başvuru tarihi: {c.deadline:%d.%m.%Y}\n" if c.deadline else ""
        kind = "Tür: Kamu işçi alımı\n" if "isci" in c.source_list else ""
        c.context = f"{end}{kind}İl: {c.cities}"
    if not found and errors:
        raise RuntimeError("; ".join(errors))
    return list(found.values())


_ILANGOV_ACADEMIC = "akademik-personel-alimlari"


def scrape_ilangov(br: Browser, site: dict) -> list[Candidate]:
    """ilan.gov.tr "Personel Alımı" listesi: sayfalı (&currentPage=N) ve JS ile dolan bir tablo.
    Her satır: kurum | ilan başlığı | ilan no | il. Akademik personel alımları (adres
    "akademik-personel-alimlari" içerir) academic=True olarak işaretlenir."""
    base = site["list_urls"][0]
    found: dict[str, Candidate] = {}
    errors = []
    pages = 1
    page = 1
    skipped = 0
    while page <= min(pages, site.get("max_pages", 30)):
        url = base if page == 1 else f"{base}&currentPage={page}"
        try:
            html, final = br.get_html(url, "igt-ad-single-list a", scroll=False,
                                      debug_name=f"{site['key']}_{page}" if page == 1 else None)
        except Exception as e:  # noqa: BLE001
            errors.append(str(e)[:200])
            log.error("[%s] liste sayfası hatası %s: %s", site["key"], url, str(e)[:200])
            page += 1
            continue
        soup = BeautifulSoup(html, "html.parser")
        if page == 1:
            pager = soup.select_one(".pagination-container")
            m = re.search(r"\d+\s*/\s*(\d+)", pager.get_text(" ")) if pager else None
            pages = int(m.group(1)) if m else 1
        rows = soup.select("igt-ad-single-list a[href]")
        if not rows:
            errors.append(f"sayfa {page}: ilan satırı bulunamadı")
        for a in rows:
            href = a["href"].strip()
            if not re.search(r"/ilan/\d{4,}", href):
                continue
            ad_url = normalize_url(urljoin(final, href))
            academic = _ILANGOV_ACADEMIC in ad_url
            skipped += academic
            cols = [one_line(d.get_text(" "), 300) for d in a.select("div.col")]
            inst = cols[0] if cols else ""
            title = cols[1] if len(cols) > 1 else one_line(a.get("title", ""), 300)
            if not title:
                continue
            cities = canonical_cities(cols[-1]) if len(cols) >= 3 else []
            if inst and tr_lower(inst)[:10] not in tr_lower(title):
                title = f"{inst} – {title}"
            found.setdefault(ad_url, Candidate(
                # Listedeki il kurumun bulunduğu ildir; ilan birden çok ili kapsayabildiği için
                # kesin bilgi sayılmaz (cities verilmez), şehirler ilan metninden çıkarılır.
                site["key"], title, ad_url, context=f"Kurum: {inst}\nİl: {', '.join(cities)}",
                academic=academic,
            ))
        page += 1
    log.info("[%s] %d sayfada %d ilan (%d personel alımı, %d akademik)",
             site["key"], pages, len(found), len(found) - skipped, skipped)
    if not found and errors:
        raise RuntimeError("; ".join(errors))
    return list(found.values())


def scrape_site_list(br: Browser, site: dict) -> list[Candidate]:
    """Sitenin tüm liste sayfalarını gezip aday ilanları toplar. Hata olursa yükseltir."""
    if site.get("mode") == "ilangov":
        return scrape_ilangov(br, site)
    if site.get("mode") == "iskur_map":
        return scrape_iskur(br, site)
    found: dict[str, Candidate] = {}
    errors = []
    for i, url in enumerate(site["list_urls"]):
        try:
            html, final_url = br.get_html(url, site.get("wait_selector"), debug_name=f"{site['key']}_{i}")
            got = harvest_links(html, final_url, site)
            log.info("[%s] %s → %d link", site["key"], url, len(got))
            for k, v in got.items():
                found.setdefault(k, v)
        except Exception as e:  # noqa: BLE001
            errors.append(str(e)[:200])
            log.error("[%s] liste sayfası hatası %s: %s", site["key"], url, str(e)[:200])
    if not found and errors:
        raise RuntimeError("; ".join(errors))
    return list(found.values())


# ---------------------------------------------------------------------------
# Resmi Gazete
# ---------------------------------------------------------------------------
_RG_SECTION_END = re.compile(r"yargı ilanları|artırma|eksiltme|ihale ilanları|^\s*[ab]\s*[-–]")


def _parse_rg_daily(html: str, base_url: str) -> tuple[list[tuple[str, str]], str | None]:
    """Günlük sayfada 'Çeşitli İlanlar' bölümündeki linkleri döndürür.
    Bölüm başlığı bir alt sayfaya link ise o adresi de döndürür."""
    soup = BeautifulSoup(html, "html.parser")
    items, section_url, in_section = [], None, False
    seen = set()
    for node in soup.body.descendants if soup.body else []:
        if isinstance(node, NavigableString):
            low = tr_lower(str(node))
            if "çeşitli ilanlar" in low:
                in_section = True
                parent_a = node.find_parent("a", href=True)
                if parent_a:
                    section_url = urljoin(base_url, parent_a["href"])
            elif in_section and _RG_SECTION_END.search(low) and len(low.strip()) < 60:
                in_section = False
            continue
        if in_section and isinstance(node, Tag) and node.name == "a" and node.get("href"):
            title = one_line(node.get_text(" "), 400)
            url = urljoin(base_url, node["href"])
            if "çeşitli ilanlar" in tr_lower(title) or len(title) < 8 or url in seen:
                continue
            seen.add(url)
            items.append((title, url))
    return items, section_url


def scrape_resmi_gazete(br: Browser) -> list[Candidate]:
    rg = config.RESMI_GAZETE
    out: dict[str, Candidate] = {}
    for back in range(config.RESMI_GAZETE_DAYS_BACK + 1):
        d = today() - timedelta(days=back)
        url = rg["daily_url"].format(y=d.year, m=d.month, d=d.day)
        try:
            html, final = br.get_html(url, scroll=False, debug_name=f"resmigazete_{d:%Y%m%d}")
            if back == 0 and "çeşitli ilanlar" not in tr_lower(html):
                html, final = br.get_html(rg["home_url"], scroll=False)
        except Exception as e:  # noqa: BLE001
            log.warning("[resmigazete] %s alınamadı: %s", d, str(e)[:200])
            continue
        items, section_url = _parse_rg_daily(html, final)
        if section_url:
            # Bölüm başlığı "main.aspx?home=...&main=<asıl sayfa>" biçiminde bir çerçeve linki;
            # ilanların kendisi (kurum adı + PDF) asıl sayfada listelenir.
            inner = parse_qs(urlparse(section_url).query).get("main")
            if inner:
                section_url = inner[0]
            section_url = re.sub(r"^http://", "https://", section_url)
            try:
                sub_html, sub_final = br.get_html(section_url, scroll=False)
                soup = BeautifulSoup(sub_html, "html.parser")
                items = []
                for a in soup.find_all("a", href=True):
                    t = one_line(a.get_text(" "), 400)
                    if len(t) >= 8 and not a["href"].startswith(("#", "javascript:", "mailto:")):
                        items.append((t, urljoin(sub_final, a["href"])))
            except Exception as e:  # noqa: BLE001
                log.warning("[resmigazete] çeşitli ilanlar alt sayfası alınamadı: %s", e)
        log.info("[resmigazete] %s → Çeşitli İlanlar: %d kayıt", d, len(items))
        for title, link in items:
            nu = normalize_url(link)
            out.setdefault(nu, Candidate("resmigazete", title, nu, context=d.strftime("%d.%m.%Y")))
    return list(out.values())
