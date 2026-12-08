# SentinelBrief

بولتن خودکار و مینیمالیست اخبار امنیتی، سایبری، دفاعی و ژئوپلیتیک (دوزبانه انگلیسی و فارسی) با به‌روزرسانی ۶ بار در روز از طریق **GitHub Actions**، انتشار روی **GitHub Pages** و ارسال خودکار خبرهای جدید به **کانال تلگرام**.

## ساختار پروژه
- `.github/workflows/update_brief.yml`: اجرای زمان‌بندی‌شده هر ۴ ساعت (`0 */4 * * *`) و کامیت خودکار داده‌ها.
- `data/news.json`: آرشیو خبرهای پردازش‌شده.
- `data/seen_ids.json`: شناسه‌های خبرهای ثبت‌شده برای جلوگیری از تکرار.
- `scripts/pipeline.py`: واکشی فیدهای خبری، ترجمه و برچسب‌گذاری (منبع و کشور)، آپدیت `data/news.json` و ارسال به تلگرام.
- `index.html`: پیشخوان خبری ساده و مینیمالیست با قابلیت فیلتر منبع، کشور، جستجو و تغییر زبان.
- `requirements.txt`: وابستگی‌های پایتون.

## تنظیمات لازم در GitHub
1. در **Settings → Secrets and variables → Actions** مقادیر `GEMINI_API_KEY`، `TELEGRAM_BOT_TOKEN` و `TELEGRAM_CHAT_ID` را ثبت کنید.
2. در **Settings → Actions → General** گزینه **Read and write permissions** را فعال و ذخیره کنید.
3. در **Settings → Pages** گزینه **Deploy from a branch** روی شاخه اصلی را فعال کنید.
