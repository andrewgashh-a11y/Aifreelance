from datetime import datetime


class OrderFilter:
    def __init__(self, config: dict, db):
        self.cfg = config.get("filters", {})
        self.limits = config.get("limits", {})
        self.db = db

    async def is_suitable(self, order: dict) -> tuple:
        budget = order.get("budget", 0)
        deadline_hours = order.get("deadline_hours", 0)
        competitors = order.get("competitors", 0)
        task_type = order.get("task_type", "")
        title = order.get("title", "")
        description = order.get("description", "")

        min_budget = self.cfg.get("min_budget", 0)
        max_budget = self.cfg.get("max_budget", float("inf"))
        if budget < min_budget:
            return False, f"Бюджет {budget} ниже минимума {min_budget}"
        if budget > max_budget:
            return False, f"Бюджет {budget} выше максимума {max_budget}"

        min_deadline = self.cfg.get("min_deadline_hours", 0)
        if deadline_hours < min_deadline:
            return False, f"Дедлайн {deadline_hours}ч меньше минимума {min_deadline}ч"

        max_competitors = self.cfg.get("max_competitors", 999)
        if competitors > max_competitors:
            return False, f"Конкурентов {competitors} больше лимита {max_competitors}"

        allowed_types = self.cfg.get("allowed_task_types", [])
        if allowed_types and task_type not in allowed_types:
            return False, f"Тип задачи {task_type!r} не в списке разрешённых"

        text = (title + " " + description).lower()
        for kw in self.cfg.get("keywords_blacklist", []):
            if kw.lower() in text:
                return False, f"Стоп-слово: {kw!r}"

        now = datetime.now()
        work_start = self.limits.get("work_hours_start", 0)
        work_end = self.limits.get("work_hours_end", 24)
        if not (work_start <= now.hour < work_end):
            return False, f"Нерабочее время ({now.hour}:00)"

        max_per_day = self.limits.get("max_orders_per_day", 999)
        today_count = await self.db.get_today_approved_count()
        if today_count >= max_per_day:
            return False, f"Дневной лимит {max_per_day} достигнут"

        return True, ""

    def estimate_complexity(self, order: dict) -> str:
        budget = order.get("budget", 0)
        description = order.get("description", "")
        task_type = order.get("task_type", "")

        if budget > 1500 or len(description) > 500 or task_type == "article":
            return "complex"
        if task_type in ("seo_text", "product_description"):
            return "medium"
        return "simple"
