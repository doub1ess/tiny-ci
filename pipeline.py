#!/usr/bin/env python3
"""
Локальный конвейер для С-проекта (tiny-web-server) в Docker.

- Python управляет Docker через subprocess.
- Внутри контейнера выполняется сборка (make/gcc), strip, упаковка в .deb,
для ветки coverage создается отчет с помощью lcov.
- На хосте сохраняются артефакты в /out... и история запусков build_report_*.txt
"""


import argparse
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

IMAGE = "tinyws-builder:local"

# Абсолютные пути, вычисляемые от расположения pipeline.py, 
# для возможности запуска из любой директории.
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
PACKAGING = ROOT / "packaging"
OUT = ROOT / "out"
STATE_FILE = ROOT / "build_state.json"
CCACHE = ROOT / ".ccache"
CCACHE.mkdir(exist_ok=True)

def run(cmd, check=True):
    print("+", " ".join(cmd))
    return subprocess.run(cmd, check=check)

def output(cmd):
    return subprocess.check_output(cmd, text=True).strip()

def load_state():
    if not STATE_FILE.exists():
        return {"run_number": 0, "last_coverage": None}
    return json.loads(STATE_FILE.read_text())

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))

def get_last_coverage():
    s = load_state()
    return s.get("last_coverage")

def set_last_coverage(val):
    s = load_state()
    s["last_coverage"] = val
    save_state(s)

def ensure_image():
    # docker image inspect возвращает ненулевой выход, если образ не существует
    r = subprocess.run(
        ["docker", "image", "inspect", IMAGE],
        stdout=subprocess.DEVNULL, 
        stderr=subprocess.DEVNULL)
    
    if r.returncode != 0:
        env = os.environ.copy()
        env["DOCKER_BUILDKIT"] = "1" # включает BuildKit для docker build

        subprocess.run(
            ["docker", "build", "-t", IMAGE, str(ROOT)],
            check=True,
            env=env,
            )


def get_rev():
    return output(["git", "-C", str(SRC), "rev-parse", "--short", "HEAD"])

def main():
    # Запуск pipeline.py с одним параметром-режимом
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["release", "debug", "coverage"], help="Build mode")
    args = ap.parse_args()

    # Состояние между запусками (run_number и last_coverage).
    # run_number увеличивается каждый запуск
    state = load_state()
    state["run_number"] += 1
    run_number = state["run_number"]
    save_state(state)

    # Ревизия исходников (git hash) 
    # и имя файла отчёта build_report_YYYYMMDD_HHMMSS.txt.
    rev = get_rev()
    dt = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = ROOT / f"build_report_{dt}.txt"

    # Проверка builder image и out/
    ensure_image()
    OUT.mkdir(parents=True, exist_ok=True)

    # Версия пакета. Для DEBIAN/control. 
    pkg_ver = f"0.1-1+git{rev}"


    # В зависимости от режима формируем bash-скрипт, который выполнянтся внутри контейнера.
    # Скрипт делает сборку/упаковку и пишет артефакты в /work/out
    if args.mode == "release":
        pkg_file = f"tiny-web-server_{pkg_ver}_amd64.deb"
        cflags = "-Wall -O2 -D_GNU_SOURCE"
        container_script = f"""
set -e
rm -rf /work/out/pkgroot
mkdir -p /work/out/pkgroot/usr/bin

cd /work/src
make clean

#export CCACHE_LOGFILE=/work/out/ccache.log
#export CCACHE_DEBUG=1

# Собрка через ccache для ускорения повторных компиляций.
make CC="ccache gcc" CFLAGS='{cflags}'
ccache --show-stats || true

# Удаление отладочной информации из бинарника.
strip --strip-unneeded tiny

# Staging дерево пакета
cp -v tiny /work/out/pkgroot/usr/bin/tiny

# Копируем папку с файлом control (метаданные), подставляем версию.
cp -av /work/packaging/DEBIAN /work/out/pkgroot/
sed -i 's/^Version: .*/Version: {pkg_ver}/' /work/out/pkgroot/DEBIAN/control

# Собираем deb пакет из staging дерева
dpkg-deb --build /work/out/pkgroot /work/out/{pkg_file}
"""
    elif args.mode == "debug":
        pkg_file = f"tiny-web-server_{pkg_ver}_dbg_amd64.deb"
        cflags = "-Wall -O0 -g -D_GNU_SOURCE"
        container_script = f"""
set -e
rm -rf /work/out/pkgroot
mkdir -p /work/out/pkgroot/usr/bin
mkdir -p /work/out/pkgroot/usr/lib/debug/usr/bin

cd /work/src
make clean

# -g добавляет отладочную информацию, -О0 отключает оптимизацию для отладки
make CC="ccache gcc" CFLAGS='{cflags}'
ccache --show-stats || true

# Вытаскиваем debug символы в отдельный файл tiny.debug
# Делаем strip основного tiny
# Добавляем debuglink, чтобы отладчик мог найти tiny.debug
objcopy --only-keep-debug tiny tiny.debug
strip --strip-unneeded tiny
objcopy --add-gnu-debuglink=tiny.debug tiny

cp -v tiny /work/out/pkgroot/usr/bin/tiny
cp -v tiny.debug /work/out/pkgroot/usr/lib/debug/usr/bin/tiny.debug

cp -av /work/packaging/DEBIAN /work/out/pkgroot/
sed -i 's/^Version: .*/Version: {pkg_ver}/' /work/out/pkgroot/DEBIAN/control
dpkg-deb --build /work/out/pkgroot /work/out/{pkg_file}
"""
    elif args.mode == "coverage":
        # В coverage режиме .deb выдается только если coverage не ухудшилось
        # Если ухудшилось, то отчеты coverage остаются, .deb удаляется 
        pkg_file = f"tiny-web-server_{pkg_ver}_cov_amd64.deb"

        # Место для coverage внутри /out
        cov_dir_name = f"coverage_{pkg_ver}"

        container_script = f"""
set -e
rm -rf /work/out/pkgroot
mkdir -p /work/out/pkgroot/usr/bin
mkdir -p /work/out/{cov_dir_name}

cd /work/src

# Чистим прошлые артефакты .gcno .gcda
make clean || true
rm -f *.gcda *.gcno coverage_smoke || true

# 1) Собираем короткоживущий coverage smoke бинарник 
# Быстро завершится и создаст .gcda
gcc -Wall -O0 -g -D_GNU_SOURCE --coverage -o coverage_smoke coverage_smoke.c

# 2) Нулевой снимок coverage до выполнения теста
lcov -c -i -d . -o /work/out/{cov_dir_name}/base.info

# 3) Интеграционный тест
./coverage_smoke

# 4) Собираем coverage после теста (теперь должны появиться .gcda)
echo "GCDA after test:"
find . -maxdepth 1 -name "*.gcda" -ls || true
lcov -c -d . -o /work/out/{cov_dir_name}/test.info

# 5) merge base + test
lcov -a /work/out/{cov_dir_name}/base.info -a /work/out/{cov_dir_name}/test.info -o /work/out/{cov_dir_name}/total.info

# 6) summary + HTML
lcov --summary /work/out/{cov_dir_name}/total.info | tee /work/out/{cov_dir_name}/summary.txt
genhtml /work/out/{cov_dir_name}/total.info --output-directory /work/out/{cov_dir_name}/html

# 7) Параллельно собираем обычный tiny (его и пакуем в deb)
make clean
make CC="ccache gcc" CFLAGS='-Wall -O2 -D_GNU_SOURCE'
ccache --show-stats || true
strip --strip-unneeded tiny

cp -v tiny /work/out/pkgroot/usr/bin/tiny
cp -av /work/packaging/DEBIAN /work/out/pkgroot/
sed -i 's/^Version: .*/Version: {pkg_ver}/' /work/out/pkgroot/DEBIAN/control
dpkg-deb --build /work/out/pkgroot /work/out/{pkg_file}
"""



    else:
        raise SystemExit("unsupported mode")


    # Запуск контейнера и выполнение внутри него container_script через bash.
    run([
        "docker", "run", "--rm", "-t",
        "-v", f"{SRC}:/work/src",
        "-v", f"{PACKAGING}:/work/packaging",
        "-v", f"{OUT}:/work/out",
        "-v", f"{CCACHE}:/ccache",
        IMAGE,
        "bash", "-lc", container_script
    ])

    coverage_val = None

    # читаем summary.txt, парсим процент lines и сравниваем с прошлым last_coverage.
    if args.mode == "coverage":
        cov_dir = OUT / f"coverage_{pkg_ver}"
        summary = (cov_dir / "summary.txt").read_text()

        for line in summary.splitlines():
            if line.strip().startswith("lines"):
                pct = line.split(":")[1].strip().split("%")[0]
                coverage_val = float(pct)
                break

        if coverage_val is None:
            raise SystemExit("Failed to parse coverage from lcov summary")

        # Если coverage стал меньше, то удаляем .deb пакет
        prev = get_last_coverage()
        if prev is not None and coverage_val < float(prev):
            # coverage ухудшился -> ошибка, но отчёт оставляем
            deb_path = OUT / pkg_file
            if deb_path.exists():
                deb_path.unlink()

            report_path.write_text(
                f"run_number: {run_number}\n"
                f"revision: {rev}\n"
                f"build_type: {args.mode}\n"
                f"coverage: {coverage_val}\n"
                f"artifact: none (coverage decreased vs {prev})\n"
            )
            print(f"ERROR: coverage decreased: {coverage_val} < {prev}")
            print(f"Coverage report saved in: out/coverage_{pkg_ver}/html/index.html")
            raise SystemExit(3)
        else:
            set_last_coverage(coverage_val)

    # Отчёт о запуске создаётся при каждом прогоне пайплайна.
    report = (
        f"run_number: {run_number}\n"
        f"revision: {rev}\n"
        f"build_type: {args.mode}\n"
        f"coverage: {coverage_val if coverage_val is not None else 'n/a'}\n"
        f"artifact: out/{pkg_file}\n"
    )
    report_path.write_text(report)

    print(f"OK: out/{pkg_file}")
    print(f"Report: {report_path.name}")

if __name__ == "__main__":
    main()
