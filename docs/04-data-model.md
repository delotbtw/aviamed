# 04. Модель данных

*Черновик v0.2, 28.12.2026. СУБД: PostgreSQL. Все таблицы имеют `id`, `created_at`, `updated_at`, если не указано иное.*

Поля, помеченные **[шифр.]**, хранятся зашифрованными (см. 08, раздел 5.1). По ним нельзя искать, сортировать и сравнивать, кроме проверки на пустоту.

## 1. Пользователи

**users**
| Поле | Описание |
|---|---|
| id | Первичный ключ |
| email | Уникальный, логин |
| password_hash | Хэш пароля |
| role | admin / registrar / doctor / sports_doctor / director / athlete / coach |
| last_name, first_name, middle_name | ФИО |
| phone | Телефон **[шифр.]** |
| is_active | Признак активности |
| last_login_at | Время последнего входа |

**athlete_profiles** (1:1 с users)
| Поле | Описание |
|---|---|
| user_id | PK, FK users |
| birth_date | Дата рождения **[шифр.]** |
| sex | Пол |
| faculty, study_group | Факультет, группа |
| course | Курс, 1–6 |
| branch | Филиал |
| sport_id | FK sports |
| training_stage | Этап подготовки (enum) |
| registry_number | Реестровый номер спортсмена (при наличии) |
| health_group | Группа здоровья I–IV (хранится как 1–4), может быть пустой **[шифр.]** |
| coach_id | FK users (тренер) |
| lab_code | Лабораторный код **[шифр.]** |
| lab_code_hash | Отпечаток лабораторного кода для поиска (индекс) |
| identity_hash | Отпечаток ФИО и даты рождения для сопоставления (индекс) |
| approval_status | Статус одобрения регистрации (enum) |
| approved_by, approved_at | Кто и когда одобрил регистрацию |
| mai_subject | Идентификатор в ЛК МАИ, уникальный; пусто, если спортсмен не входил через ЛК МАИ |

**coach_profiles** (1:1 с users): `user_id`, `sport_id`.

**doctor_profiles** (1:1 с users): `user_id`, `specialty_id`, `cabinet`. Право выдавать заключения задаётся ролью `sports_doctor`, отдельного флага нет.

**staff_profiles** (необязательно, для регистратуры и админа): `user_id`, должность, рабочее место.

**coach_roster** (список тренера; одна строка на спортсмена у тренера)
| Поле | Описание |
|---|---|
| coach_id | FK users (тренер) |
| last_name, first_name, middle_name | ФИО |
| birth_date | Дата рождения **[шифр.]** |
| identity_hash | Отпечаток ФИО и даты рождения (индекс); уникален в паре с `coach_id` |
| study_group | Группа |
| athlete_id | FK users; заполняется, когда спортсмен зарегистрирован; уникален |

## 2. Справочники (фиксированные)

| Таблица | Поля |
|---|---|
| sports | id, название |
| specialties | id, название |
| exam_types | id, code, название, specialty_id (может быть пустым), вид (приём / лаборатория / функциональная диагностика / нагрузочный тест), result_template (поля формы результата: key, label, unit, kind, required, min, max, options для выбора из списка; JSONB) |
| exam_programs | id, code (base / umo / short), название, срок действия в месяцах |
| exam_program_items | program_id, exam_type_id, is_required, position (порядок шага) |

Программы base и umo — полные по приказу 484н; short — короткий маршрут из пяти шагов (терапевт, кардиолог, ЭКГ, анализы, нагрузочный тест). Программа, по которой открывается дело при подтверждении спортсмена, задаётся настройкой `route_program` (значения short, umo; по умолчанию short).

Наполнение справочников — в [06-exam-programs.md](06-exam-programs.md).

## 3. Процесс

**medical_cases** (дело на обследование)
| Поле | Описание |
|---|---|
| athlete_id | FK users |
| program_id | FK exam_programs |
| status | Статус (см. 05), в том числе `awaiting_approval` (ожидает утверждения) |
| opened_by | Кто открыл |
| opened_at, closed_at | Даты |
| valid_until | Срок действия результата |
| version | Версия для защиты от одновременных правок (оптимистичная блокировка) |

**examinations** (шаг маршрута: осмотр, анализ или нагрузочное тестирование, одна строка на попытку)
| Поле | Описание |
|---|---|
| case_id | FK medical_cases |
| exam_type_id | FK exam_types |
| doctor_id | FK users, может быть пустым |
| appointment_id | FK appointments |
| status | pending (не пройдено) / done (пройдено) / additional (требует дополнительного обследования) |
| is_required | Обязательный шаг программы |
| position | Порядок шага в маршруте |
| attempt | Номер попытки шага, с 1 |
| is_current | Текущая попытка шага |
| result | норма / отклонение / противопоказание **[шифр.]** |
| findings | Текст заключения врача по осмотру **[шифр.]** |
| indicators | Значения показателей по `result_template` **[шифр.]** (JSON) |
| lab_code | Шифр анализа, по которому внесены показатели **[шифр.]** |
| performed_at | Когда проведён |

Повторный результат после статуса `additional` — новая строка с `attempt + 1` и статусом `pending`; предыдущая попытка получает `is_current = false` и остаётся в истории. Одна текущая попытка на шаг обеспечивается частичным уникальным индексом `uq_examinations_current` по (`case_id`, `exam_type_id`) при `is_current`.

**stress_tests** (1:1 с examination)
| Поле | Описание |
|---|---|
| examination_id | FK examinations, уникален |
| protocol | Тип пробы (enum) |
| hr_rest, hr_peak | ЧСС в покое, на пике **[шифр.]** |
| hr_rec_1m, hr_rec_3m | ЧСС через 1 и 3 минуты восстановления **[шифр.]** |
| bp_before, bp_after | АД до и после **[шифр.]** |
| spo2_min | Минимальный SpO₂ **[шифр.]** |
| power_w, duration_s | Мощность, длительность **[шифр.]** |
| pwc170 | Показатель PWC170 **[шифр.]** |
| borg_score | Субъективная нагрузка по шкале Борга **[шифр.]** |
| ecg_note | Заключение по ЭКГ **[шифр.]** |
| vo2max | Только при газоанализе **[шифр.]** |

**conclusions** (1:1 с medical_cases)
| Поле | Описание |
|---|---|
| number | Номер медицинского заключения, уникален; FK health_certificates.number |
| case_id | Уникальный, FK |
| doctor_id | Кто выдал (врач по спортивной медицине); должность берётся из его профиля |
| decision | допущен / допущен с ограничениями / не допущен |
| admitted_training, admitted_competitions, admitted_physical_events, admitted_gto | К чему допущен (да/нет по каждому пункту формы) |
| event_name, sport_discipline | Название мероприятия, спортивная дисциплина (при наличии) |
| restrictions_term | Срок ограничений **[шифр.]** |
| restrictions | Описание ограничений **[шифр.]** |
| issued_at, valid_until | Дата выдачи, действительно до (не более года; при отказе пусто) |

Поля соответствуют форме медицинского заключения (приложение 2 к приказу 484н) и используются при генерации PDF. Наименование и адрес медцентра для шапки хранятся в настройках приложения; ОГРН в образцы не ставится.

**health_certificates** (справка 086/у, 1:1 с medical_cases)
| Поле | Описание |
|---|---|
| case_id | Уникальный, FK |
| status | awaiting (на согласовании) / returned (на дообследовании) / approved (согласована) |
| number | Учётный номер `ГГГГ-NNNNNN`, выдаётся при согласовании |
| health_group, physical_group, return_comment | Группа здоровья, медицинская группа, комментарий директора **[шифр.]** |
| approved_by, approved_at | Кто и когда согласовал |

**certificate_journal**, **admission_journal** (журналы справок и допусков): общий `number`, дата осмотра, ФИО, дата рождения **[шифр.]**, группы и примечание **[шифр.]**, ФИО врача, категория. Обе записи создаются в одной транзакции с решением о допуске. **record_counters**: последний номер за год.

## 4. Расписание

**slots**: `doctor_id`, `start_at`, `end_at`, `status` (free / booked / closed). Слоты одного врача не пересекаются (exclusion constraint `ex_slots_no_overlap`, расширение `btree_gist`); он же гарантирует уникальность пары (doctor_id, start_at), отдельного уникального ограничения нет, `end_at > start_at`; частичный индекс `ix_slots_free_start_at` по свободным слотам.

**appointments**: `slot_id` (уникален среди неотменённых записей: частичный индекс `uq_appointments_slot_active`), `athlete_id`, `case_id`, `exam_type_id` (шаг маршрута, к которому относится запись), `status`, `created_by`, `updated_by`, `created_at`, `cancelled_at`.

Уникальность `slot_id` среди неотменённых записей гарантирует на уровне БД, что на один слот записан один человек, даже при одновременных запросах. Одна активная запись (статус `booked` или `arrived`) на шаг дела гарантируется частичным уникальным индексом `uq_appointments_step_active` по (`case_id`, `exam_type_id`).

## 5. Согласия

**consents**
| Поле | Описание |
|---|---|
| user_id | FK users |
| consent_type | Тип согласия |
| paper_number | Номер бумажного согласия (оригинал хранится в медцентре) |
| signed_at | Дата подписания бумажного согласия |
| revoked_at | Дата отзыва (если был) |
| accepted_at | Время онлайн-принятия текста (если согласие дано в системе) |
| text_version | Версия текста согласия, который принят |
| representative_name | ФИО представителя, если согласие даёт представитель **[шифр.]** |

Номер бумажного согласия и дата заполняются вместе. Номер уникален среди действующих (не отозванных) согласий одного типа. В системе хранятся номер и дата, сканы не загружаются. Оригинал остаётся у оператора (медцентра).

## 6. Служебные таблицы

| Таблица | Поля |
|---|---|
| status_history | entity_type, entity_id, from_status, to_status, changed_by, changed_at, comment |
| audit_log | user_id, action, entity_type, entity_id, ip, created_at |
| refresh_tokens | user_id, token_hash (уникален), expires_at, revoked_at, user_agent, created_at |

## 7. Ограничения целостности

- Перечисления (роль, статусы, решение) оформляем типом Enum и проверкой на уровне БД.
- Внешние ключи с явным поведением при удалении; пользователей не удаляем физически, а деактивируем.
- Одно активное (не завершённое, не отменённое и не истёкшее) дело на спортсмена по одной программе.
- Одно заключение на дело.
- Одна текущая попытка на шаг дела; одна активная запись (`booked` или `arrived`) на шаг дела.
- Зашифрованные поля не участвуют в поиске и сортировке. Для поиска по ФИО с датой рождения и по лабораторному коду используются отпечатки (`identity_hash`, `lab_code_hash`).
- Индексы: по `athlete_id`, `status`, `doctor_id`, `start_at`, а также по отпечаткам.
- `created_by` / `updated_by` в бизнес-таблицах для отслеживания авторства.

## 8. Миграции

Версионирование схемы через Alembic. Любое изменение схемы — только через миграцию.

## 9. 14 сущностей и таблицы БД

| № | Сущность | Таблицы и поля |
|---|---|---|
| 1 | Карточка спортсмена | `users` (ФИО, `phone`), `athlete_profiles` (`birth_date`, `course`, `faculty` — институт, `study_group`, `sport_id`, `branch` — филиал, `coach_id`, `lab_code`, `lab_code_hash`, `approval_status`) |
| 2 | Группа и список тренера | `coach_roster`; секция — `coach_profiles.sport_id` |
| 3 | Анкета и согласия | `athlete_profiles` и `consents` (`accepted_at`, `text_version`, `paper_number`, `signed_at`, `representative_name`) |
| 4 | Справочник специальностей и исследований | `specialties`, `exam_types` (`result_template`), `exam_programs`, `exam_program_items` |
| 5 | Окно приёма и запись | `slots`, `appointments` (`exam_type_id`, `case_id`) |
| 6 | Заключение врача | `examinations` (`result`, `findings`, `indicators`, `attempt`, `performed_at`) |
| 7 | Результат обследования | `examinations` вида lab (`lab_code`, `indicators`), `stress_tests` |
| 8 | Справка 086/у | `health_certificates` |
| 9 | Решение о допуске | `conclusions` |
| 10 | Журнал учёта справок | `certificate_journal` |
| 11 | Журнал спортивных допусков | `admission_journal` |
| 12 | Групповой лист допуска | отдельной таблицы нет: выборка из `athlete_profiles` и `conclusions` |
| 13 | Пользователь и роль | `users` (`email`, `password_hash`, `role`) |
| 14 | Журнал действий | `audit_log`; переходы статусов — `status_history` |

Маршрут хранится в `medical_cases` (дело) и `examinations` (шаги). Учётный номер един: `health_certificates.number`, он же `conclusions.number` и номер в обоих журналах.
