import asyncio
import re
import random
from typing import Optional
from playwright.async_api import TimeoutError as PlaywrightTimeout

from parsers.base_parser import BaseParser, Order
from utils.delays import action_delay, click_delay, submit_delay, human_delay


class WorkzillaParser(BaseParser):
    LOGIN_URL = "https://workzilla.com/login"
    PROJECTS_URL = "https://workzilla.com/projects"
    DASHBOARD_URL = "https://workzilla.com/profile"
    COOKIES_PATH = "sessions/workzilla.json"
    PLATFORM = "workzilla"

    async def login(self) -> bool:
        page = await self._get_page()

        loaded = await self._load_cookies(self.COOKIES_PATH)
        if loaded:
            try:
                await page.goto(self.DASHBOARD_URL, wait_until="domcontentloaded", timeout=15000)
                await asyncio.sleep(2)
                if "login" not in page.url and "workzilla.com" in page.url:
                    self.log.info("Сессия Workzilla восстановлена из cookies")
                    return True
            except Exception:
                pass

        cfg = self.config["platforms"]["workzilla"]
        try:
            await page.goto(self.LOGIN_URL, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1, 2))

            email_sel = 'input[type="email"], input[name="email"], #email'
            pass_sel = 'input[type="password"], input[name="password"], #password'

            await page.wait_for_selector(email_sel, timeout=10000)
            await self.human_type(email_sel, cfg["email"])
            await click_delay()
            await self.human_type(pass_sel, cfg["password"])
            await click_delay()

            submit_sel = 'button[type="submit"], .btn-login, input[type="submit"]'
            await page.click(submit_sel)
            await page.wait_for_load_state("domcontentloaded", timeout=15000)
            await asyncio.sleep(random.uniform(2, 4))

            if "login" in page.url:
                self.log.error("Workzilla: не удалось войти — проверьте email/пароль")
                return False

            await self._save_cookies(self.COOKIES_PATH)

            d = self.config.get("delays", {})
            await human_delay(
                d.get("after_login_min", 5),
                d.get("after_login_max", 12)
            )
            self.log.info("Workzilla: авторизация успешна")
            return True

        except Exception as e:
            self.log.error(f"Workzilla login error: {e}")
            return False

    async def get_new_orders(self) -> list:
        page = await self._get_page()
        orders = []

        try:
            await page.goto(self.PROJECTS_URL, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.5, 3))
            await self.human_scroll()

            order_links = await page.evaluate("""
                () => {
                    const links = [];
                    document.querySelectorAll('a[href*="/projects/"]').forEach(a => {
                        const match = a.href.match(/\\/projects\\/(\\d+)/);
                        if (match && a.textContent.trim().length > 5) {
                            links.push({
                                id: match[1],
                                href: a.href.startsWith('http') ? a.href :
                                      'https://workzilla.com' + a.href,
                                text: a.textContent.trim().slice(0, 100)
                            });
                        }
                    });
                    return [...new Map(links.map(l => [l.id, l])).values()].slice(0, 20);
                }
            """)

            for link_data in order_links:
                ext_id = str(link_data["id"])
                if await self.db.is_order_exists(self.PLATFORM, ext_id):
                    continue

                order_detail = await self._get_order_detail(
                    link_data["href"], ext_id, link_data.get("text", "")
                )
                if order_detail:
                    orders.append(order_detail)
                await action_delay()

            self.log.info(f"Workzilla: найдено {len(orders)} новых заказов")
            return orders

        except Exception as e:
            self.log.error(f"Workzilla get_new_orders error: {e}")
            return []

    async def _get_order_detail(self, url: str, ext_id: str,
                                 title_hint: str = "") -> Optional[Order]:
        page = await self._get_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1, 2))

            title = await self._safe_text(
                page, 'h1, .project-title, [class*="title"]', title_hint
            )
            description = await self._safe_text(
                page, '.project-description, .task-description, [class*="description"]'
            )
            if not description:
                description = await self._safe_text(page, '.project-body, .task-body, main p')

            budget = await self._parse_budget_from_page(page)
            deadline_hours = await self._parse_deadline_from_page(page)
            competitors = await self._parse_competitors_from_page(page)
            task_type = self.classify_task_type(title, description)

            return Order(
                platform=self.PLATFORM,
                external_id=ext_id,
                title=title or f"Заказ #{ext_id}",
                description=description,
                budget=budget,
                deadline_hours=deadline_hours,
                task_type=task_type,
                competitors=competitors,
                url=url,
            )
        except Exception as e:
            self.log.warning(f"Ошибка получения деталей заказа {url}: {e}")
            return None

    async def submit_work(self, order, text: str) -> bool:
        if isinstance(order, dict):
            url = order.get("url", "")
            order_id = order.get("id")
        else:
            url = order.url
            order_id = order.db_id

        page = await self._get_page()

        try:
            await submit_delay()

            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(random.uniform(1.5, 3))
            await self.human_scroll()

            cover = (
                "Здравствуйте! Готов выполнить задание в срок.\n"
                "Опыт в данном типе задач — более 2 лет.\n"
                "Работа прилагается ниже.\n\n"
            ) + text

            respond_sel = (
                'button:has-text("Откликнуться"), '
                'a:has-text("Откликнуться"), '
                '.respond-btn, [class*="respond"]'
            )

            try:
                await page.wait_for_selector(respond_sel, timeout=5000)
                await click_delay()
                await page.click(respond_sel)
                await asyncio.sleep(random.uniform(1, 2))
            except PlaywrightTimeout:
                self.log.warning("Кнопка 'Откликнуться' не найдена, пробуем textarea напрямую")

            text_sel = (
                'textarea[name="comment"], textarea[name="text"], '
                'textarea[class*="respond"], .response-textarea, textarea'
            )
            try:
                await page.wait_for_selector(text_sel, timeout=8000)
                if len(cover) < 500:
                    await self.human_type(text_sel, cover)
                else:
                    await self._paste_text(text_sel, cover)

                await click_delay()

                submit_btn = (
                    'button[type="submit"]:has-text("Отправить"), '
                    'button:has-text("Отправить"), '
                    'button:has-text("Откликнуться"), '
                    '.submit-btn'
                )
                await page.click(submit_btn)
                await asyncio.sleep(random.uniform(2, 4))

                self.log.info(f"Workzilla: работа сдана для заказа #{order_id}")
                return True

            except Exception as e:
                self.log.error(f"Ошибка при вводе текста/отправке: {e}")
                return False

        except Exception as e:
            self.log.error(f"Workzilla submit_work error: {e}")
            return False

    async def check_payment(self, order) -> Optional[float]:
        return None

    async def _safe_text(self, page, selector: str, default: str = "") -> str:
        try:
            el = await page.query_selector(selector)
            if el:
                return (await el.inner_text()).strip()
        except Exception:
            pass
        return default

    async def _parse_budget_from_page(self, page) -> float:
        try:
            for sel in ['.project-price', '.task-price', '[class*="price"]', '[class*="budget"]']:
                el = await page.query_selector(sel)
                if el:
                    raw = await el.inner_text()
                    nums = re.findall(r'\d[\d\s]*', raw.replace('\xa0', ''))
                    if nums:
                        return float(''.join(nums[0].split()))
        except Exception:
            pass
        return 0.0

    async def _parse_deadline_from_page(self, page) -> float:
        try:
            for sel in ['.deadline', '[class*="deadline"]', '[class*="срок"]', '[class*="time"]']:
                el = await page.query_selector(sel)
                if el:
                    text = (await el.inner_text()).lower()
                    if 'мин' in text:
                        m = re.search(r'(\d+)', text)
                        return int(m.group(1)) / 60 if m else 1.0
                    elif 'час' in text:
                        m = re.search(r'(\d+)', text)
                        return float(m.group(1)) if m else 24.0
                    elif 'дн' in text or 'day' in text:
                        m = re.search(r'(\d+)', text)
                        return float(m.group(1)) * 24 if m else 24.0
        except Exception:
            pass
        return 24.0

    async def _parse_competitors_from_page(self, page) -> int:
        try:
            for sel in ['[class*="response-count"]', '[class*="отклик"]', '[class*="bid"]']:
                el = await page.query_selector(sel)
                if el:
                    text = await el.inner_text()
                    m = re.search(r'(\d+)', text)
                    if m:
                        return int(m.group(1))
        except Exception:
            pass
        return 0
