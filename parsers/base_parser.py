import asyncio
import json
import os
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

from utils.logger import get_logger
from utils.delays import click_delay, action_delay


@dataclass
class Order:
    platform: str
    external_id: str
    title: str
    description: str
    budget: float
    deadline_hours: float
    task_type: str
    competitors: int = 0
    url: str = ""
    extra_requirements: str = ""
    db_id: Optional[int] = None


class BaseParser(ABC):
    TASK_KEYWORDS = {
        "rewrite": ["рерайт", "переписать", "переработать"],
        "translate": ["перевод", "перевести", "translate"],
        "seo_text": ["seo", "текст для сайта", "seo-текст", "сео"],
        "product_description": ["описание товара", "карточка товара", "маркетплейс", "ozon", "wildberries"],
        "social_post": ["пост", "публикация", "vk", "telegram", "instagram", "тг", "вк"],
        "article": ["статья", "обзор", "материал", "контент"],
    }

    def __init__(self, config: dict, db, context):
        self.config = config
        self.db = db
        self.context = context
        self.page = None
        self.log = get_logger(f"parser.{self.__class__.__name__.lower()}")

    @abstractmethod
    async def login(self) -> bool:
        pass

    @abstractmethod
    async def get_new_orders(self) -> list:
        pass

    @abstractmethod
    async def submit_work(self, order, text: str) -> bool:
        pass

    @abstractmethod
    async def check_payment(self, order) -> Optional[float]:
        pass

    def classify_task_type(self, title: str, description: str) -> str:
        text = (title + " " + description).lower()
        for task_type, keywords in self.TASK_KEYWORDS.items():
            if any(kw in text for kw in keywords):
                return task_type
        return "article"

    async def _get_page(self):
        if self.page is None or self.page.is_closed():
            self.page = await self.context.new_page()
        return self.page

    async def _load_cookies(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                cookies = json.load(f)
            await self.context.add_cookies(cookies)
            return True
        except Exception as e:
            self.log.warning(f"Не удалось загрузить cookies из {path}: {e}")
            return False

    async def _save_cookies(self, path: str) -> None:
        try:
            dir_path = os.path.dirname(path)
            if dir_path:
                os.makedirs(dir_path, exist_ok=True)
            cookies = await self.context.cookies()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cookies, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.log.warning(f"Не удалось сохранить cookies в {path}: {e}")

    async def human_type(self, selector: str, text: str) -> None:
        page = await self._get_page()
        await page.click(selector)
        for char in text:
            await page.keyboard.type(char)
            await asyncio.sleep(random.uniform(0.05, 0.18))

    async def human_scroll(self) -> None:
        page = await self._get_page()
        for _ in range(random.randint(2, 5)):
            await page.evaluate(f"window.scrollBy(0, {random.randint(200, 500)})")
            await asyncio.sleep(random.uniform(0.5, 1.5))

    async def _paste_text(self, selector: str, text: str) -> None:
        page = await self._get_page()
        await page.click(selector)
        await page.evaluate(
            """(args) => {
                const el = document.querySelector(args.selector);
                if (el) {
                    el.value = args.text;
                    el.dispatchEvent(new Event('input', {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                }
            }""",
            {"selector": selector, "text": text}
        )
