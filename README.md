# PlanAsli Panel

پنل وب سبک و مینیمال برای میزبانی ربات‌های تلگرام پایتون روی سرور شخصی؛ چیزی شبیه Railway، ولی روی سرور خودتان.

A lightweight, minimal web panel for hosting Python Telegram bots on your own server — Railway-like, but self-hosted and fully yours.

## قابلیت‌ها / Features

- ساخت ربات از گیت‌هاب یا آپلود سورس ZIP، دستورهای Build و Start قابل تنظیم در venv اختصاصی
- متغیرهای محیطی (`.env`)، لاگ زنده، اجرا/توقف/ری‌استارت و ری‌استارت خودکار هنگام کرش
- بکاپ کامل و تکی ربات‌ها، بازیابی از بکاپ
- آپدیت خود پنل از داخل پنل (از همین ریپو)
- نصب‌کننده تعاملی با دامنه و SSL خودکار (nginx + Let's Encrypt)
- رابط فارسی راست‌چین، روشن و مینیمال
- نمودار زنده وضعیت سرور: CPU، RAM، دیسک، بار سیستم، آپتایم و شبکه
- بدون CDN؛ استایل کاملاً محلی و آفلاین کار می‌کند

## نصب / Install

روی سرور Debian/Ubuntu با دسترسی root:

```bash
bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/install.sh)
```

نصب‌کننده پورت، دامنه (اختیاری، برای SSL) و نام کاربری/رمز ادمین را می‌پرسد و بقیه کارها را خودش انجام می‌دهد: پیش‌نیازها، سرویس systemd، nginx و گواهی SSL. نصب‌کننده به زبان انگلیسی است (سبک 3x-ui)، اگر apt قفل باشد منتظر آزاد شدنش می‌ماند، و با دامنه پورت داخلی 80/443 قبول نمی‌کند (nginx روی آن‌ها گوش می‌دهد).

## آپدیت / Update

اجرای دوباره همان دستور نصب، نصب موجود را آپدیت می‌کند (بدون سوال، با حفظ داده‌ها، ربات‌ها، ادمین و دامنه/SSL). یا:

```bash
bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/update.sh)
```

تنظیم دوباره پورت/دامنه/ادمین: همان دستور نصب با `--reconfigure`.

راهنمای کامل فارسی: [README-fa.md](README-fa.md)

## پشته فنی / Stack

Python 3.10+ · FastAPI · SQLite · HTML/CSS/JS بدون بیلد · systemd · nginx
