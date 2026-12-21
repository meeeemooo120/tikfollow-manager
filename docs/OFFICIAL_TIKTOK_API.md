# واجهات TikTok الرسمية — دراسة الصلاحيات الفعلية (المرحلة الرابعة)

> **تاريخ مراجعة الوثائق:** 2026-12-21 (صفحات TikTok for Developers المشار إليها أدناه تحمل تواريخ تحديث نوفمبر 2026).
> **الخلاصة:** واجهات TikTok الرسمية المتاحة للمطورين **لا توفّر** بحثاً عاماً/اكتشافاً للحسابات، ولا قراءة حسابات الآخرين، ولا تنفيذ **Follow** أو **Unfollow**. المتاح رسمياً هو تسجيل الدخول (Login Kit) وقراءة الملف الشخصي **للمستخدم الذي منح الصلاحية فقط** (Display API). لذلك يقتصر الموصل الرسمي في TikFollow Manager على OAuth + قراءة الملف الشخصي للمستخدم المصرح به، وتبقى بقية القدرات `Unsupported`.

## 1. المصادر الرسمية التي تمت مراجعتها

| الموضوع | الصفحة الرسمية |
|--------|----------------|
| Login Kit — Desktop (OAuth + PKCE + Redirect URI) | https://developers.tiktok.com/doc/login-kit-desktop/ |
| إدارة رموز الوصول (Token lifecycle / rotation / storage) | https://developers.tiktok.com/doc/oauth-user-access-token-management |
| الحصول على رمز الوصول (Token endpoint) | https://developers.tiktok.com/doc/oauth-get-a-user-access-token |
| تجديد رمز الوصول (Refresh endpoint) | https://developers.tiktok.com/doc/oauth-refresh-a-user-access-token |
| إلغاء رمز الوصول (Revoke endpoint) | https://developers.tiktok.com/doc/oauth-revoke-a-user-access-token |
| Display API — Get User Info | https://developers.tiktok.com/doc/tiktok-api-v2-get-user-info/ |
| معالجة أخطاء API v2 | https://developers.tiktok.com/doc/tiktok-api-v2-error-handling |

## 2. منتجات TikTok الرسمية: هل توفّر ما يحتاجه التطبيق؟

| المنتج الرسمي | الغرض الرسمي | اكتشاف حسابات / بحث عام | قراءة حسابات الآخرين | Follow / Unfollow |
|---------------|--------------|:----------------------:|:--------------------:|:-----------------:|
| **Login Kit** | تسجيل دخول المستخدم عبر TikTok (OAuth 2.0 + PKCE) | ✗ | ✗ | ✗ |
| **Display API** | بيانات الملف الشخصي الأساسية **للمستخدم المصرح به** (`/v2/user/info/`) وفيديوهاته | ✗ | ✗ | ✗ |
| **Content Posting API** | نشر المحتوى إلى TikTok | ✗ | ✗ | ✗ |
| **Share Kit / Embed** | مشاركة المحتوى وتضمين الفيديو | ✗ | ✗ | ✗ |
| **Research API** | أدوات بحثية لحسابات باحثين معتمدين (استعلام فيديوهات/تعليقات/معلومات مستخدمين ضمن برنامج أكاديمي) — لا توفّر متابعة/إلغاء متابعة | جزئي وبشروط أكاديمية خاصة، وليس ضمن هذا التطبيق | ضمن برنامج منفصل غير مفعّل هنا | ✗ |
| **Data Portability API** | نقل بيانات المستخدم المصرح به | ✗ | ✗ | ✗ |
| **TikTok for Business / Commercial Content API** | إعلانات وأدوات أعمال | ✗ | ✗ | ✗ |

**نتيجة المراجعة:** لا يوجد في أي من واجهات TikTok الرسمية العامة نقطة نهاية أو صلاحية (scope) لتنفيذ متابعة أو إلغاء متابعة، ولا للبحث الشامل عن الحسابات. أي كود يدّعي ذلك سيكون محاكاة متصفح أو واجهات غير موثقة — وهي ممنوعة صراحةً في PRD §4.2 و§12 و§21.

## 3. التفاصيل الرسمية المعتمدة في التنفيذ

### 3.1 Login Kit for Desktop (OAuth 2.0 + PKCE)

- صفحة التصريح: `https://www.tiktok.com/v2/auth/authorize/`
  - معاملات الاستعلام: `client_key`, `response_type=code`, `scope`, `redirect_uri`, `state`, `code_challenge`, `code_challenge_method=S256`.
- **PKCE إلزامي لتطبيقات سطح المكتب:**
  - `code_verifier`: سلسلة عشوائية عالية العشوائية من `[A-Za-z0-9-._~]` بطول 43–128.
  - `code_challenge`: حسب دليل TikTok لسطح المكتب = **ترميز hex لـ SHA-256(code_verifier)** (`CryptoJS.SHA256(code_verifier).toString(Hex)`).
  - `code_challenge_method=S256`، ويُرسل `code_verifier` عند تبادل الرمز. (تم تنفيذ ذلك حرفياً في `app/providers/official_connector.py`.)
- **قواعد Redirect URI لتطبيقات سطح المكتب (رسمية):**
  - مطلق ويبدأ بـ `http` أو `https`، وأقل من 512 حرفاً، بدون معاملات أو fragment.
  - المضيف يجب أن يكون `localhost` أو `127.0.0.1` فقط، ويجب أن يحتوي على **رقم منفذ** (يُسمح بـ `*` عند التسجيل).
  - أمثلة: `http://localhost:3455/callback/`، `http://127.0.0.1:*/callback/`.
  - **في هذا التطبيق:** المستمع المحلي يستخدم HTTP فقط على `127.0.0.1` مع منفذ صريح؛ لذلك يرفض الموصل `https` ويرشد المستخدم إلى استخدام `http://127.0.0.1:PORT/callback` أو `http://localhost:PORT/callback`. يجب أن يطابق العنوان المُسجَّل في تطبيق TikTok حرفياً.
- **استجابة إعادة التوجيه:** `code`, `scopes`, `state`, أو `error`/`error_description`. يتم التحقق من `state` (مقارنة ثابتة الزمن) قبل أي طلب شبكي.

### 3.2 نقاط النهاية

| العملية | الطريقة | العنوان | المحتوى |
|---------|---------|---------|---------|
| تبادل رمز التصريح | POST | `https://open.tiktokapis.com/v2/oauth/token/` | `application/x-www-form-urlencoded`: `client_key`, `client_secret`, `code`, `grant_type=authorization_code`, `redirect_uri`, `code_verifier` |
| تجديد رمز الوصول | POST | `https://open.tiktokapis.com/v2/oauth/token/` | `client_key`, `client_secret`, `grant_type=refresh_token`, `refresh_token` |
| إلغاء الرمز | POST | `https://open.tiktokapis.com/v2/oauth/revoke/` | `client_key`, `client_secret`, `token` (رمز الوصول) |
| قراءة الملف الشخصي للمستخدم المصرح به | GET | `https://open.tiktokapis.com/v2/user/info/?fields=...` | ترويسة `Authorization: Bearer <access_token>` |

**استجابة رمز الوصول:** `access_token`, `expires_in`, `refresh_token`, `refresh_expires_in`, `open_id`, `scope`, `token_type` (`Bearer`).

### 3.3 أعمار الرموز وتدويرها

- رمز الوصول صالح نحو **ساعتين** (`expires_in`)، ورمز التجديد نحو **180 يوماً** (`refresh_expires_in`).
- **تدوير refresh token:** كل عملية تجديد ناجحة تُعيد `refresh_token` جديداً وتُبطل القديم فوراً؛ يجب حفظ الأحدث. تم تنفيذ ذلك (يحل الجديد محل القديم في مخزن الاعتماد).
- عند فشل التجديد (رفض TikTok للرمز) تُعلَّم الجلسة منتهية محلياً ويُطلب من المستخدم تسجيل الدخول مجدداً.
- عند فصل الموصل: يُستدعى `/v2/oauth/revoke/` (أفضل جهد) ثم تُحذف الرموز محلياً في كل الأحوال.

### 3.4 الصلاحيات (Scopes) وحقول Display API

| Scope | الحقول المتاحة من `/v2/user/info/` |
|-------|-------------------------------------|
| `user.info.basic` | `open_id`, `union_id`, `avatar_url`, `display_name` |
| `user.info.profile` | `bio_description`, `profile_deep_link`, `is_verified`, `username` |
| `user.info.stats` | `follower_count`, `following_count`, `likes_count`, `video_count` |

- جميع هذه الصلاحيات خاصة **بالمستخدم الذي أذن للتطبيق**؛ لا يوجد أي scope لقراءة حساب طرف ثالث أو البحث عن الحسابات.
- التطبيق يطلب `user.info.basic` افتراضياً (ويمكن إضافة `user.info.profile` و`user.info.stats` من إعدادات الموصل)، ويبني قائمة `fields` المرسلة إلى Display API من الصلاحيات الممنوحة فعلاً فقط.

### 3.5 الأخطاء المحدّدة رسمياً (API v2)

- بنية خطأ API: `error: {code, message, log_id}`. أكواد مهمة: `ok`، `access_token_invalid` (401 → تجديد ثم إعادة محاولة واحدة)، `scope_not_authorized` / `scope_permission_missed` (401/400 → صلاحية غير ممنوحة)، `rate_limit_exceeded` (429)، `internal_error` (500).
- بنية خطأ OAuth: `{error, error_description, log_id}`.
- الموصل يترجم كل ذلك إلى **أكواد ثابتة** (`authentication_expired`, `insufficient_scope`, `rate_limited`, `api_error`, `token_exchange_failed`, `token_refresh_failed`, `revoke_failed` …) يعرضها الواجهة مترجمة، ولا يضمّن الرموز أو الأسرار أو جسم الاستجابة في الرسائل أو السجلات.

## 4. مصفوفة القدرات الناتجة للموصل الرسمي

| القدرة | الحالة في TikFollow Manager | التبرير |
|--------|------------------------------|---------|
| `discover_accounts` | **غير مدعومة دائماً** | لا توجد واجهة رسمية عامة للبحث/الاكتشاف. الاكتشاف في التطبيق يعتمد على محوّل الملف المحلي المصرح به. |
| `read_account` | **مدعومة ومصرح بها فقط** عند وجود جلسة OAuth متحققة تمنح `user.info.basic` | تُقرأ فقط بيانات صاحب الحساب المصرح به من `/v2/user/info/`؛ لا تُقرأ حسابات أخرى. |
| `follow` | **غير مدعومة دائماً** | لا توجد صلاحية أو نقطة نهاية رسمية لتنفيذ المتابعة. العمليات تبقى `Unsupported`. |
| `unfollow` | **غير مدعومة دائماً** | لا توجد صلاحية أو نقطة نهاية رسمية لإلغاء المتابعة. العمليات تبقى `Unsupported`. |

`ConnectorService.executor_for(operation_type)` يعيد `None` دائماً؛ لذلك حتى لو أعلنت قاعدة البيانات خطأً أن `follow` مصرح بها، لا يستطيع `OperationManager` تسجيل نجاح (يبقى `awaiting_authorized_provider` ولا يُسجَّل أي تنفيذ). هذا مُختبر في `tests/test_connector_service.py`.

## 5. ما نُفّذ في الكود

| الملف | الدور |
|-------|-------|
| `app/providers/transport.py` | نقل HTTP عبر مكتبة Python القياسية (`urllib`)؛ لا يسجّل الرؤوس/المحتوى ولا يضمّنها في الأخطاء. قابل للاستبدال بمحوّل وهمي في الاختبارات. |
| `app/security/credential_manager.py` | `CredentialManager` + `KeyringCredentialStore` (Windows Credential Manager عبر `keyring`) + `InMemoryCredentialStore` للاختبارات. يخزّن `client_secret` و`session` (رموز OAuth) فقط، ولا يضعها في `app_settings` ولا في السجلات. |
| `app/providers/official_connector.py` | `OfficialTikTokConnector`: بناء رابط التصريح (PKCE hex-SHA256)، تبادل الرمز، التجديد مع التدوير، الإلغاء، قراءة الملف الشخصي، وتحويل الأخطاء إلى أكواد ثابتة. وكذلك بيان القدرات `OfficialTikTokProvider` (كل شيء غير مدعوم افتراضياً). |
| `app/security/oauth_loopback.py` | مستمع callback محلي على `127.0.0.1:PORT` فقط، مسار مطابق للـ Redirect URI، يستقبل طلباً واحداً صالحاً ويرد بصفحة HTML ثم يغلق الاستماع؛ محلّل طلب نقي قابل للاختبار. |
| `app/services/connector_service.py` | تنسيق الإعدادات والاعتماد والجلسة: `save_config` مع تحقق كامل، `start_oauth`, `complete_oauth`, `check_connection` (تجديد عند الحاجة + إعادة محاولة واحدة عند 401)، `disconnect` (إلغاء أفضل جهد + حذف محلي)، و`sync_capabilities` الذي يحدّث `provider_capabilities` و`data_sources`. |
| `app/ui/settings.py` | بطاقة «الموصل الرسمي»: حالة الاتصال، الحساب المصرح به، الصلاحيات الممنوحة، انتهاء الرمز؛ حقول Client Key/Secret/Redirect/Scopes؛ أزرار حفظ، تسجيل الدخول عبر TikTok (يفتح المتصفح ويستمع للـ loopback)، إلغاء الانتظار، فحص الاتصال، وفصل الموصل. العمليات الشبكية في خيط خلفي. |
| `app/context.py` | يربط `ConnectorService` ويمرّر `executor_for` إلى `OperationManager`. |

### تدفق تسجيل الدخول

1. المستخدم يُدخل `Client Key` و`Client Secret` (وربما `user.info.profile/stats`) و`Redirect URI` مطابقاً لتطبيق TikTok الخاص به ثم «حفظ الإعدادات».
2. «تسجيل الدخول عبر TikTok» → توليد `state` و`code_verifier` (64 حرفاً) و`code_challenge = hex(SHA256(verifier))` → فتح `https://www.tiktok.com/v2/auth/authorize/...` في متصفح النظام → تشغيل مستمع محلي على `127.0.0.1:PORT/path`.
3. بعد موافقة المستخدم يعيد TikTok التوجيه إلى `redirect_uri` مع `code` و`state` → يتحقق الموصل من `state` → يتبادل الرمز عبر `/v2/oauth/token/` (مع `code_verifier`) → يقرأ `/v2/user/info/` (أفضل جهد) → يحفظ الجلسة في Windows Credential Manager → يحدّث القدرات الفعلية.
4. «فحص الاتصال» يقرأ الملف الشخصي (ويجدد الرمز تلقائياً عند الانتهاء أو عند 401) لتأكيد أن الاتصال ما زال صالحاً.
5. «فصل الموصل» يستدعي `/v2/oauth/revoke/` (أفضل جهد) ثم يحذف الجلسة محلياً؛ يبقى Client Key/Secret لحين تغييرهما.

## 6. متطلبات التشغيل الفعلي (خارج نطاق هذا المستودع)

- إنشاء تطبيق على [TikTok for Developers](https://developers.tiktok.com/) وتفعيل **Login Kit** (Desktop) و**Display API**، والحصول على `Client Key` و`Client Secret` بعد مراجعة TikTok.
- تسجيل Redirect URI من نوع `http://127.0.0.1:PORT/callback` (منفذ حر على جهاز المستخدم؛ الافتراضي في التطبيق `http://localhost:8765/callback` — استخدم `127.0.0.1` إن لم يُحلّ `localhost` بشكل صحيح).
- إدخال القيم في **الإعدادات → الموصل الرسمي** ثم تسجيل الدخول.

> **ملاحظة صدق:** لا تتوفر في بيئة تطوير هذا المشروع بيانات اعتماد تطبيق TikTok حقيقية، لذلك **لم يتم اختبار تدفق OAuth ضد خوادم TikTok الحية**. تم اختبار كل الشيفرة بطبقة نقل وهمية + مستمع loopback حقيقي على `127.0.0.1`، مع التحقق من أن الطلبات تطابق نقاط النهاية والصيغ الرسمية أعلاه. عند إدخال بيانات اعتماد حقيقية سيعمل التدفق دون تعديل كود (مع مراعاة أن مراجعة TikTok قد تفرض صلاحيات معينة على التطبيق).

## 7. ما لم يُنفَّذ عمداً

- **اكتشاف الحسابات عبر TikTok الرسمي:** غير متاح رسمياً.
- **قراءة حسابات المستخدمين الآخرين:** غير متاحة رسمياً.
- **تنفيذ Follow / Unfollow أو جدولتهما آلياً:** غير متاح رسمياً؛ العمليات تبقى `Unsupported`.
- **Browser Automation / Private APIs / CAPTCHA Bypass / تخزين كلمات المرور:** ممنوعة في PRD وغير موجودة في الكود.
