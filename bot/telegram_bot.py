import asyncio
from typing import Callable, Awaitable, Optional

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ContextTypes
)

from utils.logger import get_logger


class TelegramBot:
    def __init__(
        self,
        config: dict,
        db,
        on_approve: Callable[[int], Awaitable[None]],
        on_skip: Callable[[int], Awaitable[None]],
    ):
        self.token = config["telegram"]["bot_token"]
        self.chat_id = int(config["telegram"]["chat_id"])
        self.db = db
        self.on_approve = on_approve
        self.on_skip = on_skip
        self.app: Optional[Application] = None
        self.log = get_logger("bot.telegram")

    async def start(self) -> None:
        self.app = Application.builder().token(self.token).build()

        self.app.add_handler(CommandHandler("start", self.cmd_start))
        self.app.add_handler(CommandHandler("stats", self.cmd_stats))
        self.app.add_handler(CommandHandler("orders", self.cmd_orders))
        self.app.add_handler(CommandHandler("logs", self.cmd_logs))
        self.app.add_handler(CommandHandler("auto_on", self.cmd_auto_on))
        self.app.add_handler(CommandHandler("auto_off", self.cmd_auto_off))
        self.app.add_handler(CommandHandler("stop", self.cmd_stop))
        self.app.add_handler(CommandHandler("run", self.cmd_run))
        self.app.add_handler(CallbackQueryHandler(self.button_callback))

        await self.app.initialize()
        await self.app.start()
        await self.app.updater.start_polling(drop_pending_updates=True)
        self.log.info("Telegram-бот запущен")

    async def stop(self) -> None:
        if self.app:
            try:
                await self.app.updater.stop()
                await self.app.stop()
                await self.app.shutdown()
            except Exception as e:
                self.log.warning(f"Ошибка при остановке бота: {e}")
            self.log.info("Telegram-бот остановлен")

    def _auth(self, update: Update) -> bool:
        return bool(update.effective_chat and update.effective_chat.id == self.chat_id)

    async def cmd_start(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        today = await self.db.get_today_stats()
        text = (
            "🤖 <b>AI Freelancer</b> — активен\n\n"
            f"📊 Сегодня: найдено {today.get('orders_found', 0)}, "
            f"сдано {today.get('orders_submitted', 0)}, "
            f"заработано {today.get('total_earned', 0):.0f} ₽\n\n"
            "Команды:\n"
            "/stats — статистика\n"
            "/orders — активные заказы\n"
            "/logs — последние логи\n"
            "/auto_on | /auto_off — режим авто/ручной\n"
            "/stop | /run — пауза / возобновление"
        )
        await update.message.reply_html(text)

    async def cmd_stats(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        today = await self.db.get_today_stats()
        total = await self.db.get_total_stats()
        text = (
            "📊 <b>Статистика</b>\n\n"
            "<b>Сегодня:</b>\n"
            f"  Найдено: {today.get('orders_found', 0)}\n"
            f"  Сдано: {today.get('orders_submitted', 0)}\n"
            f"  Оплачено: {today.get('orders_paid', 0)}\n"
            f"  Заработано: {today.get('total_earned', 0):.2f} ₽\n\n"
            "<b>Всего:</b>\n"
            f"  Заказов: {total.get('total_orders', 0)}\n"
            f"  Сдано: {total.get('total_submitted', 0)}\n"
            f"  Заработано: {total.get('total_earned', 0):.2f} ₽"
        )
        await update.message.reply_html(text)

    async def cmd_orders(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        active = []
        for status in ("approved", "in_progress", "submitted"):
            orders = await self.db.get_orders_by_status(status)
            active.extend(orders)

        if not active:
            await update.message.reply_text("Нет активных заказов")
            return

        lines = ["📋 <b>Активные заказы:</b>\n"]
        for o in active[:10]:
            lines.append(
                f"#{o['id']} [{o['status']}] {(o['title'] or '')[:40]} — "
                f"{o.get('budget', 0):.0f} ₽ ({o['platform']})"
            )
        await update.message.reply_html("\n".join(lines))

    async def cmd_logs(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        logs = await self.db.get_recent_logs(10)
        if not logs:
            await update.message.reply_text("Логов нет")
            return
        lines = ["📜 <b>Последние логи:</b>\n"]
        for entry in logs:
            lines.append(
                f"[{entry['level']}] [{entry['module']}] {(entry['message'] or '')[:80]}"
            )
        await update.message.reply_html("\n".join(lines))

    async def cmd_auto_on(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        state = ctx.bot_data.get("state", {})
        state["auto_mode"] = True
        ctx.bot_data["auto_mode"] = True
        await update.message.reply_text("✅ Авторежим ВКЛЮЧЁН — буду брать все подходящие заказы")

    async def cmd_auto_off(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        state = ctx.bot_data.get("state", {})
        state["auto_mode"] = False
        ctx.bot_data["auto_mode"] = False
        await update.message.reply_text("⏸ Авторежим ВЫКЛЮЧЕН — буду спрашивать одобрение")

    async def cmd_stop(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        state = ctx.bot_data.get("state", {})
        state["running"] = False
        ctx.bot_data["running"] = False
        await update.message.reply_text("🛑 Основной цикл остановлен")

    async def cmd_run(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not self._auth(update):
            return
        state = ctx.bot_data.get("state", {})
        state["running"] = True
        ctx.bot_data["running"] = True
        force_check = ctx.bot_data.get("force_check")
        if force_check:
            force_check.set()
        await update.message.reply_text("▶️ Принудительная проверка запущена")

    async def button_callback(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query or not self._auth(update):
            return

        await query.answer()
        data = query.data or ""

        if data.startswith("approve:"):
            order_id = int(data.split(":")[1])
            asyncio.create_task(self.on_approve(order_id))
            try:
                await query.edit_message_text(
                    (query.message.text or "") + "\n\n✅ <i>Принят в работу</i>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

        elif data.startswith("skip:"):
            order_id = int(data.split(":")[1])
            asyncio.create_task(self.on_skip(order_id))
            try:
                await query.edit_message_text(
                    (query.message.text or "") + "\n\n❌ <i>Пропущен</i>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

        elif data.startswith("detail:"):
            order_id = int(data.split(":")[1])
            order = await self.db.get_order(order_id)
            if order:
                desc = order.get("description") or "Описание недоступно"
                await query.message.reply_html(
                    f"📄 <b>Описание заказа #{order_id}</b>\n\n{desc[:3000]}"
                )

    async def notify_new_order(self, order: dict) -> None:
        order_id = order.get("id") or order.get("db_id")
        title = (order.get("title") or "Без названия")[:60]
        budget = order.get("budget", 0)
        deadline = order.get("deadline_hours", 0)
        competitors = order.get("competitors", 0)
        platform = (order.get("platform") or "?").capitalize()
        task_type = order.get("task_type", "?")

        text = (
            f"🔔 <b>НОВЫЙ ЗАКАЗ — {platform}</b>\n\n"
            f"📋 {title}\n"
            f"💰 Бюджет: {budget:.0f} ₽\n"
            f"⏱ Срок: {deadline:.1f} ч\n"
            f"👥 Конкурентов: {competitors}\n"
            f"🏷 Тип: {task_type}"
        )

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Взять", callback_data=f"approve:{order_id}"),
                InlineKeyboardButton("❌ Пропустить", callback_data=f"skip:{order_id}"),
                InlineKeyboardButton("👁 Подробнее", callback_data=f"detail:{order_id}"),
            ]
        ])

        try:
            await self.app.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except Exception as e:
            self.log.error(f"Ошибка отправки уведомления о новом заказе: {e}")

    async def notify_work_submitted(self, order: dict, elapsed_seconds: int) -> None:
        title = (order.get("title") or "Без названия")[:60]
        budget = order.get("budget", 0)
        elapsed_min = elapsed_seconds // 60

        text = (
            "✅ <b>РАБОТА СДАНА</b>\n\n"
            f"📋 {title}\n"
            f"💰 Сумма: {budget:.0f} ₽\n"
            f"⏱ Затрачено: {elapsed_min} мин"
        )

        try:
            await self.app.bot.send_message(
                chat_id=self.chat_id, text=text, parse_mode="HTML"
            )
        except Exception as e:
            self.log.error(f"Ошибка отправки уведомления о сдаче: {e}")

    async def notify_error(self, module: str, message: str, action: str = "") -> None:
        text = (
            "⚠️ <b>ОШИБКА</b>\n\n"
            f"Модуль: {module}\n"
            f"Сообщение: {message}"
        )
        if action:
            text += f"\nДействие: {action}"

        try:
            await self.app.bot.send_message(
                chat_id=self.chat_id, text=text, parse_mode="HTML"
            )
        except Exception as e:
            self.log.error(f"Ошибка отправки уведомления об ошибке: {e}")

    async def send_daily_report(self) -> None:
        stats = await self.db.get_today_stats()
        text = (
            "📊 <b>ИТОГИ ДНЯ</b>\n\n"
            f"Найдено заказов: {stats.get('orders_found', 0)}\n"
            f"Взято: {stats.get('orders_submitted', 0)}\n"
            f"Сдано: {stats.get('orders_submitted', 0)}\n"
            f"Заработано: {stats.get('total_earned', 0):.2f} ₽"
        )

        try:
            await self.app.bot.send_message(
                chat_id=self.chat_id, text=text, parse_mode="HTML"
            )
        except Exception as e:
            self.log.error(f"Ошибка отправки дневного отчёта: {e}")
