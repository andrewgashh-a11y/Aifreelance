from utils.logger import get_logger


class Submitter:
    def __init__(self, db, ai_worker, parsers: dict):
        self.db = db
        self.ai = ai_worker
        self.parsers = parsers
        self.log = get_logger("core.submitter")

    async def process_order(self, order: dict) -> bool:
        order_id = order["id"]
        platform = order["platform"]

        try:
            await self.db.update_order_status(order_id, "in_progress")

            text = await self.ai.generate(
                order["task_type"],
                order.get("description", ""),
                order.get("extra_requirements", ""),
            )

            unique_text = await self.ai.make_unique(text)
            await self.db.save_ai_result(order_id, unique_text)

            parser = self.parsers.get(platform)
            if not parser:
                raise RuntimeError(f"Парсер для платформы {platform!r} не найден")

            success = await parser.submit_work(order, unique_text)

            if success:
                await self.db.mark_submitted(order_id)
                self.log.info(f"Заказ #{order_id} успешно сдан")
            else:
                await self.db.update_order_status(order_id, "error")
                self.log.error(f"Заказ #{order_id}: ошибка при сдаче")

            return success

        except Exception as e:
            await self.db.update_order_status(order_id, "error")
            self.log.error(f"Ошибка обработки заказа #{order_id}: {e}")
            return False

    async def check_payments(self) -> list:
        submitted_orders = await self.db.get_orders_by_status("submitted")
        paid = []

        for order in submitted_orders:
            platform = order["platform"]
            parser = self.parsers.get(platform)
            if not parser:
                continue
            try:
                earned = await parser.check_payment(order)
                if earned:
                    await self.db.mark_paid(order["id"], earned)
                    paid.append(order)
            except Exception as e:
                self.log.warning(f"Ошибка проверки оплаты заказа #{order['id']}: {e}")

        return paid
