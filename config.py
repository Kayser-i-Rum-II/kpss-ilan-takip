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

RESMI_GAZETE = {
    "key": "resmigazete",
    "name": "Resmi Gazete",
    "daily_url": "https://www.resmigazete.gov.tr/eskiler/{y}/{m:02d}/{y}{m:02d}{d:02d}.htm",
    "home_url": "https://www.resmigazete.gov.tr/",
}
