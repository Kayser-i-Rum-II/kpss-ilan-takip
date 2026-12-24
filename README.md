# KPSS Kamu İlanı Takip Botu

Resmi kaynaklardaki aktif kamu personel alımı ilanlarını tarar, kaydeder ve il il gösteren bir web sayfası
üretir (`docs/index.html`). Dışarıya bildirim (Telegram vb.) gönderilmez.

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
- `webpage.py`, `page_template.html`, `landing_template.html` – web sayfası
- `storage.py` – `seen_ads.json`
- `config.py` – site adresleri ve link desenleri (**site yapısı değişirse burayı düzenleyin**)

## Kurulum (yerel)
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
python main.py              # ilk çalıştırma: mevcut ilanları kaydeder
python main.py --backfill   # ilan ayrıntılarını (şehir, tarih...) tek seferde tamamlar
```

## Faydalı komutlar
- `python main.py --dry-run` → yeni ilanları yalnızca log'a yazar, kayıt tutmaz, sayfa üretmez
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
- **İlk çalıştırma:** bir kaynak ilk kez tarandığında o an yayında olan ilanlar "baseline" olarak kaydedilir
  (yeni sayılmaz). Sonraki çalıştırmalarda çıkan ilanlar yeni ilan olarak kaydedilir ve sayfadaki
  "Bugün eklenenler" listesinde görünür.
- **İŞKUR:** ilanlar haritadan il seçilince listelendiği için program ilanı olan her ilin sayfasını ayrı ayrı açar
  (~2 dk sürer). PDF'ler otomatik indirmeye kapalı; il ve son başvuru tarihi liste tablosundan alınır.
- **Kamu İlan (SBB):** linklerdeki `kod=` her yüklemede değiştiği için ilan kimliği başlıktan üretilir (`id_from`).
- **Resmi Gazete:** başlıklar yalnızca kurum adı olduğundan her ilanın PDF metni okunup personel alımı olanlar seçilir.

## Web sayfası (harita üzerinde il il ilanlar)
Program her çalıştığında `docs/` altındaki üç sayfayı yeniden üretir:

- `docs/index.html` — **açılış:** iki büyük buton (KPSS · Memuriyet, Akademik Alım).
- `docs/kpss/index.html` — **Türkiye haritası:** her ilin üzerinde ilan sayısı (zemin koyulaştıkça ilan artar).
  İmleçle ilin üzerine gelince kalan süreye göre döküm açılır (kırmızı: bugün son gün, sarı: 1–3 gün,
  yeşil: 4 gün ve üzeri, gri: tarih yok). İle tıklayınca ilanları altta listelenir; arama, eğitim/KPSS,
  kaynak filtresi ve sıralama vardır. Sağdaki "Kalan süreye göre" paneli ilanları aciliyete göre süzer.
  Eğitim düzeyi ya da son başvuru tarihi çıkarılamayan ilanlar sağdaki **"Eksik bilgili ilanlar"** panelinde durur.
- `docs/akademik/index.html` — aynı düzen, akademik personel ilanları.

Nasıl açılır:
- **Bilgisayarda:** `docs/index.html` dosyasına çift tıklayın (internet gerekmez).
- **Her yerden:** GitHub'da *Settings → Pages → Deploy from a branch → `main` / `/docs`*.

Dosyalar: `landing_template.html` (açılış), `page_template.html` (harita sayfası), `webpage.py` (veri hazırlığı),
`turkiye_harita.json` (il sınırları; kaynak: dnomak/svg-turkiye-haritasi, MIT lisansı, © 2015 Doğukan Güven Nomak).
`python main.py --build-page` siteleri taramadan sayfaları yeniden üretir; `--backfill` eksik ayrıntıları tamamlar.

Sınıflandırma kuralları:
- **Eğitim / KPSS:** Lisans (P3), Önlisans (P93), Ortaöğretim (P94), KPSS şartsız. "KPSS şartsız" bir çıkarımdır:
  ilan işçi alımıysa ya da okunan ilan metninde KPSS hiç geçmiyorsa verilir (`ad_parser.education_with_kpss`).
- **Akademik:** öğretim üyesi / öğretim elemanı / araştırma görevlisi ilanları. `.env` içinde `INCLUDE_ACADEMIC=1`
  yapılırsa normal ilan gibi işlenir (KPSS sayfasında gösterilir).
- **ilan.gov.tr:** yalnızca "Personel Alımı" listesi taranır (tüm sayfalar); şehir ilan metninden çıkarılır.

## Otomatik çalıştırma (bilgisayarda, günlük)
Kariyer Kapısı, Kamu İlan ve Yerel Yönetimler yurt dışı IP'lerine içerik vermediği için bot GitHub Actions'ta
6 kaynaktan yalnızca 3'ünü okuyabiliyor. Bu yüzden tarama bilgisayarda yapılır:

- `calistir.bat`: GitHub'dan günceli alır → `python main.py` → kayıtları ve `docs/` sayfalarını GitHub'a gönderir.
  Çıktısı `logs/zamanlanmis.log` dosyasına yazılır.
- Windows Görev Zamanlayıcı'da **"KPSS Ilan Takip"** görevi bunu her gün 10:00'da, pencere açmadan çalıştırır
  (yalnızca şarjdayken; o saatte bilgisayar kapalıysa açılınca çalışır).
- GitHub Actions'taki otomatik zamanlama kapalıdır; iş akışı yalnızca elle (Run workflow) çalıştırılabilir.

## Bakanlık siteleri ve aynı ilanı eleme
- **13 bakanlığın personel/duyuru sayfası** da taranır (Aile, Çalışma, Çevre-Şehircilik, Dışişleri, Gençlik-Spor,
  Hazine-Maliye, İçişleri, Kültür-Turizm, Millî Eğitim, Sağlık, Tarım-Orman, Ticaret, Ulaştırma). Adresler
  `config.py` içinde `_ministry(...)` satırlarındadır. Bu sayfalardaki duyuruların çoğu alım ilanı değildir:
  yalnızca alım ilanına benzeyen başlıklar alınır (`MINISTRY_TITLE`), sonuç / sözlü sınav / yer değiştirme gibi
  duyurular elenir, son başvuru tarihi bulunamayan ve 45 günden eski duyurular süresi geçmiş sayılır.
- Eklenmeyenler: Adalet, Enerji, Sanayi (duyuru sayfaları otomatik okunamadı), Millî Savunma (site cevap vermiyor).
- **Aynı ilan birden fazla kaynakta çıkarsa** (kurum + son başvuru tarihi + eğitim düzeyi aynıysa) tek kart olarak
  gösterilir. Kalan kaynak sırası: Kariyer Kapısı → Kamu İlan → ilan.gov.tr →
  Resmi Gazete → bakanlık siteleri → İŞKUR (`config.DEDUPE_PRIORITY`). Elenen kaynakların linkleri kartın altında
  "N kaynakta yayınlandı" notuyla durur. Son başvuru tarihi bilinmeyen ilanlar eşleştirilmez.

## Sayfa görünümü (son eklenenler)
- **Bugün eklenenler:** harita sayfalarında haritanın solundaki sütun, yalnızca sayfanın açıldığı gün ilk kez görülen
  ilanları listeler (ertesi gün sıfırlanır). Satıra tıklayınca ilanın kartına gidip vurgular. Bir ilan başka kaynakta
  daha önce görüldüyse yeni sayılmaz.
- **Harita rengi:** zemin bayrak kırmızısının tonlarıdır (koyu = çok ilan), ortada yalnızca süs amaçlı yarı saydam
  ay-yıldız durur; tıklama alttaki ile geçer.
- **Açılış sayfası simgeleri:** her butonda solda ana simge, sağda ikinci simge dikeyde ortalı durur. Selçuklu çift
  başlı kartalı `landing_template.html` içindeki `#kartal` çizimidir.
- **Yerel görseller:** `yerel/` klasörü `.gitignore` içindedir ve depoya gönderilmez (kaynağı belirsiz ya da telifli
  görseller yalnızca kişisel bilgisayarda kullanılır). Açılış sayfası açılırken bu dosyalara bakar:
  - `yerel/kartal.png` varsa Akademik butonunda çizim yerine o gösterilir.
  - `yerel/arkaplan.jpg` varsa sayfa "üçlü pano" düzenine geçer: solda KPSS butonu, ortada dikey resim (kırpılmadan),
    sağda Akademik butonu; pano ekranda dikey ortalanır, başlık resmin üst kısmında durur, butonların içindeki
    simgeler alt alta ve iki tarafta aynı ölçü/hizada dizilir. Dosya yoksa (GitHub'daki sürüm) iki butonlu düzen kalır.
