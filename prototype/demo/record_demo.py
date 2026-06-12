#!/usr/bin/env python3
"""
HomeCore demo recorder.
Запускает uvicorn, снимает демо-ролик через Playwright, конвертирует в mp4/gif.
"""

import os
import subprocess
import sys
import time
import pathlib
import glob
import shutil
import urllib.request

PROTOTYPE_DIR = pathlib.Path(__file__).parent.parent.resolve()
DEMO_DIR = pathlib.Path(__file__).parent.resolve()
VENV_BIN = PROTOTYPE_DIR / ".venv" / "bin"
PORT = 8001
BASE_URL = f"http://localhost:{PORT}"


def wait_for_server(url: str, timeout: int = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def main():
    # --- Запускаем uvicorn ---
    print("[demo] Запускаем uvicorn...")
    srv = subprocess.Popen(
        [str(VENV_BIN / "uvicorn"), "backend.main:app", "--port", str(PORT)],
        cwd=str(PROTOTYPE_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        if not wait_for_server(BASE_URL, timeout=30):
            print("[demo] ОШИБКА: сервер не поднялся за 30 секунд")
            sys.exit(1)
        print("[demo] Сервер готов")

        _record(srv)
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        print("[demo] uvicorn остановлен")


def _record(srv):
    from playwright.sync_api import sync_playwright

    video_dir = DEMO_DIR / "video_tmp"
    # Очищаем старые временные файлы
    if video_dir.exists():
        shutil.rmtree(str(video_dir))
    video_dir.mkdir(exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path="/usr/lib64/chromium-browser/chromium-browser",
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(video_dir),
            record_video_size={"width": 1280, "height": 720},
        )
        page = context.new_page()

        print("[demo] Открываем страницу...")
        page.goto(BASE_URL, wait_until="domcontentloaded")
        # Ждём, пока карточки устройств загрузятся (SSE держит соединение открытым,
        # поэтому networkidle не подходит)
        page.wait_for_selector(".device-card", timeout=15000)
        time.sleep(2)

        # Получаем список устройств для определения ID
        import json
        import urllib.request as urlreq
        resp = urlreq.urlopen(f"{BASE_URL}/api/v1/devices").read()
        devices = json.loads(resp)
        kettle = next((d for d in devices if d["type"] == "kettle"), None)
        lamp   = next((d for d in devices if d["type"] == "lamp"), None)
        if not kettle or not lamp:
            print("[demo] ОШИБКА: устройства не найдены", devices)
            context.close()
            browser.close()
            return

        kettle_id = kettle["id"]
        lamp_id   = lamp["id"]
        print(f"[demo] kettle={kettle_id}, lamp={lamp_id}")

        # ==== SC-1: Установить температуру и включить чайник ====
        print("[demo] SC-1: включаем чайник...")

        # Устанавливаем целевую температуру 100
        temp_input = page.locator(f"#kt-{kettle_id}")
        temp_input.fill("100")
        time.sleep(0.5)

        set_temp_btn = page.locator(f"#card-{kettle_id} button", has_text="Установить")
        set_temp_btn.click()
        time.sleep(1.5)

        # Нажимаем «Вскипятить»
        boil_btn = page.locator(f"#card-{kettle_id} button.primary")
        boil_btn.click()
        print("[demo] Команда Вскипятить отправлена")
        time.sleep(2)

        # Наблюдаем рост температуры 4 секунды
        for i in range(4):
            time.sleep(1)
            card_html = page.locator(f"#card-{kettle_id}").inner_text()
            # Находим текущую температуру через locator
            temp_val = page.locator(f"#card-{kettle_id} .device-state .val").all_inner_texts()
            print(f"[demo]   {i+1}с: state={temp_val}")

        # ==== SC-2: Ждём вскипания (~10-15с) и наблюдаем rule_fired ====
        print("[demo] SC-2: ждём вскипания...")
        boiled = False
        for i in range(20):
            time.sleep(1)
            # Проверяем наличие события kettle.boiled в журнале
            event_items = page.locator(".event-item .ev-type").all_inner_texts()
            print(f"[demo]   {i+1}с: events={event_items[:5]}")
            if any("boiled" in t or "rule_fired" in t for t in event_items):
                boiled = True
                print("[demo] Вскипание/правило обнаружено!")
                break

        # Ждём ещё немного чтобы лампа отобразила мигание
        time.sleep(3)

        # Показываем журнал — прокручиваем вниз, затем обратно
        page.locator("#event-log-body").scroll_into_view_if_needed()
        time.sleep(2)

        # ==== SC-3: simulate_offline ====
        print("[demo] SC-3: симулируем offline для чайника...")
        # Нажимаем кнопку «Симул. offline» на карточке чайника
        offline_btn = page.locator(f"#card-{kettle_id} button.danger", has_text="Симул. offline")
        offline_btn.scroll_into_view_if_needed()
        time.sleep(1)
        offline_btn.click()
        time.sleep(2)

        # Отправляем команду offline-устройству (через API, чтобы увидеть ошибку в журнале)
        import urllib.error
        req = urlreq.Request(
            f"{BASE_URL}/api/v1/devices/{kettle_id}/commands",
            data=json.dumps({"command": "turn_on"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urlreq.urlopen(req)
        except urllib.error.HTTPError as e:
            print(f"[demo] Ожидаемая ошибка: {e.code} {e.read()}")

        time.sleep(2.5)

        # Прокручиваем к журналу событий
        page.locator("#event-log").scroll_into_view_if_needed()
        time.sleep(3)

        # Финал: пауза на журнале
        print("[demo] Финал: пауза на журнале...")
        time.sleep(2)

        # Закрываем контекст — это финализирует запись видео
        page.close()
        context.close()
        # Даём время playwright'у записать webm на диск
        time.sleep(2)
        browser.close()
        # Ещё небольшая задержка для fsync
        time.sleep(1)

    # Находим созданный webm
    webm_files = list(video_dir.glob("*.webm"))
    if not webm_files:
        print("[demo] ОШИБКА: webm файл не найден")
        return

    webm_path = webm_files[0]
    mp4_path  = DEMO_DIR / "demo.mp4"
    gif_path  = DEMO_DIR / "demo.gif"

    print(f"[demo] Конвертируем {webm_path.name} -> mp4...")
    subprocess.run([
        "ffmpeg", "-y", "-i", str(webm_path),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(mp4_path),
    ], check=True)

    print("[demo] Конвертируем mp4 -> gif (палитра)...")
    # Двухпроходная конвертация с палитрой
    palette_path = DEMO_DIR / "palette.png"
    subprocess.run([
        "ffmpeg", "-y", "-i", str(mp4_path),
        "-vf", "fps=10,scale=960:-1:flags=lanczos,palettegen",
        str(palette_path),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-y", "-i", str(mp4_path),
        "-i", str(palette_path),
        "-filter_complex", "fps=10,scale=960:-1:flags=lanczos[x];[x][1:v]paletteuse",
        str(gif_path),
    ], check=True)
    palette_path.unlink(missing_ok=True)

    # Проверяем размер gif
    gif_size_mb = gif_path.stat().st_size / 1024 / 1024
    print(f"[demo] GIF размер: {gif_size_mb:.1f} МБ")
    if gif_size_mb > 15:
        print("[demo] GIF > 15 МБ, пересоздаём с меньшим fps/шириной...")
        palette_path2 = DEMO_DIR / "palette2.png"
        subprocess.run([
            "ffmpeg", "-y", "-i", str(mp4_path),
            "-vf", "fps=8,scale=720:-1:flags=lanczos,palettegen",
            str(palette_path2),
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-i", str(mp4_path),
            "-i", str(palette_path2),
            "-filter_complex", "fps=8,scale=720:-1:flags=lanczos[x];[x][1:v]paletteuse",
            str(gif_path),
        ], check=True)
        palette_path2.unlink(missing_ok=True)
        gif_size_mb = gif_path.stat().st_size / 1024 / 1024
        print(f"[demo] GIF после уменьшения: {gif_size_mb:.1f} МБ")

    # Удаляем сырой webm и временную директорию
    shutil.rmtree(str(video_dir))
    print("[demo] Временные файлы удалены")

    # Проверяем длительность mp4
    result = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(mp4_path)],
        capture_output=True, text=True
    )
    duration = float(result.stdout.strip() or "0")
    print(f"[demo] mp4 длительность: {duration:.1f}с")

    print(f"[demo] Готово!")
    print(f"  mp4: {mp4_path}")
    print(f"  gif: {gif_path}  ({gif_size_mb:.1f} МБ)")
    if duration < 20:
        print(f"[demo] ПРЕДУПРЕЖДЕНИЕ: видео короче 20с ({duration:.1f}с). Увеличьте паузы.")


if __name__ == "__main__":
    main()
