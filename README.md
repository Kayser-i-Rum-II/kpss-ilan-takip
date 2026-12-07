# KPSS Kamu İlanı Takip Botu

6 resmi kaynaktaki aktif kamu personel alımı ilanlarını tarar, yeni ilanları Telegram'a bildirir.

| Kaynak | Ne yapılıyor |
|---|---|
| Kariyer Kapısı | Tüm aktif ilanlar + detay analizi |
| ilan.gov.tr | Personel alım ilanları, anahtar kelime filtresi + detay |
| kamuilan.sbb.gov.tr | Tüm aktif ilanlar + detay analizi |
| İŞKUR | Kamu memur + kurum dışı kamu işçi ilanları (PDF dahil) |
| Resmi Gazete | Günlük "Çeşitli İlanlar" → sadece başlık, kurum, link |
| Yerel Yönetimler (ÇŞİDB) | Belediye/mahalli idare duyuruları, anahtar kelime filtresi |

## Dosyalar
- `main.py` – akış (ilk çalıştırma, yeni ilan tespiti, bildirim)
- `scraper.py` – Playwright + BeautifulSoup kazıma, PDF metni okuma
- `ad_parser.py` – tarih, eğitim (P94/P93/P3/KPSS şartsız), il, kurum, kadro çıkarımı
- `notifier.py` – Telegram mesajları
- `storage.py` – `seen_ads.json`
- `config.py` – site adresleri ve link desenleri (**site yapısı değişirse burayı düzenleyin**)

## Kurulum (yerel)
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env        # token ve chat id'yi yazın
python main.py --test-telegram
python main.py              # ilk çalıştırma: sadece kaydeder
```

## Faydalı komutlar
- `python main.py --dry-run` → mesajları ekrana basar, kayıt tutmaz
- `python main.py --debug --site kamuilan` → liste sayfasının HTML'i ve ekran görüntüsü `debug/` klasörüne
- `python main.py --reset-site iskur` → siteyi ilk çalıştırma moduna döndürür

## Bilinmesi gerekenler
- Link desenleri genel tutuldu; bir site logda sürekli "Hiç ilan linki bulunamadı" diyorsa
  `--debug` ile sayfayı inceleyip `config.py` içindeki `list_urls` / `detail_patterns` değerini güncelleyin.
  Özellikle **ilan.gov.tr kategori adresini** tarayıcıda açıp kontrol edin.
- Bazı kamu siteleri yurt dışı IP'lerini engelleyebilir. GitHub Actions sunucuları yurt dışında olduğu için
  bir site Actions'ta sürekli hata verip bilgisayarınızda çalışıyorsa, o siteyi kendi bilgisayarınızda
  (cron / Görev Zamanlayıcı) veya self-hosted runner ile çalıştırın.
- Bitiş tarihi bulunamayan ilanlar elenmez, "İlan detayında belirtilmemiş" yazılır.
- Şehir tespiti metindeki il adlarına dayanır; kurum adresindeki il de listeye girebilir.
- **İlk çalıştırma:** bir kaynak ilk kez tarandığında mevcut ilanlar tek tek bildirilmez; kaynak başına tek bir
  "Kaynak takibe alındı" özet mesajı gelir (`FIRST_RUN_SUMMARY_ITEMS`, 0 = kapalı). Sonraki çalıştırmalarda
  yalnızca yeni çıkan ilanlar bildirilir.
- **İŞKUR:** ilanlar haritadan il seçilince listelendiği için program ilanı olan her ilin sayfasını ayrı ayrı açar
  (~2 dk sürer). PDF'ler otomatik indirmeye kapalı; il ve son başvuru tarihi liste tablosundan alınır.
- **Kamu İlan (SBB):** linklerdeki `kod=` her yüklemede değiştiği için ilan kimliği başlıktan üretilir (`id_from`).
- **Resmi Gazete:** başlıklar yalnızca kurum adı olduğundan her ilanın PDF metni okunup personel alımı olanlar seçilir.

## Web sayfası (tüm ilanlar, kaynak ve şehre göre)
Program her çalıştığında `docs/index.html` dosyasını yeniden üretir: yayındaki tüm ilanlar; kaynağa veya şehre
göre gruplama, şehir/kaynak/eğitim filtresi, arama ve son başvuru tarihine göre sıralama.

- **Bilgisayarda:** `docs/index.html` dosyasına çift tıklayın (internet gerekmez, tek dosya).
- **Her yerden (telefon dahil):** GitHub'da *Settings → Pages → Deploy from a branch → `main` / `/docs`* seçin;
  sayfa `https://<kullanıcı>.github.io/<repo>/` adresinde yayınlanır ve her Actions çalışmasında güncellenir.
- `python main.py --build-page` siteleri taramadan sadece sayfayı yeniden üretir.
- `python main.py --backfill` kayıtlı ilanların eksik ayrıntılarını (şehir, tarih, kurum) tek seferde tamamlar;
  normal çalışmada bu, site başına `BACKFILL_PER_RUN` (40) ilanla sınırlıdır.
- Sayfanın tasarımı `page_template.html`, veri hazırlığı `webpage.py` içindedir.
- **Eksik bilgili ilanlar ayrı tutulur:** eğitim düzeyi ya da son başvuru tarihi çıkarılamayan ilanlar ana sayfada
  gösterilmez; `docs/eksik/index.html` sayfasında, şehre göre gruplu ve eksik alanı etiketli olarak listelenir.
  İki sayfa üst bardaki bağlantıyla birbirine geçer.
- **Eğitim / KPSS ayrımı:** sayfalarda ilanlar Lisans (P3), Önlisans (P93), Ortaöğretim (P94) ve KPSS şartsız olarak
  gruplanır ve sol menüden süzülür. "KPSS şartsız" bir çıkarımdır: ilan işçi alımıysa ya da okunan ilan metninde
  KPSS hiç geçmiyorsa verilir (`ad_parser.education_with_kpss`). Yalnızca KPSS şartsız olduğu bilinen ama eğitim
  düzeyi çıkarılamayan ilanlar "eksik" sayfasında kalır.
- **ilan.gov.tr:** yalnızca "Personel Alımı" listesi taranır (`/ilan/tum-ilanlar/personel-alimi?ats=5`, tüm sayfalar);
  ihale vb. ilanlar alınmaz. Şehir, listedeki kurum ilinden değil ilan metninden çıkarılır.
- **Akademik ilanlar ayrı tutulur:** öğretim üyesi / öğretim elemanı / araştırma görevlisi ilanları Telegram'a
  gönderilmez; `docs/akademik/index.html` sayfasında listelenir. `.env` içinde `INCLUDE_ACADEMIC=1` yapılırsa
  normal ilan gibi işlenir ve bildirilir.

## Otomatik çalıştırma (bilgisayarda, günlük)
Kariyer Kapısı, Kamu İlan ve Yerel Yönetimler yurt dışı IP'lerine içerik vermediği için bot GitHub Actions'ta
6 kaynaktan yalnızca 3'ünü okuyabiliyor. Bu yüzden tarama bilgisayarda yapılır:

- `calistir.bat`: GitHub'dan günceli alır → `python main.py` → kayıtları ve `docs/` sayfalarını GitHub'a gönderir.
  Çıktısı `logs/zamanlanmis.log` dosyasına yazılır.
- Windows Görev Zamanlayıcı'da **"KPSS Ilan Takip"** görevi bunu her gün 10:00'da, pencere açmadan çalıştırır
  (yalnızca şarjdayken; o saatte bilgisayar kapalıysa açılınca çalışır).
- GitHub Actions'taki otomatik zamanlama kapalıdır; iş akışı yalnızca elle (Run workflow) çalıştırılabilir.
