# TikFollow Manager

تطبيق مكتبي محلي لنظام Windows (10/11) لاكتشاف حسابات TikTok المهتمة بتبادل المتابعة (Follow Back)، وتصنيفها وتقييمها، ثم إدارة قوائم المتابعة وإلغاء المتابعة وسجل العمليات، مع **موصل رسمي** (TikTok Login Kit + Display API) لتسجيل الدخول عبر OAuth وقراءة الملف الشخصي للمستخدم المصرح به فقط.
مبني بـ **Python 3.12 + PySide6 + SQLite + SQLAlchemy**، ويعمل محلياً بالكامل دون استضافة أو خدمات سحابية.

> **الوضع الحالي: المراحل الخمس مكتملة — التأسيس، اكتشاف الحسابات، إدارة Follow/Unfollow، الموصل الرسمي، والاختبار والتسليم (النسخ الاحتياطي، التصدير، السجلات، المثبّت).**
> الاكتشاف يعمل عبر **مصادر مصرح بها فقط** (ملف بيانات محلي يختاره المستخدم).
> الموصل الرسمي ينفّذ **OAuth (Login Kit) وقراءة الملف الشخصي للحساب المصرح به فقط (Display API)** بعد إدخال بيانات تطبيق TikTok الخاص بالمستخدم؛ **لا يوجد اكتشاف أو Follow/Unfollow رسمي**، لذلك هذه العمليات تبقى `Unsupported` ولا يُسجَّل أي نجاح دون تأكيد رسمي (غير متاح).

---

## روابط الموقع والسياسات

- الموقع الرسمي: https://meeeemooo120.github.io/tikfollow-manager/
- سياسة الخصوصية: https://meeeemooo120.github.io/tikfollow-manager/privacy.html
- شروط الخدمة: https://meeeemooo120.github.io/tikfollow-manager/terms.html
- المستودع على GitHub: https://github.com/meeeemooo120/tikfollow-manager
- الإصدار 2.0.0 (المثبّت والحزمة المحمولة): https://github.com/meeeemooo120/tikfollow-manager/releases/tag/v2.0.0

---

## الالتزام بسياسة التكامل الرسمي

- لا يوجد أي **Browser Automation** أو محاكاة للمتصفح، ولا تجاوز لـ CAPTCHA أو حدود المنصة أو استخدام واجهات خاصة غير موثقة.
- الاكتشاف يتم فقط عبر محوّلات تعلن قدرة `discover_accounts` المصرح بها (حالياً المحوّل المحلي `authorized_file_import` فقط). الموصل الرسمي يعلن أن الاكتشاف وFollow وUnfollow **غير مدعومة** لأن واجهات TikTok الرسمية لا توفّرها (انظر [`docs/OFFICIAL_TIKTOK_API.md`](docs/OFFICIAL_TIKTOK_API.md)).
- **الموصل الرسمي** (`official_tiktok`): يستخدم فقط نقاط النهاية الموثقة — Login Kit for Desktop (`https://www.tiktok.com/v2/auth/authorize/`، `https://open.tiktokapis.com/v2/oauth/token/`، `https://open.tiktokapis.com/v2/oauth/revoke/`) وDisplay API (`GET https://open.tiktokapis.com/v2/user/info/`). عند اكتمال OAuth تظهر قدرة `read_account` كمدعومة ومصرح بها **لقراءة ملف المستخدم المصرح به فقط**؛ لا تُقرأ حسابات أخرى.
- لا تُخزَّن كلمات مرور TikTok إطلاقاً. **Client Secret ورموز OAuth** تُحفظ في **Windows Credential Manager** عبر `keyring`، ولا تُكتب في `app_settings` ولا في السجلات ولا تظهر في رسائل الأخطاء.
- لا يتم تنفيذ **Follow** أو **Unfollow**؛ `ConnectorService.executor_for()` يعيد `None` دائماً، فلا يمكن لأي عملية أن تصل إلى `succeeded` (حتى لو عُدّلت قاعدة البيانات يدوياً — مُختبر).
- **فتح صفحة الحساب** يتم يدوياً في المتصفح ولا يُسجَّل كمتابعة أو إلغاء متابعة ولا يغيّر أي حالة.
- لا توجد حسابات وهمية ولا بيانات مُختلقة: الحقول غير المتاحة تبقى فارغة (`—`).
- لا يدّعي التطبيق أن البحث شامل لكل حسابات TikTok؛ النتائج تعكس فقط ما يعيده المصدر المستخدم.

---

## ما تم تنفيذه

### المرحلة الأولى — التأسيس (مكتملة)
هيكل المشروع، بيئة Python 3.12، المكتبات، SQLite + SQLAlchemy، الجداول السبعة وفق PRD §14 مع القيود والفهارس، الواجهة الرئيسية PySide6، التنقل بين 6 صفحات، التصميم العربي RTL والإنجليزي LTR، والاختبارات الأولية.

### المرحلة الثانية — اكتشاف الحسابات (مكتملة)
- `SearchManager`: خط المعالجة الكامل (تحقق → توحيد اسم المستخدم → منع التكرار داخل التشغيل وفي قاعدة البيانات → فلتر الدولة → تنظيف الحقول → تصنيف → تقييم → حفظ مع المصدر والكلمة المفتاحية) مع تشغيل خلفي (`QThread`) وإيقاف فوري وحفظ ملخص آخر تشغيل.
- `AuthorizedFileImportAdapter`: قراءة CSV / JSON / JSONL محلي فقط (بلا شبكة)، تطبيع عربي/إنجليزي، حقول بديلة، أرقام مثل `1.5K` / `12,300`، أخطاء بأكواد ثابتة.
- `AccountClassifier`: نوع موثوق من المصدر، أو تقديري من الإشارات، أو Unknown دون تخمين.
- `ScoringEngine`: 7 عناصر بأوزان PRD (30+15+15+15+10+10+5 = 100) وتصنيف 80/60/40. لا نقاط لحقول غير متوفرة.
- صفحة الاكتشاف: اختيار الملف، بدء/إيقاف البحث، تقدم وملخص، جدول نتائج مع التصنيف والمصدر والدرجة، تصفية، وترقيم صفحات (50/صفحة).

### المرحلة الثالثة — إدارة Follow / Unfollow (مكتملة)
- `OperationManager`: إنشاء، إلغاء، إزالة من القائمة، تحديث الحالة، إعادة تجهيز الفاشل، `execute_pending`، إيقاف/استئناف القوائم.
- قواعد منع التعارض: لا تكرار في القائمة نفسها؛ الحساب الموجود في القائمة الأخرى (بحالة غير محلولة) يُمنع حتى يُلغى طلبه أو يُزال مع بقاء السجل؛ عملية نشطة واحدة لكل حساب؛ العملية الناجحة لا تُعاد تلقائياً؛ سبب إلغاء المتابعة إلزامي.
- حالات العملية السبع وفق PRD §11 مع `operation_logs` لكل إنشاء/انتقال/فحص/إزالة، وسياسة `Unsupported` عند غياب صلاحية رسمية، واشتراط `ExecutionOutcome(confirmed=True)` لأي نجاح.
- صفحتا Auto Follow / Auto Unfollow: بحث، تصفية بالحالة، تحديد متعدد وإجراءات جماعية، إجراءات فردية (فتح، إلغاء، تحديث، إعادة تجهيز، إزالة)، إيقاف/استئناف القائمة.
- صفحة الاكتشاف: زرّا «＋ Follow» و«＋ Unfollow» مع نافذة سبب إلغاء المتابعة.
- سجل العمليات: جدول كل العمليات + لوحة سجل انتقالات الحالة للعملية المحددة.

### المرحلة الرابعة — الموصل الرسمي (مكتملة)

| # | المتطلب (PRD §12 و§19) | التنفيذ |
|---|------------------------|---------|
| 1 | دراسة واجهات TikTok الرسمية وتوثيق الصلاحيات الفعلية | [`docs/OFFICIAL_TIKTOK_API.md`](docs/OFFICIAL_TIKTOK_API.md) — مراجعة موثقة بتاريخ 2026-12-21 لكل المنتجات الرسمية: Login Kit، Display API، Content Posting، Share Kit، Research API، Data Portability، Commercial Content. الخلاصة: لا اكتشاف حسابات ولا Follow/Unfollow رسمياً |
| 2 | موصل رسمي مستقل | `app/providers/official_connector.py`: OAuth 2.0 (Login Kit for Desktop) + Display API بنقل HTTP قابل للاستبدال (`app/providers/transport.py`)، بلا أي محاكاة متصفح |
| 3 | PKCE وRedirect URI الرسمي | `state` عشوائي + `code_verifier` (64 حرفاً) + `code_challenge = hex(SHA-256(verifier))` وفق دليل TikTok لسطح المكتب؛ Redirect URI من نوع loopback مع منفذ صريح فقط |
| 4 | حفظ الأسرار | `app/security/credential_manager.py`: Client Secret وOAuth session في Windows Credential Manager عبر `keyring`؛ لا شيء منهما في `app_settings` أو السجلات أو الواجهة |
| 5 | إدارة دورة حياة الرموز | تبادل الرمز، تجديد تلقائي عند انتهاء رمز الوصول أو عند 401، **تدوير refresh token** وحفظ الأحدث، تعليم الجلسة منتهية عند رفض التجديد، وإلغاء الرمز عند فصل الموصل |
| 6 | استقبال OAuth محلياً | `app/security/oauth_loopback.py`: مستمع `127.0.0.1:PORT` على المسار المحدد فقط، يرد بصفحة نجاح عربية/إنجليزية ثم يغلق الاستماع؛ تحقق صارم من `state` قبل أي طلب شبكي |
| 7 | الوظائف المدعومة فقط | بعد اتصال OAuth بصلاحية `user.info.basic`: `read_account` تصبح مدعومة/مصرح بها لقراءة **ملف المستخدم المصرح به فقط**؛ `discover_accounts` و`follow` و`unfollow` تبقى غير مدعومة/غير مصرح بها دائماً |
| 8 | فحص الاتصال ومعالجة الأخطاء | `check_connection` عبر Display API؛ أكواد أخطاء ثابتة ومترجمة (`network_error`, `rate_limited`, `authentication_expired`, `insufficient_scope`, `token_refresh_failed`, `token_exchange_failed`, `revoke_failed` …) دون كشف أي رموز أو أسرار |
| 9 | إعدادات الموصل وفصله | بطاقة «الموصل الرسمي» في الإعدادات: Client Key/Secret، Redirect URI، Scopes، الحالة والحساب المصرح به والصلاحيات الممنوحة، أزرار حفظ، تسجيل الدخول عبر TikTok، إلغاء الانتظار، فحص الاتصال، فصل الموصل |
| 10 | الأمان | لا كلمات مرور TikTok؛ Client Secret لا يظهر مجدداً في الواجهة بعد حفظه؛ العمليات الشبكية في خيط خلفي؛ إغلاق النافذة يوقف مستمع OAuth؛ لا سجلات تحتوي أسراراً (مُختبر) |
| 11 | اختبارات المرحلة | 79 اختباراً جديداً (المجموع 264) |

#### إعداد الموصل الرسمي (عند توفر بيانات تطبيق TikTok خاص بك)

1. أنشئ تطبيقاً على [TikTok for Developers](https://developers.tiktok.com/) وفعّل **Login Kit** (Desktop) و**Display API**، ثم احصل على `Client Key` و`Client Secret`.
2. سجّل Redirect URI بالصيغة `http://127.0.0.1:PORT/callback` (منفذ صريح؛ الافتراضي في التطبيق `http://localhost:8765/callback`). يجب أن يطابق ما تسجّله حرفياً.
3. من **الإعدادات → الموصل الرسمي**: أدخل Client Key وClient Secret، اترك Scopes على `user.info.basic` (يمكن إضافة `user.info.profile` و`user.info.stats`)، اضبط Redirect URI ثم **حفظ الإعدادات**.
4. اضغط **تسجيل الدخول عبر TikTok** → يُفتح المتصفح لصفحة TikTok الرسمية → بعد الموافقة يعود التوجيه إلى `127.0.0.1` فيلتقطه التطبيق ويتبادل الرمز ويقرأ اسم الحساب المصرح به.
5. بعد الاتصال: تظهر البطاقة «متصل» مع الحساب والصلاحيات الممنوحة وتاريخ انتهاء رمز الوصول، وتصبح **قراءة الملف الشخصي (المستخدم المصرح به)** فعّالة في بطاقة القدرات. يبقى Discover/Follow/Unfollow غير مدعومين.
6. **فصل الموصل** يستدعي endpoint الإلغاء الرسمي (أفضل جهد) ثم يحذف الجلسة من Windows Credential Manager؛ وعند فشل الإلغاء تُحذف الرموز محلياً ويُعرض السبب.

> **ملاحظة صدق:** لا تتوفر بيانات اعتماد تطبيق TikTok حقيقية في بيئة تطوير هذا المشروع، لذلك لم يُختبر تدفق OAuth ضد خوادم TikTok الحية. الاختبارات تغطي المنطق كاملاً بطبقة نقل وهمية + مستمع loopback حقيقي على `127.0.0.1` (بما فيها استقبال `code`/`state` ورفض `state` المعدّل ورفض الموافقة). عند إدخال بيانات اعتماد حقيقية سيعمل التدفق كما هو دون تعديل كود.

### المرحلة الخامسة — الاختبار والتسليم (مكتملة)

| # | المتطلب (PRD §19–§20) | التنفيذ |
|---|------------------------|---------|
| 1 | تصدير البيانات | `app/services/export_service.py` + بطاقة «تصدير البيانات» في الإعدادات: الحسابات المكتشفة والعمليات بصيغة **CSV** (UTF-8 مع BOM، تحييد الصيغ `= + - @` بعلامة `'`) أو **JSON**، وتصدير شامل `tikfollow_all_*.json` (الحسابات، العمليات، الكلمات المفتاحية، سجل الانتقالات، الإصدار). **لا تُصدَّر الإعدادات ولا الأسرار أو الرموز** |
| 2 | النسخ الاحتياطي والاستعادة | `app/services/backup_service.py` + بطاقة «النسخ الاحتياطي والاستعادة»: نسخ متسق عبر SQLite Online Backup API مع فحص `integrity_check`، استعادة بتحقق كامل من الملف (ترفض الملفات التالفة أو الغريبة دون تغيير البيانات) مع **نسخة أمان تلقائية `pre_restore_*.db`** قبل الاستعادة، حذف بتأكيد، أسماء محمية من اجتياز المسارات، وتحديث كل الصفحات فور الاستعادة |
| 3 | السجلات | `app/core/logging_setup.py` + `app/main.py`: سجل دوّار UTF-8 في `logs\tikfollow.log` (1MB × 3) يسجّل بدء التشغيل، جاهزية القاعدة، الأخطاء، والخروج؛ يُغلق الـ Handler عند الخروج. **لا تُكتب الأسرار أو الرموز في السجل** (مُختبر) |
| 4 | مثبّت EXE | `installer/TikFollowManager.iss` (Inno Setup 6، عربي/إنجليزي، تثبيت للمستخدم دون صلاحيات مدير، اختصار سبدأ + اختصار سطح مكتب اختياري، إزالة نظيفة لا تمس البيانات) → `dist\installer\TikFollowManager-Setup-2.0.0.exe`، وسكربت بناء كامل `scripts/build_release.ps1` (اختبارات → PyInstaller → ZIP محمول → ISCC) |
| 5 | اختبارات أوسع وأمان | 37 اختباراً جديداً: التصدير (8)، النسخ الاحتياطي (10)، السجلات (5)، الأمان والالتزام (7)، واجهة التسليم (6)، + اختبار تكرار مفاتيح الترجمة — المجموع **301** |
| 6 | وثائق التسليم | `docs\USER_GUIDE.md` (دليل المستخدم)، `docs\ACCEPTANCE.md` (مصفوفة القبول)، تحديث `README.md` و`docs\ARCHITECTURE.md` |
| 7 | اختبار الـ EXE المبني | `--help` يخرج بالرمز 0؛ تشغيل `TikFollowManager.exe --data-dir <مجلد>` يُنشئ القاعدة والسجل ويكتب في `logs\tikfollow.log` سطري البدء والجاهزية. اكتُشف أثناء الفحص أن السجل كان يُنشأ فارغاً في النسخة المجمّدة لأن السكربت التنفيذي يعمل باسم `__main__`، فأُصلح اسم logger في `app/main.py` إلى `app.main` وأُضيف اختبار انحدار |

#### المخرجات الجاهزة للتسليم

- `dist\TikFollowManager\TikFollowManager.exe` — التطبيق المبني بـ PyInstaller
- `dist\TikFollowManager-2.0.0-win64-portable.zip` — الحزمة المحمولة
- `dist\installer\TikFollowManager-Setup-2.0.0.exe` — مثبّت Windows (غير موقّع رقمياً؛ قد يظهر تحذير SmartScreen)

#### الصفحات الحالية

- **لوحة التحكم:** 8 مؤشرات حقيقية + تنبيه سياسة التنفيذ + آخر اكتشاف + جاهزية الموصل الرسمي (تظهر «قراءة الملف الشخصي» مدعومة عند اتصال OAuth، وتبقى Discover/Follow/Unfollow غير مدعومة).
- **اكتشاف الحسابات:** تشغيل البحث من ملف محلي، جدول النتائج مع أزرار الإضافة إلى قائمتي Follow/Unfollow، تصفية وترقيم.
- **المتابعة التلقائية / إلغاء المتابعة التلقائي:** القوائم الحقيقية بإجراءاتها الفردية والجماعية وإيقاف/استئناف القائمة وتنبيه `Unsupported`.
- **سجل العمليات:** كل العمليات + لوحة سجل الانتقالات.
- **الإعدادات:** اللغة، إعدادات البحث، كلمات البحث، الموصل الرسمي، حالة القدرات والموصل، **النسخ الاحتياطي والاستعادة (جديد)**، **تصدير البيانات (جديد)**، ومسار قاعدة البيانات.

---

## المتطلبات

- Windows 10 / 11
- Python 3.12 أو أحدث (تم التطوير والاختبار على 3.12.10)
- اتصال إنترنت **فقط** عند استخدام الموصل الرسمي (تبادل/تجديد الرموز وقراءة الملف الشخصي)؛ بقية الوظائف تعمل محلياً بالكامل.

## التثبيت

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

`requirements.txt` يحتوي مكتبات التشغيل (منها `keyring` لحفظ الرموز في Windows Credential Manager)، و`requirements-dev.txt` يضيف `pytest` و`pyinstaller`.

## التشغيل

```powershell
.\.venv\Scripts\python.exe -m app.main
# أو
.\.venv\Scripts\python.exe -m app

# خيارات
.\.venv\Scripts\python.exe -m app.main --lang en
.\.venv\Scripts\python.exe -m app.main --data-dir "D:\TikFollowData"
```

| الخيار | الوصف |
|--------|-------|
| `--lang ar\|en` | يضبط لغة الواجهة ويحفظها |
| `--data-dir PATH` | مجلد بيانات محلي بديل (قاعدة البيانات، النسخ، التصدير، السجلات) |

## الاختبارات

```powershell
.\.venv\Scripts\python.exe -m pytest
```

- اختبارات الواجهة تعمل في وضع Qt `offscreen`، وكل اختبار يستخدم قاعدة بيانات مؤقتة معزولة ومخزن اعتماد في الذاكرة (`TIKFOLLOW_CREDENTIAL_BACKEND=memory` يضبطه `tests/conftest.py` تلقائياً) فلا تلمس Windows Credential Manager الحقيقي.
- النتيجة الحالية: **301 passed** (264 من المراحل 1–4 + 37 جديدة للمرحلة الخامسة: التصدير 8، النسخ الاحتياطي 10، السجلات 5، الأمان 7، واجهة التسليم 6، واختبار تكرار مفاتيح الترجمة 1).
- ملفات المرحلة الخامسة: `test_export_service` (8)، `test_backup_service` (10)، `test_logging_setup` (5)، `test_security_delivery` (7)، `test_ui_delivery` (6)، وإضافات إلى `test_i18n` (8)، `test_app_smoke` (يتحقق من ملف السجل عند التشغيل والخروج).
- توزيع اختبارات المراحل 1–4: `test_database` (21)، `test_services` (12)، `test_discovery_core` (54)، `test_file_adapter` (10)، `test_search_manager` (17)، `test_operation_manager` (27)، `test_credential_manager` (6)، `test_official_connector` (39)، `test_connector_service` (21)، `test_oauth_loopback` (6)، `test_ui` (16)، `test_ui_discovery` (7)، `test_ui_operations` (10)، `test_ui_connector` (7).
- تغطية المرحلة الرابعة:
  - **مدير الاعتماد:** التسمية `TikFollowManager`، منع تسرب الأسرار في `repr`/الأخطاء، التعامل مع فشل المخزن.
  - **الموصل:** تحقق Redirect URI/Scopes/Client Key/Secret؛ بناء رابط التصريح بمعاملات OAuth وPKCE الصحيحة (hex-SHA256)؛ تبادل الرمز؛ رفض `state` المعدّل؛ أخطاء OAuth بأكواد ثابتة دون أسرار؛ تدوير refresh token؛ الإلغاء؛ حقول Display API حسب الصلاحيات؛ حالات 401/429/5xx وأخطاء الشبكة.
  - **خدمة الموصل:** الحالة الابتدائية `not_configured`؛ حفظ الإعدادات مع إخفاء السر؛ تدفق OAuth كامل؛ رفض الصلاحية وعدم كفاية `user.info.basic`؛ التجديد عند انتهاء الرمز أو 401؛ رفض التجديد → `expired`؛ فشل الشبكة/حد الاستخدام دون فقدان الجلسة؛ الفصل مع/بدون نجاح الإلغاء؛ استعادة الجلسة بعد إعادة التشغيل وإعادة البذر دون شبكة؛ الجلسة التالفة؛ **عدم تنفيذ Follow/Unfollow حتى مع تعديل القدرة في قاعدة البيانات**.
  - **Loopback:** تحليل الطلب، استقبال callback حقيقي عبر مقبس محلي، صفحة النجاح، `access_denied`، 404/400 دون إغلاق المستمع، رفض العناوين غير المحلية.
  - **الواجهة:** حالة البطاقة الأولية، التحقق من الحقول ورسائل الأخطاء المترجمة، الحفظ الآمن، **تدفق OAuth كامل عبر loopback حقيقي + نقل وهمي**، الإلغاء، رفض الموافقة، `state` غير صحيح، فشل التبادل، فحص الاتصال وفشل الشبكة، الفصل مع فشل الإلغاء، إيقاف المستمع عند إغلاق النافذة، واستعادة الحالة عند إعادة فتح الصفحة.

## البناء إلى EXE والمثبّت

```powershell
# بناء كامل (اختبارات → PyInstaller → ZIP محمول → مثبّت Inno Setup)
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1

# أو خطوة بخطوة:
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean build.spec
"$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer\TikFollowManager.iss
```

- التطبيق: `dist\TikFollowManager\TikFollowManager.exe` (نافذي بدون كونسول؛ يتضمن PySide6/QtSvg/QtNetwork وSQLAlchemy وkeyring).
- المثبّت: `dist\installer\TikFollowManager-Setup-2.0.0.exe` (Inno Setup 6؛ لغة إنجليزية وعربية؛ تثبيت للمستخدم الحالي دون UAC مع خيار لجميع المستخدمين؛ إلغاء التثبيت لا يحذف البيانات من `%LOCALAPPDATA%\TikFollowManager`).
- الحزمة المحمولة: `dist\TikFollowManager-2.0.0-win64-portable.zip`.
- سكربت البناء يقبل `-SkipTests` و`-SkipZip` و`-SkipInstaller`.

## أين تُحفظ البيانات؟

- `%LOCALAPPDATA%\TikFollowManager\` (قابل للتغيير عبر `--data-dir` أو `TIKFOLLOW_DATA_DIR`):
  - `tikfollow.db` — قاعدة بيانات SQLite
  - `backups/` — النسخ الاحتياطية (والنسخ التلقائية `pre_restore_*.db` قبل كل استعادة)
  - `exports/` — ملفات التصدير (CSV/JSON)
  - `logs/tikfollow.log` — سجل التشغيل الدوّار (UTF-8؛ بدون أسرار)
- **أسرار الموصل الرسمي** (Client Secret وجلسة OAuth) في **Windows Credential Manager** تحت الخدمة `TikFollowManager` (المفاتيح `official_tiktok.client_secret` و`official_tiktok.session`) — وليست في قاعدة البيانات ولا في ملفات المشروع.
- إعدادات الموصل غير الحساسة (Client Key، Redirect URI، Scopes) في جدول `app_settings`.

## هيكل المشروع

```text
TikFollow Manager/
├── app/
│   ├── __init__.py, __main__.py, main.py, config.py, constants.py, context.py
│   ├── core/
│   │   ├── i18n.py, text_utils.py, duplicate_detector.py, account_classifier.py
│   │   ├── scoring_engine.py, search_manager.py, operation_manager.py
│   │   └── logging_setup.py            # سجل دوّار UTF-8 (جديد)
│   ├── database/ models.py, database.py, seed.py, migrations/README.md
│   ├── providers/
│   │   ├── base_provider.py, authorized_file_import.py
│   │   ├── official_connector.py     # OAuth + Display API + بيان القدرات (جديد)
│   │   ├── official_tiktok.py        # إعادة تصدير للتوافق
│   │   ├── transport.py              # نقل HTTP (جديد)
│   │   └── __init__.py
│   ├── security/
│   │   ├── credential_manager.py     # Windows Credential Manager (جديد)
│   │   └── oauth_loopback.py         # مستمع OAuth المحلي (جديد)
│   ├── services/
│   │   ├── settings_service.py, keyword_service.py, provider_service.py
│   │   ├── dashboard_service.py, operation_query_service.py, account_service.py
│   │   ├── connector_service.py      # تنسيق الموصل والصلاحيات
│   │   ├── export_service.py         # تصدير CSV/JSON (جديد)
│   │   └── backup_service.py         # نسخ احتياطي/استعادة SQLite (جديد)
│   ├── ui/
│   │   ├── main_window.py, base_page.py, widgets.py, theme.py, icons.py, formatting.py
│   │   ├── dashboard.py, discover.py, queue_page.py, auto_follow.py, auto_unfollow.py
│   │   ├── operation_history.py, settings.py, dialogs.py
│   └── resources/
├── installer/ TikFollowManager.iss     # سكربت مثبّت Inno Setup 6 (جديد)
├── scripts/ build_release.ps1          # بناء الإصدار الكامل (جديد)
├── tests/  (21 ملف اختبار — 301 اختبار)
├── docs/ PRD.md, USER_GUIDE.md, ACCEPTANCE.md, ARCHITECTURE.md, OFFICIAL_TIKTOK_API.md
├── requirements.txt, requirements-dev.txt, pytest.ini, build.spec, README.md, .gitignore
```

## حالة المشروع

- **جميع المراحل 1–5 مكتملة** ومخرجات PRD §22 متوفرة (انظر `docs/ACCEPTANCE.md` لمصفوفة القبول).
- دليل الاستخدام الكامل في [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md).
- أي تطوير مستقبلي لتنفيذ Follow/Unfollow يتطلب صلاحية رسمية موثقة من TikTok وغير متوفرة حالياً؛ حتى ذلك الحين تبقى العمليات `Unsupported`.

التفاصيل المعمارية في [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) ودراسة الواجهات الرسمية في [`docs/OFFICIAL_TIKTOK_API.md`](docs/OFFICIAL_TIKTOK_API.md).
