# doc-llm-cleaner

Локальная утилита для редактуры javadoc и markdown через внешнюю LLM, доступную только
в чатовом интерфейсе: выбираете юниты в web UI, экспортируете структурированный
markdown-пакет, загружаете его в чат, возвращаете исправленный файл обратно — утилита
точечно заменяет тексты в исходниках и запоминает, когда и поверх какого коммита была
правка.

Подробный дизайн — в [DESIGN.md](DESIGN.md).

## Возможности

- Источники: markdown-файлы целиком и javadoc-блоки Java (лексический разбор без
  внешних зависимостей: строки, text blocks и обычные комментарии не путаются с
  javadoc).
- Стабильные id юнитов и anchor'ы объявлений (`com.acme.Foo#bar(String,int)`).
- Экспорт в самодостаточный `.md` с однозначными маркерами и инструкцией для модели.
- Импорт с проверкой разметки, хешей и конфликтов, предпросмотром диффа и точечной
  записью (минимальный дифф, сохранение BOM/EOL/прав).
- Состояние в TOML (`.textedit/state.toml`): хеши, время правки, `HEAD` коммит, ветка,
  dirty-флаг, история.
- Локальный web UI и CLI. Только стандартная библиотека Python 3.11+.

## Установка

```bash
uv venv
uv pip install --python .venv/bin/python -e .
# или: pip install -e .
```

Для разработки и тестов:

```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest
```

## Быстрый старт

1. Создайте `textedit.toml` в корне рабочей папки (обычно корень репозитория):

   ```toml
   schema = 1

   state = ".textedit/state.toml"
   exports_dir = ".textedit/exports"

   exclude = ["**/.git/**", "**/build/**", "**/node_modules/**", ".textedit/**"]

   [[source]]
   type = "markdown"
   include = ["README.md", "docs/**/*.md"]

   [[source]]
   type = "javadoc"
   include = ["src/**/*.java"]
   exclude = ["**/generated/**"]
   include_private = true
   ```

2. Запустите web UI:

   ```bash
   doc-llm-cleaner serve -c textedit.toml --open
   # короткий алиас: dllc serve -c textedit.toml
   ```

3. Отметьте нужные юниты и нажмите «Экспортировать выбранное» — получите
   `E-YYYYMMDD-HHMMSS-xxxx.md`.
4. Загрузите пакет в чатовую LLM и попросите отредактировать тексты, вернув файл целиком
   с теми же маркерами.
5. В разделе «Импорт ответа LLM» перетащите возвращённый файл, просмотрите диффы,
   снимите лишние галочки и нажмите «Применить выбранные». Исходники обновятся, а в
   `.textedit/state.toml` появится запись о времени и коммите.

## CLI

```bash
doc-llm-cleaner scan   -c textedit.toml
doc-llm-cleaner export --all -c textedit.toml -o bundle.md
doc-llm-cleaner export <id1> <id2> -c textedit.toml
doc-llm-cleaner import bundle.md -c textedit.toml            # только показать статусы
doc-llm-cleaner import bundle.md -c textedit.toml --apply    # применить все changed
doc-llm-cleaner import bundle.md -c textedit.toml --apply --accept <id>
doc-llm-cleaner serve  -c textedit.toml --port 8765
```

Команды возвращают ненулевой код при ошибках конфигурации/состояния; `import --apply`
не трогает файлы, не прошедшие проверку после сборки.

## Как это работает кратко

- Единица javadoc экспортируется как логический текст без `/** */` и звёздочек; при
  импорте блок собирается обратно с исходным отступом, а неизменившиеся строки
  переносятся байт в байт.
- Markdown-файл — одна единица целиком; BOM, CRLF и финальный перевод строки
  сохраняются.
- Пакет содержит маркеры `<<<MT-UNIT {...}>>>` / `<<<MT-UNIT-END id>>>` и строки с
  JSON-метаданными; всё вне маркеров игнорируется.
- Импорт различает статусы `changed`, `unchanged`, `conflict` (файл менялся после
  экспорта), `invalid`, `not_found`, `unknown`, `mismatch`. Конфликты по умолчанию не
  применяются.

## Тесты

```bash
.venv/bin/pytest
```
