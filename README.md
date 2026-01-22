# Local build pipeline: tiny-web-server

Этот репозиторий содержит локальный конвейер сборки проекта **shenfeng/tiny-web-server** на C, который выполняет сборку внутри Docker-контейнера и формирует артефакты в виде Debian-пакетов (.deb) и в режиме coverage отчётов покрытия кода.  
Запуск осуществляется одной командой `./pipeline.py <mode>`.


## Структура репозитория

- `Dockerfile` — рецепт build-окружения (gcc/make, dpkg-deb, strip/objcopy, lcov/genhtml, ccache и т.д.). 
- `pipeline.py` — единый скрипт конвейера; управляет `docker build`/`docker run`, историей запусков и сравнением coverage.
- `src/` — исходники tiny-web-server + `coverage_smoke.c` + `Makefile`.
- `packaging/DEBIAN/control` — шаблон метаданных Debian-пакета.
- `out/` — выходные артефакты: `.deb` и отчёты покрытия.
- `build_state.json` — состояние конвейера между запусками (`run_number`, `last_coverage`).

## Как работает конвейер

### 1) Docker
`pipeline.py` использует сборочный образ `tinyws-builder:local`.  
Если образа нет локально, скрипт запускает сборку: `docker build -t tinyws-builder:local .`

### 2) Запуск сборки в контейнере
Дальше `pipeline.py` запускает контейнер и выполняет внутри него bash-скрипт `container_script` через `bash -lc`.  
Для обмена данными используются тома (`docker run -v host:container`): исходники (`src/`), шаблоны упаковки (`packaging/`), выходные файлы (`out/`), кэш (`.ccache/`).

### 3) Версионирование артефактов
Ревизия берётся как короткий git hash: `git rev-parse --short HEAD`.  
Она включается в версию пакета: `0.1-1+git<REV>`, затем:
- попадает в `DEBIAN/control` (строка `Version:`),
- попадает в имя `.deb` файла.

### 4) История запусков
При каждом запуске создаётся файл `build_report_YYYYMMDD_HHMMSS.txt` с информацией:
- номер запуска (`run_number`),
- ревизия (`revision`),
- тип сборки (`build_type`),
- покрытие (`coverage`, если применимо),
- путь к артефакту.

## Режимы сборки

Запуск:

./pipeline.py release
./pipeline.py debug
./pipeline.py coverage

### release

Что делает:

- Сборка проекта с оптимизациями (-O2) через make.
- Удаление лишних секций/символов из бинарника командой strip --strip-unneeded.
- Упаковка в .deb (внутри пакета будет /usr/bin/tiny).

Артефакт:

- out/tiny-web-server_<version>_amd64.deb

### debug

Что делает:

- Сборка для отладки: -O0 -g (без оптимизаций, с debug-информацией).
- Разделение debug-символов (“split debug symbols”):
- tiny.debug содержит отладочную информацию,
- основной бинарник tiny остаётся stripped,
- в tiny добавляется debuglink на tiny.debug.
- Упаковка в .deb со следующей структурой:
    /usr/bin/tiny
    /usr/lib/debug/usr/bin/tiny.debug

Артефакт:

- out/tiny-web-server_<version>_dbg_amd64.deb

### coverage

Цель режима: измерить покрытие кода и сравнить его с предыдущим запуском.

Почему используется coverage_smoke.c:

- исходный tiny — сервер (долгоживущий процесс) и получение .gcda было нестабильным

- поэтому добавлен короткоживущий smoke-тест coverage_smoke, который подключает tiny.c, вызывает набор функций и завершается

Шаги внутри контейнера:

- Сборка coverage_smoke с --coverage (генерация .gcno при компиляции и .gcda при выполнении).
- lcov base (-i) — “нулевой” снимок покрытия.
- Запуск ./coverage_smoke (генерация .gcda).
- lcov после теста.
- merge base+test → total.info.

Генерация:

- summary.txt
- HTML отчёта genhtml

Параллельно собирается обычный release-бинарник tiny и упаковывается в .deb.


Правило выдачи артефакта:

- если coverage уменьшился относительно прошлого значения last_coverage в build_state.json — сборка завершается ошибкой, .deb удаляется, но отчёт покрытия сохраняется;
- если coverage не ухудшился (или это первый запуск) — .deb сохраняется, last_coverage обновляется.

Артефакты:

- .deb:
    out/tiny-web-server_<version>_cov_amd64.deb

- отчёты покрытия:
    out/coverage_<version>/summary.txt
    out/coverage_<version>/html/index.html

Debian packaging (как формируется .deb):

- Пакет собирается через dpkg-deb --build из staging-дерева (в проекте это out/pkgroot).
- staging-дерево содержит каталог DEBIAN/ с control-файлом (метаданные)
- ccache (ускоряет повторные сборки за счёт кэширования результатов компиляции)


ccache:

- На хосте создаётся .ccache/ и монтируется в контейнер как /ccache
- Сборка запускается как make CC="ccache gcc"

Про Makefile и ccache:

- Для работы ccache компиляция должна происходить отдельным шагом с -c (tiny.c -> tiny.o), а линковка — отдельным шагом (tiny.o -> tiny), иначе ccache видит “called_for_link” и не кэширует.

