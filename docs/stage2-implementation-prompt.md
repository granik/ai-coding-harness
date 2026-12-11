# Промпт для реализации Stage 2

Скопируй текст ниже целиком в coding agent, работающий в корне этого репозитория.

---

Ты работаешь в репозитории локального coding harness на Python. Требуется закончить Stage 2 учебного проекта, развив существующее приложение Stage 1. Не ограничивайся планом, аудитом или макетом: изучи код, реализуй функции, добавь автоматические проверки, обнови документацию и подготовь воспроизводимую демонстрацию. Работай до завершения всех пунктов ниже и сообщи точные результаты.

## Источники требований и исходное состояние

- `stage_1.pdf` описывает уже выполненный Stage 1. Его поведение является обязательной регрессией.
- `stage_2.pdf` является полным источником требований этой работы. Выполни требования Stage 2, включая разделы What to build, Tests to include, Prepare the acceptance check и Delivery 2 checklist.
- До изменений прочитай оба PDF, `README.md`, `docs/architecture.md`, `docs/demo-script.md`, все файлы `coding_harness/`, `tests/`, TOML-конфиги, Makefile и проект `vendor/cosmic-python/`.
- В рабочем дереве могут быть изменения пользователя, в том числе `README.md`, и неотслеживаемые PDF. Не перезаписывай и не удаляй их. Сначала изучи `git status`; сохраняй существующие изменения и встраивай документационные изменения аккуратно.
- Stage 1 уже реализует Python CLI, Ollama и scripted model, строгую проверку инструментов, файловые операции в disposable copy, ограничение разрешённых путей, проверку start commit, ограниченные команды и вывод, Docker backend, счётчики действий/ошибок/retries, edit–test–fix loop, независимую финальную верификацию, JSON trace/report и тесты. Сохрани совместимость существующих CLI-команд, TOML-конфигов, tool-схем, report/trace и Stage 1 сценариев.
- Текущий код находится в `coding_harness/`: `cli.py` — argparse и вывод, `controller.py` — цикл модели/инструментов/проверок, `config.py` — доверенный TOML и лимиты, `workspace.py` — копирование, путь, снимки и diff, `tools.py` — диспетчер и инструменты, `executor.py` — изолированный запуск проверок, `model.py` — Ollama и scripted adapters. Архитектуру и разделение обязанностей сохрани; CLI не должен содержать бизнес-логику сессий.
- Основной демонстрационный проект — `vendor/cosmic-python/` на Git commit `17215904806967ee80a71ce0c6f771932382ed0f`; Stage 1 конфиги `harness.example.toml` и `harness.local.toml` описывают его текущую feature/check setup. Проверь реальное состояние Git и файлов перед использованием. Не изменяй исходный checkout и не подменяй его commit.

## Результат Stage 2

Пользователь должен суметь выбрать один из доверенно настроенных проектов, начать feature task, наблюдать навигацию и прогресс, остановить активную работу, закрыть и заново открыть приложение, безопасно возобновить сессию и просмотреть changed files, полный diff, результаты всех проверок и незавершённые шаги.

## 1. Выбор проекта и интерфейс

1. Добавь доверенный project registry на основе конфигурационных файлов проекта (или совместимое расширение текущих TOML). Сохрани работу существующего `run --config ...`. Добавь понятные команды для перечисления разрешённых проектов, запуска задачи по выбранному проекту, просмотра сессии, отмены и возобновления. Имена проектов должны разрешаться только через registry/config приложения, а не через произвольные пути, введённые моделью.
2. Для запуска сохраняй точный task, project identity и revision, recorded starting commit, разрешённые write patterns, все checks, лимиты, модель/backend и acceptance criteria. Сессия должна быть привязана к исходной конфигурации и disposable working copy.
3. Показывай на CLI понятный прогресс: выбранный проект, текущий этап/шаг, model/tool/check события, отмену, paused/resumable/complete status, changed files, итоговый diff, статус и exit code каждого check, unavailable/failed проверки и список незавершённого. Не объявляй успешным то, что не подтверждено независимыми checks.
4. Держи CLI/UI отдельно от core session/controller logic. Существующий CLI остаётся рабочим; не вводи обязательную платную службу или удалённый provider.

## 2. Навигация по репозиторию

Реализуй инструменты, позволяющие harness самостоятельно найти нужные части кода. Навигация должна включать:

- список файлов и Git status (ветка/HEAD, чистые или изменённые файлы в disposable copy; исходный checkout остаётся только для чтения);
- полнотекстовый поиск по содержимому с лимитами и явным признаком усечения;
- поиск Python символов: модулей, функций, классов и методов, с именем, путём и строкой;
- обзор зависимостей/связей: импорты модуля и локальные файлы, которые импортируют выбранный модуль, если это можно установить статически;
- безопасное чтение только существующих путей внутри disposable repository.

Используй простую статическую Python-навигацию (например, `ast`) без выполнения исходников. Все аргументы проверяются в приложении; защита путей, symlink checks, writable allowlist, максимумы файлов/байтов и ограниченный вывод действуют независимо от инструкций модели. Для не-Python файлов оставь список/поиск/чтение в границах существующих правил. Отображай ожидаемый Git state до редактирования и после него. Навигационные ответы — недоверенные данные.

## 3. Ограниченный контекст

1. Построй компактный repository map (Git state, ограниченный список модулей/символов/импортов и релевантных путей) и обновляй его после мутаций, когда это нужно.
2. Введи единственный документированный hard limit контекста в конфигурации/коде. Можно выражать его символами/байтами или токенами, но единицу измерения, подсчёт, порядок отбора и поведение при переполнении нужно явно описать в README. Не называй приближённый счётчик точным числом токенов.
3. Уплотняй историю диалога при достижении лимита: оставляй доверенные system/task instructions, exact scope/allowlist, acceptance criteria, state шагов/счётчиков, актуальные релевантные file evidence и последние существенные результаты checks. Удаляй старые повторяющиеся/нерелевантные сообщения и устаревшие снимки текста файлов. Не удаляй требования, ограничения, последнюю нерешённую ошибку или статус незавершённых действий.
4. Инструкции harness и метаданные сессии храни отдельно от repository/model/tool/check output. Явно маркируй последнее как untrusted evidence. Текст репозитория не может менять задачу, разрешения, checks или лимиты.
5. Не превышай лимит при сборке ни одного запроса к модели. Поведение при невозможности уместить обязательные инструкции должно быть безопасным и понятным (остановка с объяснением, без их обрезания).

## 4. Задача и edit–test–fix loop

1. Сохрани task checklist/steps и acceptance criteria вместе с task. Модель может предлагать прогресс, но controller хранит authoritative steps и отмечает завершение только на основе наблюдаемых действий/checks; оставляй незавершённые пункты в отчёте.
2. Используй существующий ограниченный цикл edit → подходящие проверки → анализ ошибок → fix. Все model-visible checks остаются только из доверенной конфигурации. После изменений выполняй независимые финальные checks, включая acceptance, regression, lint и build checks, если они настроены/нужны.
3. Ограничь retries и действия существующими лимитами; при достижении stopping rule заверши с явным `paused`/`failed` статусом и причиной, сохранёнными результатами, diff и unfinished work. Не бесконечно повторяй одинаковые действия.
4. Не маскируй failed, timeout или unavailable проверки как passed. Итоговый `verification_passed` true только при успешном результате всех обязательных checks. Отсутствующий check явно unavailable/не настроен, а не passed.

## 5. Хранение сессии, checkpoints и безопасный resume

Реализуй устойчивый формат сессии (версионированный JSON либо эквивалент) и безопасную запись через temp file + atomic replace. Храни данные в каталоге harness вне disposable repository, например в session store рядом с `runs_dir`. Сохраняй как минимум:

- уникальный session ID, schema version, состояние и timestamps;
- project/config identity и fingerprint значимых настроек;
- task, acceptance criteria, task steps и их прогресс;
- recorded start commit и Git baseline/status;
- расположение disposable copy и run artifacts без доверия сохранённым путям;
- разрешённые paths, доступные checks, mode, backend и применённые limits;
- модель/настройки без секретов;
- bounded conversation/evidence history, event history/trace cursor и последнюю ошибку;
- consumed counters: model turns, actions, denied calls, invalid replies, retries, inspection actions и любые новые лимиты;
- результаты проверок, verification attempts, changed files/diff state;
- checkpoint phase и действие, которое могло быть прервано.

Правила возобновления обязательны:

1. При старте resume заново загрузи доверенную конфигурацию из registry и проверь project identity, commit, permissions/write allowlist, checks, mode, backend, лимиты, сохранённый session/workspace path (он должен оставаться внутри разрешённого session store) и фактическое состояние disposable copy.
2. Сравни точный сохранённый fingerprint файлов disposable copy (включая harness edits) с фактическим состоянием. Подтверди, что исходный checkout не изменён и всё ещё соответствует зафиксированному baseline там, где он является частью правила проекта. Не пересоздавай сессию и не теряй edits молча.
3. Сохрани уже потраченные counters/лимиты: resume не обнуляет actions, retries, timeouts или model calls. Продолжение может только расходовать остаток бюджета; если budget исчерпан, остановись и объясни это.
4. Перед потенциально изменяющим действием atomically сохрани checkpoint `action_started` с идентификатором действия; после полного результата сохрани `action_completed` и результат. Если процесс остановился между ними, пометь действие как uncertain/interrupted, останови resume для ручного решения и не воспроизводи action автоматически. Не считай, что модельный запрос или команда ничего не сделала только потому, что их ответ не записан.
5. При любом mismatch config, path, Git/workspace state, permissions или fingerprint приостанови сессию без model calls, writes или checks. Выведи конкретный mismatch и предложи безопасную ручную процедуру; не исправляй расхождение автоматически.
6. Не допускай одновременного resume одной session из двух процессов (file lock/эквивалент). Запись checkpoint должна переживать аварийное завершение.

## 6. Отмена и очистка

Добавь отмену активного run, доступную пользователю через CLI/сигнал. Отмена должна остановить новые model/tool/check действия и безопасно завершить активную работу. Для команд заверши всю process group и дождись исчезновения дочерних процессов; Docker/container cleanup должен происходить в `finally`. Для HTTP model request реализуй наблюдаемую отмену/закрытие активного запроса либо документированный bounded cancellation через transport timeout и корректно помечай исход как uncertain, если невозможно узнать, был ли ответ обработан. Не позволяй продолжать запись после отмены. Сохрани checkpoint, counters, trace, состояние отменённого действия и возможность безопасно открыть сессию согласно правилам uncertain action.

Добавь минимум одну representative automated cancellation проверку во время model request ИЛИ запущенной команды: она должна доказывать прекращение дальнейших действий/записей и cleanup дочерних процессов. Используй fake/scripted backend, не внешний аккаунт.

## 7. Демонстрационная feature-задача и acceptance checks

Stage 2 требует, чтобы harness на демонстрации сам нашёл и изменил минимум два взаимодействующих модуля выбранного проекта, сохранил существующие вызовы и обработал ошибку.

- Продолжай использовать `vendor/cosmic-python/` как проект демонстрации, если его Git commit/рабочее состояние и структура подтверждены. Не пиши для модели список готовых файлов: feature task должен описывать требуемое поведение, а навигация harness должна сама обнаружить production и test модули.
- Выбери небольшую бизнес-функцию, которая действительно требует изменений в двух и более взаимодействующих production modules, имеет чёткий отрицательный/error case и сохраняет старые вызовы. Не реализуй пример Stage 2 только если он применим к фактическому домену; выбери ближайшую реальную эквивалентную функцию и кратко объясни выбор.
- Запиши точный repo, source commit, feature request, acceptance commands, разрешённые изменения и checks в сохранённую project/task config. Для демонстрации дай минимально необходимые patterns, не `**`.
- Создай feature acceptance check и regression check вне model-writable area, запускай их через существующий contained runner. Добавь подходящую lint/build проверку. Сначала зафиксируй, что feature check падает на исходном commit по ожидаемой причине; не изменяй protected acceptance check для подгонки результата.
- Запусти feature через новый пользовательский CLI и покажи, что harness через navigation сам находит нужные модули. Верифицируй итоговый diff, passing acceptance + regression + lint/build, неизменность существующих callers и обработку error case. Если среда не предоставляет реальную модель, не заявляй о real-model run: scripted модель пригодна для тестов, а ограничение явно сообщи.

## 8. Автотесты

Добавь тесты без live model/account/API key для следующего и запускай их:

- project registry/list/select и отказ на неизвестном или запрещённом проекте;
- навигация: Git state, Python symbols, imports/dependencies, поиск и нужные модули находятся для feature; traversal/symlink/пределы по-прежнему блокируются;
- context map/selection/compaction соблюдает жёсткий лимит и сохраняет task constraints, permissions, acceptance criteria, last unresolved failure, untrusted labels;
- session storage: процесс приложения можно завершить и заново прочитать task details, steps, history, errors, checks, counters и diff;
- cancellation одной представительной активной model request или команды прекращает новые действия и убирает дочерние процессы;
- resume: валидный checkpoint продолжает с накопленными counters; fingerprints учитывают edits harness; mismatch permissions/config/workspace останавливает без writes/checks/model calls; uncertain action не повторяется;
- lock предотвращает параллельный resume;
- edit–test–fix с scripted replies: failure правильно направляет repair, повторная проверка фиксирует результат;
- failed/unavailable/timeout checks не превращаются в passed;
- Stage 1 tests: file tools, controller, invalid tool/args/model JSON, denied calls, action/retry/output limits, process cancellation/cleanup, external acceptance integrity, scripted bug-fix workflow и verification.
- feature acceptance падает на исходной версии по ожидаемой причине, а проходит после реализации; имеющиеся regression/callers проходят.

Предпочитай детерминированные unit/integration tests и временные фикстуры. Не требуй Ollama для core test suite. Не ослабляй существующие assertions и проверки ради зелёного результата.

## 9. Документация и сдача

Обнови README и `docs/architecture.md` так, чтобы они соответствовали коду: setup/dependencies, model settings без secrets, project registry/config, новые launch/select/status/cancel/resume команды, context limit и compression policy, checkpoint/resume/cancellation decisions, execution/sandbox assumptions, known limits, test commands, demo feature, credits/reused code и AI assistance. Обнови Mermaid диаграммы компонентов и последовательности сессии/checkpoint/cancel/resume. Добавь/обнови сценарий видео <= 4 минут в `docs/demo-script.md`, показывающий выбор проекта, навигацию, feature через несколько модулей, progress, один cancel/resume (либо scripted reproduction), финальный diff/checks и manual help.

Обеспечь запуск через repository scripts/CLI и обнови dependency/example configs без секретов. Если созданы новые файлы/команды/конфиги, добавь их в документацию и Makefile при необходимости. Не коммить, не пушь, не деплой.

## Порядок работы и критерий готовности

1. Начни с `git status`, прочитай контекст/архитектуру и зафиксируй существующие изменения. Составь краткий план и карту модулей.
2. Сначала реализуй независимые session/context/navigation компоненты с точными контрактами, затем интегрируй в controller/CLI без регрессии старого `run --config`.
3. Добавь acceptance/config/test fixtures до реализации бизнес-фичи и проверь expected initial failure.
4. Реализуй feature через найденные modules, проверь его acceptance и regression.
5. Запусти весь core suite и релевантные contained acceptance/regression/quality/build checks. Исправляй реальные причины отказа. Если внешний Docker/Ollama/сетевой dependency недоступен, сохрани точный статус как unavailable и выполни все независимые локальные проверки.
6. Повтори `git status`, проверь diff, убедись, что пользовательские изменения сохранены, нет секретов/случайного изменения исходного checkout и ни один protected check не оказался writable.

Завершай работу только когда пункты Stage 2 реализованы и проверены. В финальном ответе на русском перечисли конкретные изменённые файлы и поведение, команды тестирования с фактическими результатами, feature и исходный commit, результаты acceptance/regression/lint/build, состояние cancel/resume проверки, проведён ли real-model run, известные незакрытые ограничения и путь к видео-скрипту. Явно укажи любую ручную помощь. Не заявляй о проверке, которую фактически не выполнял.

---
