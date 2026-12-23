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
- **الخام**: لقطة IMF اليومية `data/raw/portwatch_syria_YYYY-MM-DD.json`
  **محلية فقط ومستثناة بـ`.gitignore`** — لا تُرتكب ولا تُدفع ولا
  تُعاد نشرها أبداً (شروط IMF لا تحسم حق إعادة نشر الخام اليومي؛
  المنشور مشتقات مجمّعة فقط). بصمتها SHA-256 في
  `data/manifest.json` للمنشأ، وسجل كل سحب في
  `data/raw/ledger.jsonl` (بيانات وصفية: تاريخ، بصمة، صفوف،
  `date_max`) لا يُحذف أبداً. خام UNCTAD وحده منشور
  (CC BY 3.0 IGO) وبصمته في `data/raw/SHA256SUMS.txt`.
  لقطات `.json.gz` القديمة ما زالت قابلة للقراءة محلياً.
- **البيان**: `data/manifest.json` يدرج كل ملف منشور ببصمته وحجمه.
  التحقق دون شبكة: `python3 src/build.py --check`.
- **الاسترداد**: `python3 src/build.py --offline` يعيد البناء بلا
  شبكة — من أحدث خام محلي إن وُجد، وإلا (نسخة checkout/CI بلا خام،
  وهو الوضع الطبيعي) من المشتقات المنشورة في `data/summary.json`.

## محلياً

```bash
python3 src/build.py            # سحب حي + بناء
python3 src/build.py --offline  # إعادة بناء بلا شبكة (خام محلي أو مشتقات منشورة)
python3 src/build.py --check    # تحقق بصمات/قاعدة
python3 -m pytest -q            # اختبارات (بلا شبكة)
```

## عند تحديث الأرقام الرسمية

حدّث `OFFICIAL` في `src/build.py` بمجاميع هيئة الموانئ الجديدة مع
فترتها، وأعد البناء؛ جدول الفجوة في الموقع و`docs/AUDIT.md` يُحدَّثان
(الثاني يدوياً بلقطة التاريخ).
