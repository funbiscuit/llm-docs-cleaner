# doc-llm-cleaner

Утилита для редактирования Javadoc, Python docstrings и Markdown с помощью LLM, доступной только через чат. Она экспортирует выбранные
тексты в Markdown-пакет, принимает отредактированный файл и переносит изменения в исходники. Сведения о правках и
состоянии Git сохраняются в `.textedit/state.toml`.

Описание устройства проекта — в [DESIGN.md](DESIGN.md).

## Возможности

- Обрабатывает Markdown-файлы целиком, Javadoc-комментарии в Java и docstring в Python (модуль, классы, функции и
  методы, включая `async` и вложенные определения). Javadoc определяется лексическим разбором: строки, text blocks и
  обычные комментарии не принимаются за Javadoc; docstring извлекаются через `ast`.
- Назначает юнитам стабильные ID и сохраняет якоря объявлений: `com.acme.Foo#bar(String,int)` для Java,
  `<module>`, `Класс.метод` для Python.
- Экспортирует выбранные юниты в `.md` с маркерами, JSON-метаданными и инструкцией для модели.
- Проверяет импортируемый пакет, хеши и конфликты. Перед записью показывает diff; изменения вносятся точечно, с
  сохранением BOM, EOL и прав доступа.
- Web UI показывает юниты деревом папок и файлов: можно выделить папку или файл целиком. Для Markdown есть режимы
  «Превью» и «Исходник». Результат импорта тоже показывается деревом; diff отображается чанками в стиле GitLab, а для
  Markdown его можно смотреть в режиме превью (старая и новая версии рядом).
- Хранит в TOML хеши, время правки, Git-коммит `HEAD`, ветку, dirty-флаг и историю.
- Предоставляет локальный web UI и CLI. Для работы достаточно стандартной библиотеки Python 3.11+.

## Установка

```bash
uv venv
uv pip install --python .venv/bin/python -e .
# или: pip install -e .
```

Для разработки и запуска тестов:

```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest
```

## Быстрый старт

1. Создайте `textedit.toml` в рабочем каталоге, обычно в корне репозитория:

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

   [[source]]
   type = "docstring"
   include = ["src/**/*.py"]
   # type = "python" — алиас для docstring
   ```

2. Запустите web UI:

   ```bash
   doc-llm-cleaner serve -c textedit.toml --open
   # короткая команда: dllc serve -c textedit.toml
   ```

3. Выберите нужные юниты и нажмите «Экспортировать выбранное». Утилита создаст файл вида `E-YYYYMMDD-HHMMSS-xxxx.md`.
4. Передайте файл LLM через чат и попросите отредактировать тексты. В ответе должны остаться те же маркеры.
5. В разделе «Импорт ответа LLM» загрузите возвращённый файл и проверьте diff. Результат показывается деревом папок и
   файлов; отмечать изменения можно по юнитам, файлам и папкам. Для Markdown diff можно переключить в режим «Превью».
   Снимите отметки с изменений, которые не нужно применять, и нажмите «Применить выбранные». Утилита обновит исходники
   и запишет сведения о правке в `.textedit/state.toml`.

## CLI

```bash
doc-llm-cleaner scan   -c textedit.toml
doc-llm-cleaner export --all -c textedit.toml -o bundle.md
doc-llm-cleaner export <id1> <id2> -c textedit.toml
doc-llm-cleaner import bundle.md -c textedit.toml            # показать статусы
doc-llm-cleaner import bundle.md -c textedit.toml --apply    # применить все изменённые юниты
doc-llm-cleaner import bundle.md -c textedit.toml --apply --accept <id>
doc-llm-cleaner serve  -c textedit.toml --port 8765
```

При ошибках конфигурации или состояния команды возвращают ненулевой код. `import --apply` не изменяет файлы, которые не
прошли проверку после сборки.

## Формат пакета и применение изменений

- Javadoc-юнит экспортируется без `/** */` и начальных `*`. При импорте комментарий собирается с исходным отступом, а
  неизменённые строки сохраняются байт в байт.
- Python-docstring экспортируется как логический текст без кавычек и общего отступа. При импорте возвращаются исходные
  кавычки (включая `r"""`/`'''`), отступ и стиль открытия; неизменённые строки сохраняются байт в байт.
- Один Markdown-файл составляет один юнит. При записи сохраняются BOM, CRLF и наличие финального перевода строки.
- Границы юнитов задают маркеры `<<<MT-UNIT {...}>>>` и `<<<MT-UNIT-END id>>>`. Внутри также находятся строки с
  JSON-метаданными; текст вне маркеров при импорте игнорируется.
- Импорт присваивает юнитам статусы `changed`, `unchanged`, `conflict` (файл изменился после экспорта), `invalid`,
  `not_found`, `unknown` и `mismatch`. Юниты со статусом `conflict` по умолчанию не применяются.

## Тесты

```bash
.venv/bin/pytest
```
