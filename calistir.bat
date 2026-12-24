@echo off
rem KPSS ilan takip - gunluk calistirma (Windows Gorev Zamanlayici bunu cagirir)
rem Sira: GitHub'dan guncel hali al -> siteleri tara, yeni ilanlari kaydet -> kayitlari ve web sayfalarini GitHub'a gonder
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist logs mkdir logs
set LOG=logs\zamanlanmis.log

echo.>> "%LOG%"
echo ==== BASLADI %date% %time% ====>> "%LOG%"
git pull --rebase --autostash origin main >> "%LOG%" 2>&1
python main.py >> "%LOG%" 2>&1
echo python cikis kodu: %errorlevel%>> "%LOG%"
git add seen_ads.json docs >> "%LOG%" 2>&1
git diff --cached --quiet
if errorlevel 1 (
    git commit -q -m "ilan kayitlari ve web sayfasi guncellendi (PC)" >> "%LOG%" 2>&1
    git push origin main >> "%LOG%" 2>&1
) else (
    echo degisiklik yok>> "%LOG%"
)
echo ==== BITTI %date% %time% ====>> "%LOG%"
