"""İlan metninden bilgi çıkarma (tarih, eğitim düzeyi, il, kurum, kadro) ve filtreler."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
NOT_SPECIFIED = "İlan detayında belirtilmemiş"


def today() -> date:
    return datetime.now(TZ).date()


def tr_lower(s: str) -> str:
    """Türkçe'ye uygun küçük harf (uzunluk korunur, böylece indeksler eşleşir)."""
    s = s.replace("İ", "i").replace("I", "ı").lower()
    # Şapkalı harfler ("İlânlar", "Resmî") aramaları kaçırmasın
    return s.replace("â", "a").replace("î", "i").replace("û", "u")


def clean_text(s: str) -> str:
    lines = []
    for line in s.splitlines():
        line = re.sub(r"[ \t ​]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def one_line(s: str, limit: int = 200) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# Tarihler
# ---------------------------------------------------------------------------
MONTHS = {
    "ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6,
    "temmuz": 7, "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12,
}
_M = "|".join(MONTHS)
_Y = r"(?:19|20)\d{2}"
DATE_RE = re.compile(
    rf"(?<!\d)(?P<sd1>\d{{1,2}})\s*[-–—]\s*(?P<sd2>\d{{1,2}})\s+(?P<sm>{_M})\s+(?P<sy>{_Y})"
    rf"|(?<!\d)(?P<d>\d{{1,2}})\s*[./-]\s*(?P<m>\d{{1,2}})\s*[./-]\s*(?P<y>{_Y})"
    rf"|(?<!\d)(?P<td>\d{{1,2}})\s+(?P<tm>{_M})\s+(?P<ty>{_Y})"
)


@dataclass
class _Tok:
    s: int
    e: int
    d1: date
    d2: date | None = None


def _mk(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def _tokens(low: str) -> list[_Tok]:
    out = []
    for m in DATE_RE.finditer(low):
        if m.group("sd1"):
            mon = MONTHS[m.group("sm")]
            a, b = _mk(m.group("sy"), mon, m.group("sd1")), _mk(m.group("sy"), mon, m.group("sd2"))
            if a and b:
                out.append(_Tok(m.start(), m.end(), a, b))
        elif m.group("d"):
            a = _mk(m.group("y"), m.group("m"), m.group("d"))
            if a:
                out.append(_Tok(m.start(), m.end(), a))
        else:
            a = _mk(m.group("ty"), MONTHS[m.group("tm")], m.group("td"))
            if a:
                out.append(_Tok(m.start(), m.end(), a))
    return out


_END_KW = re.compile(
    r"son başvuru (?:tarihi|günü)|son müracaat (?:tarihi|günü)|başvuruların? son (?:günü|tarihi)"
    r"|başvuru bitiş(?: tarihi)?|bitiş tarihi|en geç"
)
_START_KW = re.compile(r"başvuru başlangıç(?: tarihi)?|başlangıç tarihi|ilk başvuru tarihi|yayın tarihi")
_RANGE_GAP = re.compile(r"^\s*(?:-|–|—|ile|ila|/|ve)\s*$")
_RANGE_GAP_LONG = re.compile(r"^\s*(?:tarihi?nde|tarihinden)?[^\n]{0,80}?(?:başla|itibaren)[^\n]{0,60}$")


def extract_application_dates(text: str) -> tuple[date | None, date | None]:
    low = tr_lower(text or "")
    toks = _tokens(low)
    if not toks:
        return None, None
    start = end = None

    for m in _END_KW.finditer(low):
        t = next((t for t in toks if 0 <= t.s - m.end() <= 120), None)
        if t:
            end = t.d2 or t.d1
            break
    for m in _START_KW.finditer(low):
        t = next((t for t in toks if 0 <= t.s - m.end() <= 120), None)
        if t:
            start = t.d1
            break

    # "01.03.2025 - 15.03.2025 tarihleri arasında başvuru" türü aralıklar
    for i, t in enumerate(toks):
        pair = None
        if t.d2:
            pair = (t.d1, t.d2, t.s, t.e)
        elif i + 1 < len(toks):
            n = toks[i + 1]
            gap = low[t.e:n.s]
            if _RANGE_GAP.match(gap) or _RANGE_GAP_LONG.match(gap):
                pair = (t.d1, n.d2 or n.d1, t.s, n.e)
        if not pair:
            continue
        a, b, s, e = pair
        if not (0 <= (b - a).days <= 180):
            continue
        window = low[max(0, s - 250): e + 150]
        if "başvuru" in window or "müracaat" in window:
            if end is None or end == b:
                start = start or a
                end = end or b
                break
    return start, end


# "7 Aralık - 18 Aralık" / "25 Aralık - 11 Ocak": yıl yazılmamış aralık (liste başlıklarında)
_YEARLESS = re.compile(rf"(?<!\d)(\d{{1,2}})\s+({_M})\s*[-–—]\s*(\d{{1,2}})\s+({_M})(?!\s+\d{{4}})")


def extract_yearless_range(text: str) -> tuple[date | None, date | None]:
    m = _YEARLESS.search(tr_lower(text or ""))
    if not m:
        return None, None
    t = today()
    m1, m2 = MONTHS[m.group(2)], MONTHS[m.group(4)]
    y2 = t.year
    end = _mk(y2, m2, m.group(3))
    if end and (t - end).days > 180:  # bitiş çok geride kalıyorsa gelecek yıla aittir
        y2 += 1
        end = _mk(y2, m2, m.group(3))
    start = _mk(y2 - 1 if m1 > m2 else y2, m1, m.group(1))
    if not (start and end) or not (0 <= (end - start).days <= 180):
        return None, None
    return start, end


def fmt_date(d: date | None) -> str:
    return d.strftime("%d.%m.%Y") if d else NOT_SPECIFIED


def is_expired(end: date | None) -> bool:
    return end is not None and end < today()


# ---------------------------------------------------------------------------
# Eğitim / KPSS türü
# ---------------------------------------------------------------------------
_EDU_RULES = [
    ("Ortaöğretim (Lise – P94)", re.compile(r"ortaöğretim|orta öğretim|\blise\b|lise mezun|meslek lisesi|kpssp94|\bp94\b")),
    ("Önlisans (P93)", re.compile(r"ön ?lisans|kpssp93|\bp93\b")),
    ("Lisans (P3)", re.compile(r"(?<!ön)(?<!ön )(?<!yüksek)(?<!yüksek )lisans(?!üstü)|kpssp3\b|\bp3\b")),
    ("İlköğretim / Okur-yazar", re.compile(r"ilköğretim|ilkokul|ortaokul|okur ?-?yazar")),
]
_KPSS_FREE = re.compile(
    r"kpss (?:puan )?şartı aranmaz|kpss (?:puan )?şartı aranmayacak|kpss puanı aranmaz|kpss şartsız"
    r"|kpss puan şartı aranmaksızın|sınavsız|kpss puanı şartı aranmayacak|kpss şartı bulunmamaktadır"
)


def extract_education(text: str) -> str:
    low = tr_lower(text or "")
    found = [label for label, rx in _EDU_RULES if rx.search(low)]
    if _KPSS_FREE.search(low):
        found.append("KPSS Şartsız")
    return ", ".join(found) if found else NOT_SPECIFIED


# ---------------------------------------------------------------------------
# İl bilgisi
# ---------------------------------------------------------------------------
CITIES = [
    "Adana", "Adıyaman", "Afyonkarahisar", "Ağrı", "Amasya", "Ankara", "Antalya", "Artvin",
    "Aydın", "Balıkesir", "Bilecik", "Bingöl", "Bitlis", "Bolu", "Burdur", "Bursa", "Çanakkale",
    "Çankırı", "Çorum", "Denizli", "Diyarbakır", "Edirne", "Elazığ", "Erzincan", "Erzurum",
    "Eskişehir", "Gaziantep", "Giresun", "Gümüşhane", "Hakkari", "Hatay", "Isparta", "Mersin",
    "İstanbul", "İzmir", "Kars", "Kastamonu", "Kayseri", "Kırklareli", "Kırşehir", "Kocaeli",
    "Konya", "Kütahya", "Malatya", "Manisa", "Kahramanmaraş", "Mardin", "Muğla", "Muş",
    "Nevşehir", "Niğde", "Ordu", "Rize", "Sakarya", "Samsun", "Siirt", "Sinop", "Sivas",
    "Tekirdağ", "Tokat", "Trabzon", "Tunceli", "Şanlıurfa", "Uşak", "Van", "Yozgat", "Zonguldak",
    "Aksaray", "Bayburt", "Karaman", "Kırıkkale", "Batman", "Şırnak", "Bartın", "Ardahan",
    "Iğdır", "Yalova", "Karabük", "Kilis", "Osmaniye", "Düzce",
]
_ALIASES = {"Afyon": "Afyonkarahisar", "Urfa": "Şanlıurfa", "Maraş": "Kahramanmaraş", "İçel": "Mersin"}
_L = "a-zçğıöşüâîû"
_CITY_RX = [
    (canon, re.compile(rf"(?<![{_L}]){re.escape(tr_lower(name))}(?![{_L}])"))
    for name, canon in [(c, c) for c in CITIES] + list(_ALIASES.items())
]
_TR_GENELI = re.compile(r"türkiye geneli|tüm iller|81 il\b|bütün iller|türkiye'nin (?:her|tüm) il")


def extract_cities(title: str, text: str) -> str:
    lt, lx = tr_lower(title or ""), tr_lower(text or "")
    title_c, counts = [], {}
    for canon, rx in _CITY_RX:
        if rx.search(lt) and canon not in title_c:
            title_c.append(canon)
        n = len(rx.findall(lx))
        if n:
            counts[canon] = counts.get(canon, 0) + n
    distinct = set(counts) | set(title_c)
    if _TR_GENELI.search(lt + "\n" + lx) or len(distinct) >= 15:
        extra = f" ({len(distinct)} il geçiyor)" if len(distinct) >= 15 else ""
        return "🇹🇷 Türkiye geneli" + extra
    ranked = title_c + [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1]) if c not in title_c]
    if not ranked:
        return NOT_SPECIFIED
    more = f" (+{len(ranked) - 6} il)" if len(ranked) > 6 else ""
    return ", ".join(ranked[:6]) + more


NATIONWIDE = "Türkiye geneli"


def canonical_cities(text: str) -> list[str]:
    """"KONYA", "İSTANBUL / ANKARA" gibi bir metindeki illeri standart yazımıyla döndürür."""
    low = tr_lower(text or "")
    out = []
    for canon, rx in _CITY_RX:
        if rx.search(low) and canon not in out:
            out.append(canon)
    return out


def city_list(title: str, text: str) -> list[str]:
    """Web sayfasındaki şehir gruplaması için: geçen illerin tam listesi (kısaltmasız)."""
    lt, lx = tr_lower(title or ""), tr_lower(text or "")
    title_c, counts = [], {}
    for canon, rx in _CITY_RX:
        if rx.search(lt) and canon not in title_c:
            title_c.append(canon)
        n = len(rx.findall(lx))
        if n:
            counts[canon] = counts.get(canon, 0) + n
    distinct = set(counts) | set(title_c)
    if _TR_GENELI.search(lt + "\n" + lx) or len(distinct) >= 15:
        return [NATIONWIDE]
    return title_c + [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1]) if c not in title_c]


# ---------------------------------------------------------------------------
# Kurum ve kadro
# ---------------------------------------------------------------------------
_INST = (
    r"belediye başkanlığı|büyükşehir belediyesi|belediyesi|il özel idaresi|genel müdürlüğü|"
    r"bakanlığı|başkanlığı|müdürlüğü|üniversitesi|rektörlüğü|kurumu|kurulu|valiliği|kaymakamlığı|"
    r"birliği|ajansı|enstitüsü|hastanesi|komutanlığı|odası|bankası|mahkemesi|savcılığı"
)
_INST_RX = re.compile(rf"((?:[{_L}0-9.,'’&-]+ ){{0,6}}?(?:{_INST})(?: (?:{_INST}))*)")
_INST_STOP = {"t.c.", "tc", "ilan", "duyuru", "duyurusu", "ilanı", "hakkında", "-", "—", "ve", "ile"}


def extract_institution(title: str, text: str) -> str:
    for src in (title or "", (text or "")[:2500]):
        for line in src.splitlines():
            low = tr_lower(line)
            m = _INST_RX.search(low)
            if not m:
                continue
            words = line[m.start(1): m.end(1)].split()
            while words and tr_lower(words[0]) in _INST_STOP:
                words.pop(0)
            if words:
                name = " ".join(words).strip(" -—:,")
                if len(name) >= 6:
                    return name
    return NOT_SPECIFIED


POSITIONS = [
    "Zabıt Katibi", "Mübaşir", "İcra Katibi", "Büro Personeli", "Memur", "Zabıta Memuru",
    "İtfaiye Eri", "İnfaz ve Koruma Memuru", "Koruma ve Güvenlik Görevlisi", "Destek Personeli",
    "Temizlik Görevlisi", "Sürekli İşçi", "Geçici İşçi", "Sözleşmeli Personel", "Bilişim Personeli",
    "Mühendis", "Mimar", "Tekniker", "Teknisyen", "Avukat", "Hemşire", "Ebe", "Sağlık Teknikeri",
    "Veteriner Hekim", "Programcı", "Veri Hazırlama ve Kontrol İşletmeni", "Şoför", "Aşçı", "Bekçi",
    "Uzman Yardımcısı", "Müfettiş Yardımcısı", "Denetçi Yardımcısı", "Kontrolör Yardımcısı",
    "Psikolog", "Sosyal Çalışmacı", "Çocuk Gelişimcisi", "Öğretmen", "Grafiker", "İstatistikçi",
]
_POS_RX = [(p, re.compile(rf"(?<![{_L}]){re.escape(tr_lower(p))}")) for p in POSITIONS]


def extract_positions(text: str, limit: int = 8) -> str:
    low = tr_lower(text or "")
    found = [p for p, rx in _POS_RX if rx.search(low)]
    # "Memur" daha özel bir kadro bulunduysa gereksiz
    if len(found) > 1 and "Memur" in found:
        found.remove("Memur")
    return ", ".join(found[:limit]) if found else NOT_SPECIFIED


# ---------------------------------------------------------------------------
# İlgililik filtreleri
# ---------------------------------------------------------------------------
KEYWORDS = [
    "kpss", "memur", "sözleşmeli personel", "sözleşmeli", "zabıt katibi", "büro personeli",
    "işçi alım", "işçi alınacak", "sürekli işçi", "personel alım", "personel alınacak",
    "personel istihdam", "alım ilanı", "istihdam edilmek üzere", "destek personeli",
    "koruma ve güvenlik", "zabıta", "itfaiye eri", "uzman yardımcısı", "müfettiş yardımcısı",
    "bilişim personeli", "icra katibi", "mübaşir", "infaz koruma", "temizlik görevlisi",
    "açıktan atama", "ilk defa atama", "kamu işçi", "personel alacak",
]
NEGATIVE_TITLE = re.compile(
    r"sonuç|mülakat|sözlü sınav|yazılı sınav (?:yer|giriş|sonuç)|aday listesi|başarı listesi|"
    r"kesin liste|asıl ve yedek|yedek liste|tebligat|iptal|ihale|satış ilanı|satılacak|kiraya|kiralama|"
    r"görevde yükselme|unvan değişikliği|ünvan değişikliği|sınav giriş belgesi|itiraz|"
    # bakanlık duyuru sayfalarında alım ilanının ardından gelen süreç duyuruları
    r"sözlü|uygulamalı sınav|başvuru sonuç|yedek aday|hak kazanan|çağrılacak|evrak teslim|taban puan|"
    r"yer değiştirme|yer değişikliği|nakil|sınav tarih|sınav yer|alım süreci"
)
ACADEMIC = re.compile(r"öğretim üyesi|öğretim elemanı|öğretim görevlisi|araştırma görevlisi|akademik personel")


# Resmi Gazete "Çeşitli İlanlar"da başlık sadece kurum adıdır; ilan metninde aranır.
RG_RECRUIT = re.compile(
    r"personel al[ıi]|al[ıi]m[ıi]? ilan|alınacaktır|alınacak(?:tır)? personel|istihdam edilmek üzere"
    r"|sözleşmeli (?:bilişim )?personel|giriş sınavı|uzman yardımcı|müfettiş yardımcı|denetçi yardımcı"
    r"|açıktan atama|işçi al[ıi]|memur al[ıi]|öğretim (?:üyesi|elemanı|görevlisi)|araştırma görevlisi"
)


def rg_kind(text: str) -> str:
    """Resmi Gazete ilan metni: "" (personel alımı değil) / "academic" / "ok"."""
    low = tr_lower(text or "")[:8000]
    if not RG_RECRUIT.search(low):
        return ""
    if ACADEMIC.search(low) and not re.search(
        r"sözleşmeli (?:bilişim )?personel|kpss|memur al|işçi al|uzman yardımcı|müfettiş yardımcı", low
    ):
        return "academic"
    return "ok"


_INST_NOISE = re.compile(r"t\.?\s?c\.?\s|rektörlüğü|rektörlük|[^0-9a-zçğıöşü]+")
_LEVELS = ("P3", "P93", "P94", "İlköğretim")


def dedupe_key(institution: str, end_iso: str | None, education: str) -> str | None:
    """Farklı kaynaklardaki aynı ilanı eşleştirmek için anahtar: kurum + son başvuru tarihi +
    eğitim düzeyleri. Kurum ya da tarih bilinmiyorsa eşleştirme yapılmaz (None)."""
    inst = _INST_NOISE.sub("", tr_lower(institution or "") + " ")
    if not end_iso or len(inst) < 6:
        return None
    levels = ",".join(k for k in _LEVELS if k in (education or ""))
    return f"{inst}|{end_iso}|{levels}"


def newest_past_date(text: str):
    """Metindeki bugünden önceki en yeni tarih (duyurunun yayın tarihi için yaklaşık ölçü)."""
    t = today()
    past = [x for tok in _tokens(tr_lower(text or "")) for x in (tok.d1, tok.d2) if x and x <= t]
    return max(past) if past else None


def has_future_date(text: str) -> bool:
    t = today()
    return any(x and x > t for tok in _tokens(tr_lower(text or "")) for x in (tok.d1, tok.d2))


def is_academic(title: str) -> bool:
    """Başlığa göre akademik personel ilanı mı (öğretim üyesi, araştırma görevlisi...)."""
    lt = tr_lower(title or "")
    return bool(ACADEMIC.search(lt)) and not re.search(r"sözleşmeli personel|kpss|memur|işçi", lt)


def has_keyword(text: str) -> bool:
    low = tr_lower(text or "")
    return any(k in low for k in KEYWORDS)


def title_rejected(title: str, include_academic: bool) -> bool:
    lt = tr_lower(title or "")
    if NEGATIVE_TITLE.search(lt):
        return True
    if not include_academic and ACADEMIC.search(lt) and not re.search(r"sözleşmeli personel|kpss|memur|işçi", lt):
        return True
    return False


# ---------------------------------------------------------------------------
@dataclass
class AdDetails:
    institution: str = NOT_SPECIFIED
    positions: str = NOT_SPECIFIED
    start: date | None = None
    end: date | None = None
    education: str = NOT_SPECIFIED
    cities: str = NOT_SPECIFIED
    city_list: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def expired(self) -> bool:
        return is_expired(self.end)


KPSS_FREE_LABEL = "KPSS Şartsız"
_KPSS_MENTION = re.compile(r"kpss|kamu personeli? seçme")
_WORKER = re.compile(r"işçi")


def education_with_kpss(title: str, list_context: str, detail_text: str, full: str) -> str:
    """Eğitim düzeyi + KPSS şartı. İlanda açıkça "KPSS şartı aranmaz" yazmasa da şu iki durumda
    KPSS şartsız sayılır (çıkarım, kesin bilgi değil):
      - işçi alımı (başlıkta/liste bilgisinde "işçi") ve metinde KPSS hiç geçmiyor,
      - ilan metni okunabilmiş (yeterince uzun) ve içinde KPSS / Kamu Personeli Seçme Sınavı hiç geçmiyor.
    """
    edu = extract_education(full)
    if KPSS_FREE_LABEL in edu:
        return edu
    low = tr_lower(full)
    if _KPSS_MENTION.search(low):
        return edu
    worker = _WORKER.search(tr_lower(f"{title}\n{list_context}"))
    if worker or len(detail_text or "") > 1500:
        return KPSS_FREE_LABEL if edu == NOT_SPECIFIED else f"{edu}, {KPSS_FREE_LABEL}"
    return edu


def analyze(title: str, list_context: str, detail_text: str) -> AdDetails:
    body = "\n".join(x for x in (detail_text, list_context) if x)
    full = f"{title}\n{body}"
    start, end = extract_application_dates(body)
    if end is None and start is None and list_context:
        start, end = extract_application_dates(list_context)
    if end is None and start is None:
        start, end = extract_yearless_range(title)
    return AdDetails(
        institution=extract_institution(title, body),
        positions=extract_positions(full),
        start=start,
        end=end,
        education=education_with_kpss(title, list_context, detail_text, full),
        cities=extract_cities(title, body),
        city_list=city_list(title, body),
    )
