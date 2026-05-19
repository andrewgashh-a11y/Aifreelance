import asyncio
import aiohttp
from utils.logger import get_logger

FALLBACK_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen3-8b:free",
]

SYSTEM_PROMPT = (
    "Ты профессиональный копирайтер и переводчик с опытом 10 лет. "
    "Пиши естественно, по-человечески, без канцеляризмов и шаблонных фраз. "
    "Никогда не упоминай что ты ИИ. Выдавай только готовый текст без пояснений."
)

TASK_PROMPTS = {
    "rewrite": (
        "Сделай качественный рерайт текста. Полностью измени структуру предложений, "
        "используй синонимы, измени порядок слов и абзацев. Смысл сохрани точно. "
        "Текст должен быть уникальным и звучать естественно.\n"
        "Требования заказчика: {extra_requirements}\n"
        "Текст: {content}"
    ),
    "translate": (
        "Переведи текст профессионально и естественно, не дословно. "
        "Сохрани стиль и тон оригинала. Определи язык автоматически (RU→EN или EN→RU).\n"
        "Требования: {extra_requirements}\n"
        "Текст: {content}"
    ),
    "seo_text": (
        "Напиши SEO-оптимизированный текст на тему: {content}\n"
        "Требования: {extra_requirements}\n"
        "Структура: вводный абзац, 3-4 раздела с подзаголовками H2, заключение. "
        "Пиши информативно, без воды. Естественное вхождение ключевых слов."
    ),
    "product_description": (
        "Напиши продающее описание товара для маркетплейса (Ozon/Wildberries).\n"
        "Товар: {content}\n"
        "Требования: {extra_requirements}\n"
        "Включи: цепляющий заголовок, ключевые характеристики, выгоды покупателя, призыв к действию."
    ),
    "social_post": (
        "Напиши engaging пост для VK/Telegram на тему: {content}\n"
        "Требования: {extra_requirements}\n"
        "Стиль: живой, разговорный. Начни с цепляющей первой строки. Добавь эмодзи. До 800 символов."
    ),
    "article": (
        "Напиши информационную статью на тему: {content}\n"
        "Требования: {extra_requirements}\n"
        "Структура: вступление, 4-5 разделов с подзаголовками, заключение. "
        "Пиши доступно, с реальной пользой. Без воды и общих фраз."
    ),
}

UNIQUENESS_PROMPT = (
    "Перефразируй текст для повышения уникальности. "
    "Измени структуру каждого предложения, используй синонимы, "
    "переставляй части. Смысл и объём сохрани точно. "
    "Выдай только готовый текст.\n"
    "Текст: {text}"
)


class AIWorker:
    def __init__(self, config: dict):
        self.api_key = config["openrouter"]["api_key"]
        self.primary_model = config["openrouter"]["primary_model"]
        self.secondary_model = config["openrouter"]["secondary_model"]
        self.log = get_logger("core.ai_worker")
        self._semaphore = asyncio.Semaphore(1)

    async def generate(self, task_type: str, content: str,
                       extra_requirements: str = "") -> str:
        template = TASK_PROMPTS.get(task_type, TASK_PROMPTS["article"])
        user_prompt = template.format(
            content=content,
            extra_requirements=extra_requirements or "нет"
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        self.log.info(f"Генерация текста: тип={task_type}, модель={self.primary_model}")
        return await self._call_with_retry(self.primary_model, messages)

    async def make_unique(self, text: str) -> str:
        prompt = UNIQUENESS_PROMPT.format(text=text)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        self.log.info(f"Прогон на уникальность: модель={self.secondary_model}")
        return await self._call_with_retry(self.secondary_model, messages)

    async def _call_with_retry(self, model: str, messages: list,
                                retries: int = 3) -> str:
        models_to_try = [model] + [m for m in FALLBACK_MODELS if m != model]

        for model_name in models_to_try:
            for attempt in range(retries):
                try:
                    async with self._semaphore:
                        result = await self.call_openrouter(
                            self.api_key, model_name, messages
                        )
                    return result
                except Exception as e:
                    wait_time = 2 ** attempt
                    self.log.warning(
                        f"Ошибка API ({model_name}), попытка {attempt + 1}/{retries}: {e}. "
                        f"Ожидание {wait_time}с"
                    )
                    if attempt < retries - 1:
                        await asyncio.sleep(wait_time)
            self.log.warning(f"Модель {model_name} недоступна, переключение")

        raise RuntimeError("Все AI модели недоступны")

    async def call_openrouter(self, api_key: str, model: str,
                               messages: list,
                               temperature: float = 0.75) -> str:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://ai-freelancer.app",
                    "X-Title": "AI Freelancer",
                },
                json={
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": 4000,
                },
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise ValueError(f"HTTP {resp.status}: {text[:200]}")
                data = await resp.json()
                return data["choices"][0]["message"]["content"]
