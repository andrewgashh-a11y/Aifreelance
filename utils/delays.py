import asyncio
import random

_config: dict = {}


def set_config(cfg: dict) -> None:
    global _config
    _config = cfg


def _d() -> dict:
    return _config.get("delays", {})


async def human_delay(min_sec: float, max_sec: float) -> None:
    await asyncio.sleep(random.uniform(min_sec, max_sec))


async def action_delay() -> None:
    d = _d()
    await human_delay(d.get("between_actions_min", 3), d.get("between_actions_max", 9))


async def click_delay() -> None:
    d = _d()
    await human_delay(d.get("between_clicks_min", 0.4), d.get("between_clicks_max", 1.8))


async def submit_delay() -> None:
    d = _d()
    await human_delay(d.get("before_submit_min", 300), d.get("before_submit_max", 1200))


async def typing_delay(text_length: int) -> None:
    base = text_length * random.uniform(0.04, 0.08)
    base = max(1.0, min(base, 60.0))
    await asyncio.sleep(base)


def jitter(base: float, percent: float = 0.3) -> float:
    return base * random.uniform(1 - percent, 1 + percent)
