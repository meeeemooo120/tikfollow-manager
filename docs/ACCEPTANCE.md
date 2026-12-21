# TikFollow Manager — قائمة القبول والتسليم (المرحلة الخامسة)

> تاريخ التسليم: 2026-12-21 · الإصدار: 2.0.0 · **301 اختباراً آلياً ناجحاً** في 21 ملف اختبار.

هذه الوثيقة تربط متطلبات PRD 2.0 بالمخرجات الفعلية في المستودع والاختبارات التي تتحقق منها.

## 1. مخرجات PRD §22

| المخرج المطلوب | الحالة | المكان / الملاحظة |
|----------------|:------:|-------------------|
| مشروع Python كامل | ✅ | `app/` + `tests/` + `requirements*.txt` + `build.spec` + `scripts/` + `installer/` |
| تطبيق Windows Desktop | ✅ | PySide6؛ `dist/TikFollowManager/TikFollowManager.exe` |
| قاعدة بيانات SQLite | ✅ | 7 جداول وفق PRD §14 في `%LOCALAPPDATA%\TikFollowManager\tikfollow.db` |
| واجهة عربية وإنجليزية | ✅ | ترجمة كاملة + RTL/LTR فوري (`app/core/i18n.py`, `app/ui/main_window.py`) |
| نظام اكتشاف الحسابات | ✅ | `SearchManager` + `AuthorizedFileImportAdapter` (CSV/JSON/JSONL) — المرحلة 2 |
| نظام التصنيف والتقييم | ✅ | `AccountClassifier` + `ScoringEngine` (أوزان PRD §7) |
| نظام Auto Follow لإدارة القائمة | ✅ | `OperationManager` + `QueuePage` — المرحلة 3 (التنفيذ الفعلي `Unsupported` رسمياً) |
| نظام Auto Unfollow لإدارة القائمة | ✅ | نفس المحرك مع أسباب PRD §9.3 ونافذة السبب |
| Operation Manager | ✅ | إنشاء/إلغاء/تحديث/إزالة/إعادة تجهيز/معالجة معلّقة + منع التعارض + سجل انتقالات |
| سجل العمليات | ✅ | جدول `operation_queue` + `operation_logs` + لوحة سجل الانتقالات |
| موصل رسمي قابل للتوسعة | ✅ | `OfficialTikTokConnector` (OAuth + Display API) + `ConnectorService` + واجهة إعدادات؛ الدراسة في `docs/OFFICIAL_TIKTOK_API.md` |
| اختبارات آلية | ✅ | 301 اختبار pytest (تعمل بلا شبكة وبلا لمس Windows Credential Manager الحقيقي) |
| ملف EXE Installer | ✅ | `dist/installer/TikFollowManager-Setup-2.0.0.exe` (Inno Setup 6، عربي/إنجليزي) + حزمة محمولة `dist/TikFollowManager-2.0.0-win64-portable.zip` |
| وثائق التثبيت والاستخدام والتطوير | ✅ | `README.md` (تثبيت/تشغيل/بناء) · `docs/USER_GUIDE.md` · `docs/ARCHITECTURE.md` · `docs/OFFICIAL_TIKTOK_API.md` · `docs/ACCEPTANCE.md` |

## 2. اختبارات القبول (PRD §18)

### اختبار الاكتشاف
| المعيار | التغطية |
|---------|---------|
| إضافة كلمات البحث | `test_services.py::test_keyword_service_add_list_toggle_delete`، `test_ui.py::test_settings_keyword_crud_via_ui` |
| تشغيل البحث وإيقافه | `test_ui_discovery.py::test_run_search_from_local_file...`، `test_stop_button_cancels_running_search`، `test_search_manager.py::test_cancellation_stops_run_and_keeps_processed_results` |
| حفظ مصدر كل نتيجة | `test_search_manager.py::test_run_processes_valid_records...` (source_id + discovery_keyword)، `test_database.py` |
| عدم تكرار الحساب | `test_database.py::test_username_is_unique...`، `test_search_manager.py::test_deduplicate_flag...`، `test_existing_account_is_refreshed...` |
| عدم اختلاق البيانات غير المتاحة | `test_discovery_core.py::test_scores_use_only_available_data...`، `test_search_manager.py::test_missing_fields_are_never_invented`، `test_ui_discovery.py` (قيم «—») |

### اختبار Auto Follow
| المعيار | التغطية |
|---------|---------|
| إضافة الحساب إلى القائمة | `test_operation_manager.py::test_add_follow_without_authorization...`، `test_ui_operations.py::test_discover_add_follow_button...` |
| منع التكرار | `test_duplicate_same_queue_is_rejected_until_entry_removed`، واجهة: رسالة `already_in_queue` |
| حالة Unsupported عند غياب الصلاحية | `test_add_follow_without_authorization...`، جميع اختبارات واجهة القوائم |
| فتح صفحة الحساب | `test_ui_operations.py::test_queue_search_filter_refresh_open_and_remove` (لا تغيير في البيانات ولا سجل) |
| عدم تسجيل نجاح غير حقيقي | `test_execution_requires_trusted_confirmation` (6 حالات)، `test_connector_never_executes_follow...` |

### اختبار Auto Unfollow
| المعيار | التغطية |
|---------|---------|
| إضافة الحساب للقائمة | `test_add_unfollow_requires_reason_and_stores_it`، `test_discover_add_unfollow_uses_selected_reason` |
| منع التعارض مع Follow Queue | `test_other_queue_conflict_for_prepared_operations`، `test_active_operation_in_other_queue_blocks_until_cancelled`، `test_discover_conflict_prevents_adding_to_other_queue` |
| تسجيل سبب الإضافة | `test_add_unfollow_requires_reason...` (رمز معياري أو نص مخصص)، نافذة السبب `test_unfollow_reason_dialog...` |
| عدم التنفيذ دون صلاحية | كل العمليات تبقى `unsupported`؛ `test_connector_never_executes_follow_or_unfollow...` |
| فتح صفحة الحساب | نفس آليات فتح الحساب اليدوي في صفحة Auto Unfollow |

### اختبار Operation Manager
| المعيار | التغطية |
|---------|---------|
| تسجيل كل عملية | `test_operation_manager.py` (فحص `operation_logs` في كل اختبار) |
| تسجيل انتقالات الحالة | `test_execution_requires_trusted_confirmation`، `test_cancel_rules_and_history`، `test_refresh_operation_status_transitions` |
| إلغاء العملية قبل التنفيذ | `test_cancel_rules_and_history`، `test_ui_operations.py::test_queue_cancel_active_rows...` |
| عدم تحويل Unsupported إلى Succeeded | `test_refresh_operation_status_transitions` (يتطلب صلاحية + منفّذ + تأكيد موثوق)، `test_connector_never_executes...` |
| معالجة الأخطاء دون فقدان السجلات | `test_refresh_marks_session_expired...`، `test_check_connection_records_network...`، `test_partial_adapter_error...` (الاكتشاف) |

### اختبار الأمان (PRD §18 + §12)
| المعيار | التغطية |
|---------|---------|
| لا كلمات مرور مخزنة كنص واضح | `test_security_delivery.py::test_database_schema_contains_no_password_or_token_columns`، `test_secrets_never_reach_database_logs_exports_or_backups` |
| لا رموز وصول في السجلات | `test_secrets_never_reach_database_logs_exports_or_backups` (يفحص ملف السجل السفلي والتصدير والنسخة الاحتياطية)، `test_logging_setup.py` |
| لا آليات لتجاوز حماية المنصة | `test_application_source_has_no_automation_captcha_or_private_api_markers`، `test_requirements_contain_no_browser_automation...` |
| لا عمليات غير مصرح بها | `test_official_connector_source_only_references_tiktok_official_hosts`، `test_connector_transport_only_contacts_documented_official_endpoints`، `test_connector_never_executes_follow_or_unfollow...` |
| حفظ الأسرار في Windows Credential Manager | `test_credential_manager.py` (خدمة `TikFollowManager`، عدم ظهور القيم في `repr`/الأخطاء) |
| حماية تصدير CSV من حقن الصيغ | `test_export_service.py::test_csv_safe_neutralises_formula_prefixes` |

## 3. متطلبات النسخة الأولى MVP (PRD §20)

1. واجهة Windows Desktop — ✅
2. دعم العربية والإنجليزية (RTL/LTR) — ✅
3. لوحة Dashboard — ✅
4. إدارة كلمات البحث — ✅
5. محرك اكتشاف قابل لإضافة مصادر موثوقة — ✅ (`BaseProvider` + محوّل محلي؛ الموصل الرسمي لا يدعم الاكتشاف)
6. حفظ الحسابات في SQLite — ✅
7. إزالة التكرار — ✅ (كاشف داخلي + قيد فريد في قاعدة البيانات)
8. تصنيف وتقييم الحسابات — ✅
9. صفحة Auto Follow — ✅
10. صفحة Auto Unfollow — ✅
11. إدارة قوائم الانتظار (بحث/تصفية/تحديد متعدد/إلغاء/إزالة/إيقاف مؤقت) — ✅
12. سجل العمليات + سجل الانتقالات — ✅
13. حالات Unsupported عند غياب الصلاحيات — ✅
14. فتح صفحات الحسابات يدوياً — ✅
15. تصدير البيانات — ✅ (`ExportService` + بطاقة التصدير)
16. النسخ الاحتياطي — ✅ (`BackupService` + بطاقة النسخ/الاستعادة)
17. إنشاء ملف EXE — ✅ (PyInstaller + مثبّت Inno Setup + ZIP محمول)

## 4. أوامر التحقق وإعادة البناء

```powershell
# 1) الاختبارات (301 اختباراً)
.\.venv\Scripts\python.exe -m pytest

# 2) بناء كامل: اختبارات → PyInstaller → ZIP محمول → مثبّت Inno Setup
powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1

# 3) المخرجات
#    dist\TikFollowManager\TikFollowManager.exe
#    dist\TikFollowManager-2.0.0-win64-portable.zip
#    dist\installer\TikFollowManager-Setup-2.0.0.exe
```

## 5. حدود معروفة (شفافية)

- **تنفيذ Follow/Unfollow الفعلي غير مفعّل** ولا يمكن تفعيله لأن واجهات TikTok الرسمية لا توفّر نقطة نهاية أو صلاحية لذلك؛ العمليات تبقى `Unsupported` ولا يوجد أي التواء على هذا القيد.
- **الاكتشاف** يعتمد على ملف بيانات محلي مصرح باستخدامه (لا scraping ولا أتمتة متصفح)؛ لا يدّعي التطبيق شمولية البحث في TikTok.
- **الموصل الرسمي** لم يُختبر ضد خوادم TikTok الحية لعدم توفر بيانات اعتماد مطوّر حقيقية؛ مُختبر كاملاً بطبقة نقل وهمية + مستمع loopback حقيقي. يتطلب تطبيق TikTok for Developers خاصاً بالمستخدم (Login Kit + Display API) وصلاحية `user.info.basic` على الأقل.
- مثبّت Windows غير موقّع رقمياً (لا يوجد شهادة توقيع كود في بيئة التطوير)؛ قد يظهر تحذير SmartScreen عند التشغيل على جهاز آخر.
- الحد الأقصى للتصدير/النسخ الاحتياطي هو حجم البيانات المحلية الفعلية (لا قيود مصطنعة)؛ ملفات CSV تُفتح بترميز UTF-8 مع BOM.
