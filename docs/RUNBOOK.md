# دليل التشغيل

## التفعيل (مرة واحدة، بيد Fahad)

تطبيق GitHub لدى Muse لا يملك صلاحية `workflows`، فتُنسخ الملفات الموثقة
عبر محرر GitHub في المتصفح:

1. انسخ `docs/workflows/weekly-refresh.yml` إلى
   `.github/workflows/weekly-refresh.yml` والتزم (commit) على `main`.
2. انسخ `docs/workflows/ci.yml` إلى `.github/workflows/ci.yml` (اختياري لكن موصى به).
3. تأكد أن Pages على **Deploy from a branch: main / (root)** — عندها كل
   commit من البوت يعيد نشر الموقع تلقائياً.
4. لا أسرار مطلوبة: PortWatch بلا مفتاح، و`GITHUB_TOKEN` ضمني.
5. فعّل إشعارات Issues للمستودع حتى يصلك تنبيه الفشل.

## التشغيل الأسبوعي

- الاثنين 04:23 UTC (07:23 دمشق): فحص الحالة المنشورة، سحب PortWatch،
  بناء بحماية انكماش، فحص، اختبارات، ثم commit للبيانات والموقع إن تغيّرا.
- PortWatch يحدّث أسبوعياً؛ إن لم يتقدم، لا commit ولا ضجيج.
- الفشل يفتح Issue واحداً `[alert] Weekly ports refresh failing`
  والفشل اللاحق يعلّق عليه. البيانات المنشورة لا تُلمس عند الفشل.

## حماية التراكم

- **حارس الانكماش**: سحب بصفوف أقل أو `date_max` أبكر أو مجموع نداءات
  أقل من المنشور يُرفض (exit 2) ولا يُكتب شيء. التجاوز اليدوي الواعي:
  تشغيل يدوي مع `force=true` أو `python3 src/build.py --force`.
- **الخام**: لقطة نصية غير مضغوطة
  `data/raw/portwatch_syria_YYYY-MM-DD.json` واحدة في الشجرة (الأحدث؛
  ومثلها خام UNCTAD النصي)، بصمتها SHA-256 في `data/manifest.json` و
  `data/raw/SHA256SUMS.txt`، وسجل كل سحب في `data/raw/ledger.jsonl`
  (لقطات `.json.gz` القديمة ما زالت قابلة للقراءة، وأي بناء يحوّلها لنصية)
  (تاريخ، بصمة، صفوف، `date_max`) لا يُحذف أبداً. تاريخ git يحتفظ
  باللقطات السابقة.
- **البيان**: `data/manifest.json` يدرج كل ملف منشور ببصمته وحجمه.
  التحقق دون شبكة: `python3 src/build.py --check`.
- **الاسترداد**: `python3 src/build.py --offline` يعيد بناء القاعدة
  والملخص والموقع من أحدث لقطة خام بلا شبكة.

## محلياً

```bash
python3 src/build.py            # سحب حي + بناء
python3 src/build.py --offline  # إعادة بناء من الخام
python3 src/build.py --check    # تحقق بصمات/قاعدة
python3 -m pytest -q            # اختبارات (بلا شبكة)
```

## عند تحديث الأرقام الرسمية

حدّث `OFFICIAL` في `src/build.py` بمجاميع هيئة الموانئ الجديدة مع
فترتها، وأعد البناء؛ جدول الفجوة في الموقع و`docs/AUDIT.md` يُحدَّثان
(الثاني يدوياً بلقطة التاريخ).
