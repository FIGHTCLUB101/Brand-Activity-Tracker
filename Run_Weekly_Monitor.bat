@echo off
title GOAT Life — Weekly Shelf Monitor
cd C:\Users\singh\Downloads\goatlife_shelf_monitor

echo ============================================================
echo   GOAT LIFE WEEKLY MONITOR — %DATE%
echo ============================================================
echo.

echo [1/2] Running Blinkit Goat Life Scraper...
echo (This takes ~2-3 hours. Solve any CAPTCHA if prompted.)
echo (If interrupted, just re-run this script the same day to resume.)
echo.
python scrape_blinkit_goatlife.py

echo.
echo ============================================================
echo [2/2] Running Shelf Monitor (compare + email + dashboard)...
echo ============================================================
echo.
python shelf_monitor.py

echo.
echo ============================================================
echo   ALL DONE. Check your Gmail for the alert.
echo   Open shelf_dashboard.html to view trends.
echo ============================================================
pause
