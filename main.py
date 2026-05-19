import asyncio
import random
import datetime
import yaml
from playwright.async_api import async_playwright

from utils.delays import set_config
from utils.logger import setup_logger, get_logger
from db.database import Database
from core.filter import OrderFilter
from core.ai_worker import AIWorker
from core.submitter import Submitter
from parsers.workzilla import WorkzillaParser
from parsers.flru import FLruParser
from bot.telegram_bot import TelegramBot


def load_config(path: str = "config.yaml") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# Глобальное изменяемое состояние (единый event loop, блокировки не нужны)
_state: dict = {
    "running": True,
    "auto_mode": False,
}
_force_check: asyncio.Event = asyncio.Event()
_pending_orders: dict = {}
_pending_decisions: dict = {}


async def on_approve(order_id: int) -> None:
    _pending_decisions[order_id] = "approved"
    if order_id in _pending_orders:
        _pending_orders[order_id].set()


async def on_skip(order_id: int) -> None:
    _pending_decisions[order_id] = "skipped"
    if order_id in _pending_orders:
        _pending_orders[order_id].set()


async def wait_for_decision(order_id: int, timeout: float = 1800.0) -> str:
    event = asyncio.Event()
    _pending_orders[order_id] = event
    try:
        await asyncio.wait_for(event.wait(), timeout=timeout)
        return _pending_decisions.get(order_id, "skipped")
    except asyncio.TimeoutError:
        return "timeout"
    finally:
        _pending_orders.pop(order_id, None)
        _pending_decisions.pop(order_id, None)


async def daily_report_loop(bot: TelegramBot, log) -> None:
    while _state["running"]:
        now = datetime.datetime.now()
        target = now.replace(hour=22, minute=0, second=0, microsecond=0)
        if now >= target:
            target += datetime.timedelta(days=1)
        wait_secs = (target - now).total_seconds()
        try:
            await asyncio.sleep(wait_secs)
        except asyncio.CancelledError:
            break
        if not _state["running"]:
            break
        try:
            await bot.send_daily_report()
        except Exception as e:
            log.error(f"Ошибка отправки дневного отчёта: {e}")


async def check_cycle(parsers: dict, order_filter: OrderFilter, db: Database,
                       submitter: Submitter, bot: TelegramBot, log) -> None:
    for platform, parser in parsers.items():
        if not _state["running"]:
            break

        try:
            logged_in = await parser.login()
            if not logged_in:
                await bot.notify_error(
                    f"parser.{platform}",
                    "Не удалось залогиниться",
                    "повтор через 15 мин"
                )
                continue

            orders = await parser.get_new_orders()

            for order_data in orders:
                if not _state["running"]:
                    break

                order_dict = {
                    "platform": order_data.platform,
                    "external_id": order_data.external_id,
                    "title": order_data.title,
                    "description": order_data.description,
                    "budget": order_data.budget,
                    "deadline_hours": order_data.deadline_hours,
                    "task_type": order_data.task_type,
                    "competitors": order_data.competitors,
                    "url": order_data.url,
                }

                suitable, reason = await order_filter.is_suitable(order_dict)

                if not suitable:
                    log.debug(f"Заказ пропущен ({reason}): {order_data.title[:40]}")
                    db_id = await db.add_order(
                        platform=order_data.platform,
                        external_id=order_data.external_id,
                        title=order_data.title,
                        description=order_data.description,
                        budget=order_data.budget,
                        deadline_hours=order_data.deadline_hours,
                        task_type=order_data.task_type,
                    )
                    if db_id:
                        await db.update_order_status(db_id, "skipped")
                    continue

                db_id = await db.add_order(
                    platform=order_data.platform,
                    external_id=order_data.external_id,
                    title=order_data.title,
                    description=order_data.description,
                    budget=order_data.budget,
                    deadline_hours=order_data.deadline_hours,
                    task_type=order_data.task_type,
                )

                if not db_id:
                    continue

                order_data.db_id = db_id

                full_order = await db.get_order(db_id)
                full_order["competitors"] = order_data.competitors
                full_order["url"] = order_data.url

                if _state.get("auto_mode", False):
                    decision = "approved"
                else:
                    await bot.notify_new_order(full_order)
                    decision = await wait_for_decision(db_id)

                if decision == "approved":
                    await db.update_order_status(db_id, "approved")
                    start_time = asyncio.get_event_loop().time()

                    success = await submitter.process_order(full_order)

                    if success:
                        elapsed = int(asyncio.get_event_loop().time() - start_time)
                        await bot.notify_work_submitted(full_order, elapsed)
                    else:
                        await bot.notify_error(
                            f"submitter.{platform}",
                            f"Ошибка при сдаче заказа #{db_id}",
                            "проверьте логи"
                        )
                else:
                    await db.update_order_status(db_id, "skipped")
                    log.info(f"Заказ #{db_id} пропущен")

        except Exception as e:
            log.error(f"Ошибка цикла проверки платформы {platform}: {e}")
            try:
                await bot.notify_error(f"main.{platform}", str(e)[:200], "следующий цикл")
            except Exception:
                pass


async def create_browser(playwright):
    return await playwright.chromium.launch(
        headless=True,
        args=[
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--disable-setuid-sandbox",
        ]
    )


async def create_context(browser):
    context = await browser.new_context(
        viewport={"width": 1366, "height": 768},
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        locale="ru-RU",
        timezone_id="Europe/Moscow",
    )
    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3]});
        window.chrome = { runtime: {} };
    """)
    return context


async def main() -> None:
    global _force_check

    config = load_config()
    set_config(config)

    db = Database()
    await db.connect()

    setup_logger(db=db)
    log = get_logger("main")
    log.info("AI Freelancer запускается...")

    _state["auto_mode"] = config.get("limits", {}).get("auto_mode", False)
    _force_check = asyncio.Event()

    ai_worker = AIWorker(config)
    order_filter = OrderFilter(config, db)

    async with async_playwright() as pw:
        browser = await create_browser(pw)
        context = await create_context(browser)

        parsers = {}
        if config["platforms"].get("workzilla", {}).get("enabled", False):
            parsers["workzilla"] = WorkzillaParser(config, db, context)
        if config["platforms"].get("flru", {}).get("enabled", False):
            parsers["flru"] = FLruParser(config, db, context)

        if not parsers:
            log.warning("Нет активных платформ! Включите workzilla или flru в config.yaml")

        submitter = Submitter(db, ai_worker, parsers)

        bot = TelegramBot(config, db, on_approve=on_approve, on_skip=on_skip)
        await bot.start()

        # Передаём ссылку на состояние в бот для команд /auto_on, /stop и т.д.
        bot.app.bot_data["state"] = _state
        bot.app.bot_data["auto_mode"] = _state["auto_mode"]
        bot.app.bot_data["running"] = _state["running"]
        bot.app.bot_data["force_check"] = _force_check

        report_task = asyncio.create_task(daily_report_loop(bot, log))

        log.info(
            f"Основной цикл запущен. Платформы: {list(parsers.keys())}. "
            f"Авторежим: {'вкл' if _state['auto_mode'] else 'выкл'}"
        )

        try:
            while _state["running"]:
                # Синхронизируем состояние с командами бота
                _state["auto_mode"] = bot.app.bot_data.get("auto_mode", _state["auto_mode"])
                _state["running"] = bot.app.bot_data.get("running", _state["running"])

                if not _state["running"]:
                    break

                await check_cycle(parsers, order_filter, db, submitter, bot, log)

                enabled_platforms = [
                    k for k, v in config["platforms"].items()
                    if v.get("enabled", False)
                ]

                if enabled_platforms:
                    min_interval = min(
                        config["platforms"][p].get("check_interval_min", 4) * 60
                        for p in enabled_platforms
                    )
                    max_interval = max(
                        config["platforms"][p].get("check_interval_max", 8) * 60
                        for p in enabled_platforms
                    )
                else:
                    min_interval, max_interval = 240, 480

                sleep_time = random.uniform(min_interval, max_interval)
                log.info(f"Следующая проверка через {sleep_time / 60:.1f} мин")

                try:
                    await asyncio.wait_for(_force_check.wait(), timeout=sleep_time)
                    _force_check.clear()
                    log.info("Принудительная проверка по команде /run")
                except asyncio.TimeoutError:
                    pass

        except (KeyboardInterrupt, asyncio.CancelledError):
            log.info("Получен сигнал завершения")
        except Exception as e:
            log.error(f"Критическая ошибка основного цикла: {e}")
            try:
                await bot.notify_error("main", str(e)[:200], "перезапустите бота")
            except Exception:
                pass
        finally:
            log.info("Завершение работы...")
            report_task.cancel()
            try:
                await asyncio.gather(report_task, return_exceptions=True)
            except Exception:
                pass
            await bot.stop()
            await browser.close()
            await db.close()
            log.info("AI Freelancer остановлен")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
