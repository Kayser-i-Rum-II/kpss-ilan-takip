"""Proje ayarları ve takip edilen sitelerin tanımları.

Bir sitenin adresi / link yapısı değişirse sadece bu dosyayı düzenlemeniz yeterli.
`python main.py --debug --site <key>` komutu liste sayfasının HTML'ini ve ekran
görüntüsünü debug/ klasörüne kaydeder; desenleri ayarlarken kullanın.
"""
import os

from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

SEEN_FILE = os.getenv("SEEN_FILE", "seen_ads.json")

# Bir çalıştırmada site başına en fazla kaç yeni ilanın detay sayfası açılsın
# (kalanlar bir sonraki çalıştırmada işlenir; GitHub Actions süresini korur).
MAX_DETAILS_PER_SITE = int(os.getenv("MAX_DETAILS_PER_SITE", "30"))

# Bir site ilk kez tarandığında mevcut ilanlar tek tek bildirilmez; bunun yerine
# kaç ilan kaydedildiğini ve ilk N tanesini içeren tek bir özet mesajı gönderilir.
# 0 yaparsanız özet de gönderilmez.
FIRST_RUN_SUMMARY_ITEMS = int(os.getenv("FIRST_RUN_SUMMARY_ITEMS", "10"))

# Web sayfası (docs/index.html) için: daha önce yalnızca "görüldü" diye kaydedilmiş ilanların
# ayrıntısı (şehir, tarih, kurum) her çalıştırmada site başına en fazla bu kadar tamamlanır.
BACKFILL_PER_RUN = int(os.getenv("BACKFILL_PER_RUN", "40"))
PAGE_FILE = os.getenv("PAGE_FILE", "docs/index.html")

# Sayfa yükleme zaman aşımı (ms)
PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_MS", "45000"))

# Resmi Gazete: bugün + kaç gün geriye bakılsın (kaçırılan çalıştırmalar için)
RESMI_GAZETE_DAYS_BACK = int(os.getenv("RESMI_GAZETE_DAYS_BACK", "2"))

# Akademik ilanlar (öğretim üyesi / araştırma görevlisi vb.) KPSS dışı olduğu için
# varsayılan olarak elenir. Almak isterseniz .env içinde INCLUDE_ACADEMIC=1 yapın.
INCLUDE_ACADEMIC = os.getenv("INCLUDE_ACADEMIC", "0") == "1"

# seen_ads.json içinde kaç günden eski kayıtlar temizlensin
PRUNE_DAYS = int(os.getenv("PRUNE_DAYS", "365"))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# Site tanımları
#   key              : kısa kimlik (seen_ads.json'da kullanılır)
#   name             : Telegram mesajında görünen kaynak adı
#   list_urls        : aktif ilanların listelendiği sayfa(lar)
#   domains          : kabul edilen link alan adları (PDF sunucuları dahil)
#   detail_patterns  : ilan detay linklerini yakalayan regex'ler (URL üzerinde)
#   keyword_filter   : True ise başlık/metin KPSS-kamu alımı anahtar kelimesi içermeli
#   wait_selector    : (opsiyonel) dinamik içerik için beklenecek CSS seçici
#   title_regex      : (opsiyonel) başlık (tr küçük harf) bu regex'e uymuyorsa link alınmaz
#   id_from          : (opsiyonel) "title" ise ilan kimliği URL yerine başlıktan üretilir
#   referer          : (opsiyonel) detay isteği bu Referer ile yapılır
#   attach_pdf       : (opsiyonel) True ise ilan PDF'i Telegram mesajına dosya olarak eklenir
#   public_url       : (opsiyonel) mesajdaki link ilan URL'si yerine bu adrese gider
#   fetch_details    : (opsiyonel, varsayılan True) False ise detay sayfası/PDF açılmaz
# ---------------------------------------------------------------------------
SITES = [
    {
        "key": "kariyerkapisi",
        "name": "Kariyer Kapısı",
        "list_urls": ["https://kariyerkapisi.gov.tr/isealim"],
        "domains": ["kariyerkapisi.gov.tr"],
        # İlan linkleri: IlanDetay?i=<guid>
        "detail_patterns": [r"(?i)ilandetay\?i=[0-9a-f-]{8,}"],
        "keyword_filter": False,
        "wait_selector": None,
    },
    {
        "key": "ilangov",
        "name": "Basın İlan Kurumu (ilan.gov.tr)",
        # Yalnızca "Personel Alımı" listesi (ihale vb. yok). Liste sayfalıdır
        # (&currentPage=N); scraper.scrape_ilangov tüm sayfaları gezer.
        "mode": "ilangov",
        "list_urls": ["https://www.ilan.gov.tr/ilan/tum-ilanlar/personel-alimi?ats=5"],
        "max_pages": 30,
        "domains": ["ilan.gov.tr"],
        "detail_patterns": [r"(?i)/ilan/\d{4,}"],
        "keyword_filter": False,  # bu listedeki her kayıt personel alımı
        "wait_selector": None,
    },
    {
        "key": "kamuilan",
        "name": "Kamu İlan (SBB)",
        "list_urls": ["https://kamuilan.sbb.gov.tr/"],
        # Linklerdeki "kod=" değeri her sayfa yüklenişinde değişir; ilan kimliği
        # linkten değil başlıktan üretilmeli, yoksa her çalıştırmada hepsi "yeni" görünür.
        "id_from": "title",
        # İlan linki (ilanDetay.aspx?kod=...) bir PDF'tir ve yalnızca sitenin kendi sayfasından
        # tıklanınca açılır; Telegram'dan açılınca 404 verir. Bu yüzden PDF siteden gelinmiş gibi
        # (Referer ile) alınır, Telegram'a dosya olarak eklenir; mesajdaki link ana sayfaya gider.
        "referer": "https://kamuilan.sbb.gov.tr/",
        "attach_pdf": True,
        "public_url": "https://kamuilan.sbb.gov.tr/",
        "domains": ["kamuilan.sbb.gov.tr", "sbb.gov.tr"],
        "detail_patterns": [
            r"(?i)/ilan(lar)?/[^?#]*\d{3,}",
            r"(?i)ilan-?detay",
            r"(?i)[?&](id|ilanid)=\d+",
            r"(?i)\.pdf($|\?)",
        ],
        "keyword_filter": False,
        "wait_selector": None,
    },
    {
        "key": "iskur",
        "name": "İŞKUR Kamu İlanları",
        # İlanlar haritadan il seçilince (?idId=<il>&il=<İl>) tablo olarak gelir;
        # scraper.scrape_iskur ilanı olan her ili tek tek gezer.
        "mode": "iskur_map",
        # PDF'ler sitenin güvenlik duvarı tarafından otomatik indirmeye kapalı; başlık, il ve
        # son başvuru tarihi liste tablosundan alınır, PDF linki mesaja eklenir.
        "fetch_details": False,
        "list_urls": [
            "https://iskur.gov.tr/ilanlar/kamu-memur-alim-ilanlari/",
            "https://iskur.gov.tr/ilanlar/kurumdisi-kamu-isci-alim-ilanlari/",
        ],
        "domains": ["iskur.gov.tr"],
        "detail_patterns": [
            r"(?i)media\.iskur\.gov\.tr/.+\.pdf",
            r"(?i)iskur\.gov\.tr/medya/.+",
        ],
        "keyword_filter": False,  # bu iki sayfadaki her kayıt zaten kamu personel ilanı
        "wait_selector": None,
    },
    {
        "key": "yerelyonetimler",
        "name": "ÇŞİDB Yerel Yönetimler",
        "list_urls": [
            "https://yerelyonetimler.csb.gov.tr/duyurular",
            "https://yerelyonetimler.csb.gov.tr/",
        ],
        "domains": ["csb.gov.tr"],
        "detail_patterns": [
            r"(?i)(ilan|alim|alimi|personel|duyuru)[\w-]*-\d+",
            r"(?i)webdosya\.csb\.gov\.tr/.+\.pdf",
        ],
        # Menü sayfaları ("Personel Hizmetleri", "Örnek İlan Metinleri") ilan sanılmasın:
        # başlık (küçük harfe çevrilmiş) bu desene uymalı.
        "title_regex": r"al[ıi]m[ıi]? (?:düzeltme )?ilan|alınacak|alacak|istihdam edilmek",
        "keyword_filter": True,
        "wait_selector": None,
    },
]

# ---------------------------------------------------------------------------
# Bakanlıkların personel / duyuru sayfaları
# Bu sayfalarda alım ilanı dışında çok sayıda duyuru (sonuç, sözlü sınav, yer değiştirme...) bulunur:
#   - title_regex yalnızca alım ilanına benzeyen başlıkları alır,
#   - ad_parser.NEGATIVE_TITLE sonuç / sözlü sınav vb. duyuruları eler,
#   - stale_days: son başvuru tarihi bulunamayan ve sayfadaki en yeni tarihi bu kadar günden eski
#     olan duyuru "süresi geçmiş" sayılır (eski duyurular listede aylarca durur),
#   - quiet_baseline: ilk taramada Telegram'a özet mesajı gönderilmez.
# ---------------------------------------------------------------------------
# (?<![harf]) : "Halim", "talim" gibi kelimelerin içindeki "alım/alim" eşleşmesin
MINISTRY_TITLE = (r"(?<![a-zçğıöşü])al[ıi]m[ıi]?(?:n[ıa])?(?: |$)|(?<![a-zçğıöşü])alınacak|(?<![a-zçğıöşü])alacak"
                  r"|giriş sınav|sınav[ıi]? ilan|sınav[ıi]? duyurusu|personel temin|istihdam")


def _ministry(key, name, list_url, domains, patterns):
    return {
        "key": key, "name": name, "list_urls": [list_url], "domains": domains, "detail_patterns": patterns,
        "title_regex": MINISTRY_TITLE, "keyword_filter": False, "wait_selector": None,
        "quiet_baseline": True, "stale_days": 45, "default_institution": name,
    }


SITES += [
    _ministry("aile", "Aile ve Sosyal Hizmetler Bakanlığı", "https://www.aile.gov.tr/duyurular",
              ["aile.gov.tr"], [r"(?i)aile\.gov\.tr/duyurular/[^/?#]+"]),
    _ministry("csgb", "Çalışma ve Sosyal Güvenlik Bakanlığı", "https://www.csgb.gov.tr/duyurular/",
              ["csgb.gov.tr"], [r"(?i)csgb\.gov\.tr/duyurular/[^/?#]+"]),
    _ministry("csbpersonel", "Çevre, Şehircilik ve İklim Değişikliği Bakanlığı", "https://personel.csb.gov.tr/duyurular",
              ["csb.gov.tr"], [r"(?i)-duyuru-\d+"]),
    _ministry("disisleri", "Dışişleri Bakanlığı", "https://www.mfa.gov.tr/default.tr.mfa",
              ["mfa.gov.tr"], [r"(?i)mfa\.gov\.tr/[^?#]+\.tr\.mfa"]),
    _ministry("gsb", "Gençlik ve Spor Bakanlığı", "https://www.gsb.gov.tr/tr/duyurular",
              ["gsb.gov.tr"], [r"(?i)/tr/duyuru/\d+"]),
    _ministry("hmb", "Hazine ve Maliye Bakanlığı", "https://www.hmb.gov.tr/kategori/sinav-duyurulari",
              ["hmb.gov.tr"], [r"(?i)hmb\.gov\.tr/duyuru/"]),
    _ministry("icisleri", "İçişleri Bakanlığı", "https://www.icisleri.gov.tr/duyurular",
              ["icisleri.gov.tr"], [r"(?i)icisleri\.gov\.tr/[a-z0-9-]{12,}$"]),
    _ministry("ktb", "Kültür ve Turizm Bakanlığı", "https://www.ktb.gov.tr/TR-178232/sinav-duyurulari.html",
              ["ktb.gov.tr"], [r"(?i)ktb\.gov\.tr/TR-\d+/"]),
    _ministry("meb", "Millî Eğitim Bakanlığı", "https://personel.meb.gov.tr/",
              ["meb.gov.tr"], [r"(?i)meb\.gov\.tr/.+"]),
    _ministry("saglik", "Sağlık Bakanlığı", "https://yhgm.saglik.gov.tr/TR-10084/duyurular.html",
              ["saglik.gov.tr"], [r"(?i)saglik\.gov\.tr/TR-\d+/"]),
    _ministry("tarim", "Tarım ve Orman Bakanlığı", "https://www.tarimorman.gov.tr/PERGEM",
              ["tarimorman.gov.tr"], [r"(?i)/PERGEM/Duyuru/\d+"]),
    _ministry("ticaret", "Ticaret Bakanlığı", "https://personel.ticaret.gov.tr/duyurular",
              ["ticaret.gov.tr"], [r"(?i)personel\.ticaret\.gov\.tr/duyurular/[^/?#]+"]),
    _ministry("uab", "Ulaştırma ve Altyapı Bakanlığı", "https://www.uab.gov.tr/duyurular",
              ["uab.gov.tr"], [r"(?i)uab\.gov\.tr/duyurular/[^/?#]+"]),
]

# Aynı ilan birden fazla kaynakta çıkarsa hangisi kalsın (öndeki kalır). Listede olmayan
# kaynaklar (bakanlık siteleri) iskur'dan önce, diğerlerinden sonra gelir.
DEDUPE_PRIORITY = ["kariyerkapisi", "kamuilan", "ilangov", "resmigazete"]
DEDUPE_LAST = ["iskur"]


def source_rank(site_key: str) -> int:
    if site_key in DEDUPE_PRIORITY:
        return DEDUPE_PRIORITY.index(site_key)
    if site_key in DEDUPE_LAST:
        return 1000 + DEDUPE_LAST.index(site_key)
    return 500


RESMI_GAZETE = {
    "key": "resmigazete",
    "name": "Resmi Gazete",
    "daily_url": "https://www.resmigazete.gov.tr/eskiler/{y}/{m:02d}/{y}{m:02d}{d:02d}.htm",
    "home_url": "https://www.resmigazete.gov.tr/",
}
