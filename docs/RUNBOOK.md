# دليل التشغيل

## الأتمتة: مفعّلة منذ 2026-12-24

نُسخ `weekly-refresh.yml` و`ci.yml` بيد Fahad من `docs/workflows/`
إلى `.github/workflows/` في 2026-12-24، والنسختان متطابقتان
بايت-ببايت. تطبيق GitHub لدى Muse لا يملك صلاحية `workflows`،
لذلك أي تعديل مستقبلي على أي workflow يُحرَّر في `docs/workflows/`
ثم يُنسخ يدوياً عبر المتصفح إلى `.github/workflows/`، وتبقى المرآة
مطابقة دائماً. (ترويسة «Activation: copy…» داخل ملفي workflow
تعليق تاريخي؛ لا تُعدَّل في نسخة دون الأخرى.)
لا أسرار مطلوبة: PortWatch بلا مفتاح، و`GITHUB_TOKEN` ضمني.
يبقى تحقق يدوي واحد: Pages على **Deploy from a branch: main /
(root)** وإشعارات Issues مفعّلة لتنبيه الفشل.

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
  **محلية فقط في الشجرة الحالية ومستثناة بـ`.gitignore`** — لا
  تُرتكب ولا تُدفع ولا تُعاد نشرها من الآن (لقطة 2026-12-23 ما
  زالت في تاريخ git قبل `f0fde83` بانتظار إعادة الكتابة أدناه؛
  شروط IMF لا تحسم حق إعادة نشر الخام اليومي؛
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

## إعادة كتابة التاريخ مرة واحدة (بيد Fahad — قرار 2026-12-23)

الهدف: حذف خام IMF اليومي وبلاطات Esri المضمّنة من كل التاريخ،
لا من الشجرة الحالية فقط (الحالية نظيفة أصلاً: مشتقات فقط، وخريطة
تحريرية بلا بلاطات).
أدوات الوكيل لا تملك force-push، لذلك تُنفَّذ يدوياً مرة واحدة.
الثمن المعلن: كل SHA منذ أول التزام بيانات يتغيّر، وروابط
الالتزامات القديمة وPR #1 تنكسر، وأي نسخة محلية قديمة يجب
إعادة استنساخها. رابط الموقع الحي لا يتغيّر.

```bash
git clone https://github.com/fahad0samara/Syrian-Ports-Indicator.git ports-clean
cd ports-clean
pip install git-filter-repo   # أو مدير حزمك
git filter-repo --invert-paths \
  --path data/raw/portwatch_syria_2026-12-23.json \
  --path-glob 'data/raw/portwatch_syria_*.json.gz'
# بلاطات Esri مضمّنة داخل index.html القديم: استبدل محتوى كل نسخة
# تاريخية منه بالنسخة الحالية (خريطة تحريرية بلا بلاطات) أو احذف الملف من التاريخ ثم أعده:
git filter-repo --invert-paths --path index.html --path site/index.html
cp /path/to/current/index.html index.html
mkdir -p site && cp index.html site/index.html
git add index.html site/index.html
git commit -m "site: editorial map, no tiles (history rewritten: IMF raw + Esri tiles purged)"
python3 src/build.py --check && python3 -m pytest -q
git log --all --oneline -- data/raw/portwatch_syria_2026-12-23.json  # يجب أن يكون فارغاً
git push --force origin main
```

قبل/مع الدفع: احذف فرع `fix/ports-share-rounding-coverage-range`
المدمج (رأسه `b6e4efd` يحتوي الخام في شجرته) — إعادة كتابة `main`
وحدها لا تكفي ما دام الفرع حياً.
بعد الدفع: تحقق أن Pages أعاد النشر من `main` وأن الموقع الحي
يعرض الخريطة التحريرية الحالية بلا بلاطات، ثم اطلب من GitHub Support تطهير النسخ المخزّنة
(cached views) ومراجع `refs/pull/1/head` للالتزامات القديمة إن
بقيت قابلة للوصول بـSHA — إعادة الكتابة وحدها لا تمسح كاش GitHub
ولا مراجع الـPR.
لا تعِد دفع أي نسخة محلية قديمة — ستعيد الخام إلى التاريخ.
