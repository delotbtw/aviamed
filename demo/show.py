"""Live demonstration of the whole clearance route on a running site; it is also an end-to-end test.

Space or a clicker (PageDown) starts, pauses and resumes. R prepares the next athlete, Esc closes.
"""

import argparse
import asyncio
import base64
import getpass
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageOps
from playwright.async_api import Browser, Page, async_playwright, expect

HERE = Path(__file__).resolve().parent
SITE_URL = "https://aviamed.indiefuckers.tech"
LOCAL_URL = "http://localhost"
SSH_HOST = "root@5.129.197.92"
DB_CONTAINER = "med_center-postgres-1"
SNAPSHOT = HERE / "db-snapshot.json"
MOSCOW = timezone(timedelta(hours=3))

POOL = 10
DIRECTOR = "demo-director@example.com"
SPORTS_DOCTOR = "demo-sports-doctor@example.com"
DOCTOR = "demo-doctor-5@example.com"  # the only cardiologist
STEP = "Кардиолог"
EVENT = "Первенство МАИ по плаванию"
DISCIPLINE = "Плавание, вольный стиль"
BOOKING_HOURS = {1: (9, 12), 2: (14, 17)}  # laptops never compete for the same time

DURATION = 80.0  # seconds of the whole show, --duration changes it
# relative length of each scene
SHARES = {"athlete": 11.2, "doctor": 20.8, "director": 10.8, "sports": 25.4, "coach": 5.8, "database": 6}
READ = 2.0  # time to take in a new screen or a result, grows with a longer show
MOVE = 0.85  # the cursor glides for 0.8 s
TITLES = {
    "athlete": ("1/6 · Спортсмен", "Видит свой маршрут: что пройдено и что осталось"),
    "doctor": ("2/6 · Врач", "Открывает приём и вносит результат в готовую форму"),
    "director": ("3/6 · Директор", "Справка собрана: согласовать или вернуть на дообследование"),
    "sports": ("4/6 · Спортивный врач", "Принимает решение о допуске и указывает срок"),
    "coach": ("5/6 · Тренер", "Сразу видит, что спортсмен допущен"),
    "database": ("6/6 · База данных", "Вместо результата осмотра — зашифрованный текст"),
}
QUERY = """SELECT json_build_object('athlete', u.last_name || ' ' || u.first_name, 'exam', t.name,
 'status', e.status, 'result', e.result, 'findings', e.findings, 'indicators', e.indicators)
FROM examinations e
JOIN medical_cases c ON c.id = e.case_id
JOIN users u ON u.id = c.athlete_id
JOIN exam_types t ON t.id = e.exam_type_id
WHERE e.is_current AND t.code = 'cardiologist' AND u.email = '{email}';
"""
PSQL = 'psql -qAt -U "$POSTGRES_USER" -d "$POSTGRES_DB"'


class DemoError(RuntimeError):
    pass


def athlete_email(laptop: int, number: int) -> str:
    return f"demo-show-{laptop}-{number:02d}@example.com"


def coach_email(laptop: int) -> str:
    return f"demo-show-coach-{laptop}@example.com"


# ---------------------------------------------------------------------------- the database row


def read_row(email: str, ssh: str | None) -> dict:
    """The stored row of the cardiologist result, read with psql inside the database container."""
    command = ["docker", "exec", "-i", DB_CONTAINER, "sh", "-c", PSQL]
    if ssh:
        remote = f"docker exec -i {DB_CONTAINER} sh -c '{PSQL}'"
        command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", ssh, remote]
    done = subprocess.run(
        command, input=QUERY.format(email=email), capture_output=True, encoding="utf-8", timeout=15, check=False
    )
    if done.returncode != 0 or not done.stdout.strip():
        raise DemoError(f"строка из базы не прочитана: {done.stderr.strip()[:200] or 'пусто'}")
    row = json.loads(done.stdout.strip().splitlines()[0])
    if not row["result"] or row["result"] in ("normal", "deviation", "contraindication"):
        raise DemoError("в базе нет зашифрованного результата")
    return row


def take_snapshot(email: str) -> None:
    row = read_row(email, None)
    data = {"taken_at": datetime.now().strftime("%d.%m.%Y %H:%M"), "row": row}
    SNAPSHOT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Снимок строки демо-базы сохранён: {SNAPSHOT.name}")


# ---------------------------------------------------------------------------- pacing and keys


class Stage:
    """Scene clock that stops while the show is paused."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.again = asyncio.Event()
        self.closed = asyncio.Event()
        self.paused = False
        self.playing = False
        self.page: Page | None = None
        self._origin = 0.0
        self._paused_at = 0.0

    def start(self) -> None:
        self._origin = time.monotonic()
        self.paused = False
        self.playing = True

    def elapsed(self) -> float:
        now = self._paused_at if self.paused else time.monotonic()
        return now - self._origin

    async def sleep(self, seconds: float) -> None:
        until = self.elapsed() + seconds
        while self.elapsed() < until or self.paused:
            if self.closed.is_set():
                raise DemoError("показ закрыт")
            await asyncio.sleep(0.05)

    async def key(self, _source, key: str) -> None:
        if key == "Escape":
            self.closed.set()
            self.started.set()
            self.again.set()
        elif key in (" ", "PageDown", "ArrowRight"):
            if not self.started.is_set():
                self.started.set()
            elif self.playing:
                await self._toggle()
        elif key in ("r", "к") and not self.playing:
            self.again.set()

    async def _toggle(self) -> None:
        if self.paused:
            self._origin += time.monotonic() - self._paused_at
            self.paused = False
        else:
            self._paused_at = time.monotonic()
            self.paused = True
        try:
            await self.page.evaluate("paused => window.demo.set({ paused })", self.paused)
        except Exception:  # noqa: BLE001 (the page may be between two addresses)
            pass


# ---------------------------------------------------------------------------- the show


class Show:
    def __init__(self, page: Page, stage: Stage, args: argparse.Namespace, password: str) -> None:
        self.page = page
        self.context = page.context
        self.stage = stage
        self.args = args
        self.password = password
        self.cookies: dict[str, list] = {}
        self.athlete = 0
        self.name = ""
        self.row_task: asyncio.Task | None = None
        self.shown_at = 0.0
        self.read = READ * max(1.0, args.duration / DURATION)

    # -------------------------------------------------- sessions

    async def login(self, email: str) -> list:
        await self.context.clear_cookies()
        for _ in range(20):
            status = await self.page.evaluate(
                """async form => (await fetch('/login', {
                       method: 'POST', body: new URLSearchParams(form), redirect: 'manual' })).status""",
                {"email": email, "password": self.password},
            )
            if status != 429:
                break
            print("  сайт ограничил частоту входа, жду…")
            await asyncio.sleep(4)
        cookies = await self.context.cookies()
        if not any(c["name"] == "access_token" for c in cookies):
            raise DemoError(f"не удалось войти как {email} (код {status}): проверьте пароль и демо-данные")
        return cookies

    async def act_as(self, role: str) -> None:
        await self.context.clear_cookies()
        await self.context.add_cookies(self.cookies[role])

    async def keep(self, role: str) -> None:
        """The site may rotate the tokens of the session that has just been used."""
        self.cookies[role] = await self.context.cookies()

    async def fresh_athlete(self) -> int:
        """Athletes are used in order, so the first unused one is found by bisection."""
        low, high, found = 1, POOL, 0
        while low <= high:
            middle = (low + high) // 2
            cookies = await self.login(athlete_email(self.args.laptop, middle))
            html = await self.page.evaluate("async () => (await fetch('/cabinet/route')).text()")
            if f"Выбрать время: {STEP}" in html:
                self.cookies["athlete"], found, high = cookies, middle, middle - 1
            else:
                low = middle + 1
        if not found:
            raise DemoError("спортсмены для этого ноутбука закончились: сбросьте демо-данные командой с Mac")
        return found

    async def prepare(self) -> None:
        await self.page.goto("/")
        await self.card("Готовим показ", ["Вход под всеми ролями…"])
        self.athlete = await self.fresh_athlete()
        for role, email in (
            ("doctor", DOCTOR),
            ("director", DIRECTOR),
            ("sports", SPORTS_DOCTOR),
            ("coach", coach_email(self.args.laptop)),
        ):
            self.cookies[role] = await self.login(email)
        left = POOL - self.athlete
        print(f"Ноутбук {self.args.laptop}: спортсмен {self.athlete} из {POOL}, после запуска останется {left}")

    # -------------------------------------------------- screen helpers

    async def overlay(self, **patch) -> None:
        await self.page.wait_for_function("() => window.demo && document.getElementById('demo-layer')")
        await self.page.evaluate("patch => window.demo.set(patch)", patch)

    async def card(self, title: str = "", lines: list | None = None, **extra) -> None:
        await self.overlay(card={"title": title, "lines": lines or [], **extra})

    async def caption(self, scene: str, text: str, lead: float = 0.6) -> None:
        """Changes the caption and leaves time to read it before anything moves."""
        chip, _ = TITLES[scene]
        await self.overlay(chip=chip, text=text)
        await self.stage.sleep(lead)

    async def look(self) -> None:
        await self.stage.sleep(self.read)

    async def scroll(self, locator, top: float, smooth: bool = True) -> None:
        """Puts the top of the element at this share of the screen height."""
        box = await locator.bounding_box()
        height = await self.page.evaluate("innerHeight")
        await self.page.evaluate(
            "([top, behavior]) => window.scrollBy({ top, behavior })",
            [box["y"] - height * top, "smooth" if smooth else "instant"],
        )
        await self.stage.sleep(0.6 if smooth else 0.1)

    async def show(self, locator) -> None:
        """Scrolls only when the element is off the screen or under the caption."""
        await expect(locator).to_be_visible()
        box = await locator.bounding_box()
        height = await self.page.evaluate("innerHeight")
        if box["y"] < height * 0.08 or box["y"] + box["height"] > height * 0.82:
            await self.scroll(locator, 0.3)

    async def point(self, locator) -> None:
        await self.show(locator)
        box = await locator.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        await self.overlay(x=x, y=y)
        await self.stage.sleep(MOVE)

    async def click(self, locator) -> None:
        await self.point(locator)
        box = await locator.bounding_box()
        await self.page.evaluate(
            "([x, y]) => window.demo.ring(x, y)", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
        )
        await self.stage.sleep(0.25)
        await locator.click()

    async def type(self, locator, text: str, seconds: float = 0.5) -> None:
        await self.point(locator)
        for end in range(1, len(text) + 1):
            await locator.fill(text[:end])
            await self.stage.sleep(seconds / len(text))

    async def paste(self, locator, text: str) -> None:
        """Long texts appear at once: watching them being typed tells nothing."""
        await self.point(locator)
        await locator.fill(text)
        await self.stage.sleep(0.3)

    async def choose(self, locator, value: str) -> None:
        await expect(locator).to_be_visible()
        if await locator.input_value() == value:
            return
        await self.point(locator)
        await locator.select_option(value)
        await self.stage.sleep(0.3)

    async def open(self, scene: str, path: str) -> None:
        chip, text = TITLES[scene]
        await self.overlay(card={"title": chip.split("· ")[1], "lines": []}, chip=chip, text=text)
        await self.stage.sleep(0.7)
        await self.page.goto(path)
        await self.overlay(card=None, chip=chip, text=text)
        await self.look()

    async def finish(self, scene: str) -> None:
        """Holds the last picture of the scene until its share of the time is over."""
        upto = list(SHARES).index(scene) + 1
        deadline = self.args.duration * sum(list(SHARES.values())[:upto]) / sum(SHARES.values())
        await self.stage.sleep(max(0.0, deadline - self.stage.elapsed()))

    # -------------------------------------------------- scenes

    async def first_frame(self) -> None:
        await self.act_as("athlete")
        await self.page.goto("/cabinet/route")
        self.name = (await self.page.locator(".user-box__name").inner_text()).strip()
        await self.whole_route()
        chip, text = TITLES["athlete"]
        await self.overlay(card=None, paused=False, x=None, y=None, hint=True, chip=chip, text=text)
        self.shown_at = time.monotonic()

    async def whole_route(self) -> None:
        """All the steps have to fit above the caption."""
        await self.scroll(self.page.get_by_text("Сокращённый маршрут", exact=True).first, 0.08, smooth=False)

    async def scene_athlete(self) -> None:
        if time.monotonic() - self.shown_at > 300:
            await self.page.goto("/cabinet/route")  # renews the session if the laptop has been waiting
            await self.whole_route()
        await self.look()
        step = self.page.locator("li.step").filter(has=self.page.get_by_role("heading", name=STEP, exact=True))
        await self.caption("athlete", "Выбирает обследование и время — врача подбирает система")
        await self.click(step.get_by_role("link", name=f"Выбрать время: {STEP}"))
        times = step.locator("button[name=start_at]:visible")
        await expect(times.first).to_be_visible()
        await self.caption("athlete", "Записывается на приём", 0)
        await self.look()
        await self.click(await self.pick_time(times))
        await expect(self.page.get_by_text("Вы записаны").first).to_be_visible()
        await self.show(step)
        await self.look()
        await self.keep("athlete")
        await self.finish("athlete")

    async def pick_time(self, times):
        first, last = BOOKING_HOURS[self.args.laptop]
        values = await times.evaluate_all("buttons => buttons.map(b => b.value)")
        for index, value in enumerate(values):
            if first <= datetime.fromisoformat(value).astimezone(MOSCOW).hour < last:
                return times.nth(index)
        return times.first

    async def scene_doctor(self) -> None:
        await self.act_as("doctor")
        await self.open("doctor", "/cabinet/patients")
        row = self.page.locator("tbody tr").filter(has_text=self.name).filter(has_text=STEP)
        card_path = await row.get_by_role("link", name="Карточка").get_attribute("href")
        await self.click(row.get_by_role("link", name="Результат"))
        form = self.page.locator("#exam-form")
        await expect(form).to_be_visible()
        await self.scroll(form.locator("[name=ind_blood_pressure]"), 0.2, smooth=False)  # the whole form at once
        await self.look()
        await self.type(form.locator("[name=ind_blood_pressure]"), "120/80")
        await self.type(form.locator("[name=ind_heart_rate]"), "62", 0.2)
        await self.choose(form.locator("[name=status]"), "done")
        await self.choose(form.locator("[name=result]"), "normal")
        await self.paste(form.locator("[name=findings]"), "Ритм синусовый, жалоб нет.")
        await self.caption("doctor", "Сохраняет результат — шаг маршрута закрывается")
        await self.click(form.get_by_role("button", name="Сохранить"))
        await expect(self.page.get_by_text("Результат сохранён").first).to_be_visible()
        self.row_task = asyncio.create_task(self.database_row())
        await self.look()
        await self.page.goto(card_path)
        await self.overlay(x=None, y=None)
        await self.scroll(self.page.get_by_role("heading", name=STEP).first, 0.1, smooth=False)
        await self.look()
        await self.keep("doctor")
        await self.finish("doctor")

    async def scene_director(self) -> None:
        await self.act_as("director")
        await self.open("director", "/cabinet/approvals")
        section = self.page.locator("section").filter(has=self.page.get_by_role("heading", name="Ждут согласования"))
        row = section.locator("tbody tr").filter(has_text=self.name)
        await self.click(row.get_by_role("link"))
        approve = self.page.get_by_role("button", name="Согласовать", exact=True)
        await expect(approve).to_be_visible()
        await self.caption("director", "Согласует — справка 086/у получает номер", 0)
        await self.look()
        await self.click(approve)
        await expect(self.page.get_by_text("Справка согласована").first).to_be_visible()
        await self.look()
        await self.keep("director")
        await self.finish("director")

    async def scene_sports(self) -> None:
        await self.act_as("sports")
        await self.open("sports", "/cabinet/admissions")
        section = self.page.locator("section").filter(has=self.page.get_by_role("heading", name="Ждут решения"))
        await self.click(section.locator("tbody tr").filter(has_text=self.name).get_by_role("link"))
        await expect(self.page.locator("[name=decision]")).to_be_visible()
        case_path = re.sub(r"^https?://[^/]+", "", self.page.url)
        case_id = case_path.rstrip("/").rsplit("/", 1)[1]
        await self.look()
        await self.choose(self.page.locator("[name=decision]"), "admitted")
        until = date.today() + timedelta(days=364)
        await self.type(self.page.locator("[name=valid_until]"), until.strftime("%d.%m.%Y"))
        for name in ("admitted_training", "admitted_competitions"):
            await self.click(self.page.locator(f"[name={name}]"))
        for name, text in (("event_name", EVENT), ("sport_discipline", DISCIPLINE)):
            await self.paste(self.page.locator(f"[name={name}]"), text)
        await self.click(self.page.get_by_role("button", name="Сохранить решение"))
        await expect(self.page.get_by_text("Решение сохранено").first).to_be_visible()
        await self.look()
        await self.page.goto(case_path)
        await self.caption("sports", "Заключение система собирает в PDF, подпись и печать — на бумаге", 0)
        await self.look()
        await self.click_pdf(case_id)
        await self.keep("sports")
        await self.finish("sports")

    async def click_pdf(self, case_id: str) -> None:
        link = self.page.locator(f"a[href='/conclusions/{case_id}/pdf']").first
        await self.point(link)
        encoded = await self.page.evaluate(
            """async path => {
                 const bytes = new Uint8Array(await (await fetch(path)).arrayBuffer());
                 let text = '';
                 for (const b of bytes) text += String.fromCharCode(b);
                 return btoa(text);
               }""",
            f"/conclusions/{case_id}/pdf",
        )
        document = base64.b64decode(encoded)
        if not document.startswith(b"%PDF"):
            raise DemoError("вместо PDF пришёл другой ответ")
        picture = io.BytesIO()
        sheet = pdfium.PdfDocument(document)[0].render(scale=3).to_pil().convert("RGB")
        sheet = sheet.crop((0, 0, sheet.width, int(sheet.height * 0.9)))  # without the page number
        left, top, right, bottom = ImageOps.invert(sheet).getbbox()  # the form without the blank margins
        sheet.crop((left - 30, top - 30, right + 30, bottom + 30)).save(picture, format="PNG")
        image = "data:image/png;base64," + base64.b64encode(picture.getvalue()).decode()
        await self.overlay(card={"image": image})
        await self.stage.sleep(self.read * 1.75)

    async def scene_coach(self) -> None:
        await self.act_as("coach")
        await self.open("coach", "/cabinet/team")
        row = self.page.locator("tbody tr").filter(has_text=self.name)
        await expect(row.locator(".tag")).to_have_text("Допущен")
        await self.point(row.locator(".tag"))
        await row.evaluate("el => { el.style.outline = '4px solid #2458d6'; el.style.background = '#e3ecff' }")
        await self.look()
        await self.keep("coach")
        await self.finish("coach")

    async def database_row(self) -> tuple[dict | None, str]:
        """The live row where this laptop can reach the database, otherwise the labelled snapshot."""
        mode = self.args.db
        if mode in ("auto", "live") and shutil.which("docker" if self.local else "ssh"):
            try:
                email = athlete_email(self.args.laptop, self.athlete)
                row = await asyncio.to_thread(read_row, email, None if self.local else self.args.ssh)
                return row, "Живой запрос к базе демо-стенда"
            except (DemoError, subprocess.TimeoutExpired, OSError) as error:
                if mode == "live":
                    raise
                print(f"  живой запрос не прошёл, будет снимок: {error}")
        if SNAPSHOT.exists():
            data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
            return data["row"], f"Снимок демо-базы от {data['taken_at']}, не живой запрос"
        return None, ""

    async def scene_database(self) -> None:
        chip, text = TITLES["database"]
        await self.overlay(chip=chip, text=text)
        row, source = await (self.row_task or self.database_row())
        if row is None:
            raise DemoError("нет ни доступа к базе, ни файла db-snapshot.json")
        live = source.startswith("Живой")
        rows = [
            ["Спортсмен", row["athlete"], False],
            ["Обследование", row["exam"], False],
            ["Результат", row["result"], True],
            ["Заключение врача", row["findings"] or "", True],
            ["Показатели", row["indicators"] or "", True],
        ]
        title = "Та же запись в базе данных" if live else "Так результат лежит в базе данных"
        lines = ["На сайте врач видит: «Норма», давление 120/80", source] if live else [source]
        await self.overlay(card={"title": title, "rows": rows, "lines": lines}, chip=chip, text=text)
        await self.stage.sleep(self.read * 2.5)
        await self.finish("database")

    @property
    def local(self) -> bool:
        return re.match(r"https?://(localhost|127\.0\.0\.1)(:|/|$)", self.args.url) is not None

    async def play(self) -> None:
        self.stage.start()
        await self.overlay(hint=False)
        for scene in SHARES:
            began = self.stage.elapsed()
            await getattr(self, f"scene_{scene}")()
            print(f"  {TITLES[scene][0]}: готово за {self.stage.elapsed() - began:.1f} с")
        print(f"Показ пройден за {self.stage.elapsed():.0f} с")
        self.stage.playing = False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Живой показ АвиаМед")
    parser.add_argument("--url", default=SITE_URL, help="адрес сайта или http://localhost")
    parser.add_argument("--local", action="store_true", help=f"то же, что --url {LOCAL_URL}")
    parser.add_argument("--laptop", type=int, choices=sorted(BOOKING_HOURS), default=1, help="номер ноутбука")
    parser.add_argument("--db", choices=("auto", "live", "snapshot"), default="auto", help="откуда брать строку базы")
    parser.add_argument("--ssh", default=SSH_HOST, help="сервер для живой строки базы при показе через сайт")
    parser.add_argument("--check", action="store_true", help="прогон без окна: проверяет каждый шаг и выходит")
    parser.add_argument("--record", type=Path, help="записать видео 1920x1080 в этот файл .mp4")
    parser.add_argument("--snapshot", action="store_true", help="снять строку локальной базы для второго ноутбука")
    parser.add_argument("--duration", type=float, default=DURATION, help="длительность показа в секундах")
    parser.add_argument("--size", default="1920x1080", help="размер экрана для --check и --record")
    args = parser.parse_args()
    if args.local:
        args.url = LOCAL_URL
    args.url = args.url.rstrip("/")
    return args


def ask_password() -> str:
    return os.environ.get("DEMO_PASSWORD") or getpass.getpass("Пароль демо-аккаунтов (не отображается): ")


def to_mp4(source: Path, target: Path, skip: float) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise DemoError(f"нет ffmpeg, видео осталось в {source}")
    command = [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{skip:.1f}", "-i", str(source)]
    subprocess.run([*command, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", str(target)], check=True)


async def full_screen(page: Page) -> None:
    """The kiosk switch alone leaves a smaller window on macOS."""
    session = await page.context.new_cdp_session(page)
    window = await session.send("Browser.getWindowForTarget")
    bounds = {"windowState": "fullscreen"}
    await session.send("Browser.setWindowBounds", {"windowId": window["windowId"], "bounds": bounds})
    await asyncio.sleep(1.5)  # macOS animates the transition


async def focus_window(browser: Browser, page: Page) -> None:
    """Space has to work at once, even if the terminal was clicked while the show was being prepared."""
    await page.bring_to_front()
    if sys.platform != "darwin":
        return
    session = await browser.new_browser_cdp_session()
    info = await session.send("SystemInfo.getProcessInfo")
    pid = next(item["id"] for item in info["processInfo"] if item["type"] == "browser")
    script = (
        'ObjC.import("AppKit"); '
        f"$.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}).activateWithOptions(3)"
    )
    subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True, timeout=10, check=False)


async def run(args: argparse.Namespace, password: str) -> None:
    hidden = args.check or args.record is not None
    videos = args.record.resolve().parent / ".recording" if args.record else None
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=hidden, args=[] if hidden else ["--kiosk"], ignore_default_args=["--enable-automation"]
        )
        width, height = map(int, args.size.split("x"))
        size = {"width": width, "height": height}
        options = {"viewport": size} if hidden else {"no_viewport": True}
        if videos:
            options |= {"record_video_dir": videos, "record_video_size": size}
        context = await browser.new_context(
            base_url=args.url, locale="ru-RU", timezone_id="Europe/Moscow", bypass_csp=True, **options
        )
        stage = Stage()
        await context.expose_binding("demoKey", stage.key)
        await context.add_init_script(path=HERE / "overlay.js")
        context.set_default_timeout(20_000)
        expect.set_options(timeout=20_000)
        created = time.monotonic()
        page = stage.page = await context.new_page()
        page.on("close", lambda _: (stage.closed.set(), stage.started.set(), stage.again.set()))
        if not hidden:
            await full_screen(page)
        show = Show(page, stage, args, password)
        try:
            while not stage.closed.is_set():
                stage.started.clear()
                stage.again.clear()
                await show.prepare()
                await show.first_frame()
                if hidden:
                    stage.started.set()
                else:
                    await focus_window(browser, page)
                    print("Первая сцена на экране. Пробел или кликер — старт, Esc — закрыть.")
                await stage.started.wait()
                if stage.closed.is_set():
                    break
                skip = time.monotonic() - created
                await show.play()
                if hidden:
                    await asyncio.sleep(3 if videos else 0)
                    break
                print("Последний кадр остаётся на экране. R — следующий спортсмен, Esc — закрыть.")
                await stage.again.wait()
        except Exception as error:
            if stage.closed.is_set():
                return
            stage.playing = False
            print(f"ОШИБКА: {error}", file=sys.stderr)
            if not hidden:
                print("Окно оставлено открытым. Esc — закрыть.", file=sys.stderr)
                await stage.closed.wait()
            raise
        finally:
            video = page.video
            await context.close()
            await browser.close()
        if videos:
            to_mp4(Path(await video.path()), args.record, skip)
            shutil.rmtree(videos)
            print(f"Видео: {args.record}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    try:
        if args.snapshot:
            take_snapshot(athlete_email(args.laptop, 1))
            return
        asyncio.run(run(args, ask_password()))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as error:  # noqa: BLE001 (the message is enough for the person at the laptop)
        print(f"Не получилось: {str(error).splitlines()[0]}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
