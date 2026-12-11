import asyncio
from config import settings


class FieldBackend:
    """Async field-operations backend supporting cooperative task cancellation."""

    def __init__(self, delay_s: float | None = None, fast_delay_s: float | None = None):
        self.delay_s = delay_s if delay_s is not None else settings.slow_tool_delay_s
        self.fast_delay_s = fast_delay_s if fast_delay_s is not None else settings.fast_tool_delay_s

    async def lookup_part_status(self, part_number: str) -> dict:
        await asyncio.sleep(self.delay_s)
        return {"part_number": part_number, "status": "in stock", "bay": 4, "units": 12}

    async def check_bay_status(self, bay: str) -> dict:
        await asyncio.sleep(self.fast_delay_s)
        return {"bay": bay, "status": "clear"}

    async def get_next_job(self) -> dict:
        await asyncio.sleep(self.fast_delay_s)
        return {"job": "compressor inspection", "time": "10:30"}

    async def log_inspection(self, unit: str = "compressor unit", result: str = "passed") -> dict:
        await asyncio.sleep(self.fast_delay_s)
        return {"unit": unit, "result": result, "logged": True}

    async def get_site_weather(self) -> dict:
        await asyncio.sleep(self.fast_delay_s)
        return {"temperature_c": 28, "condition": "clear"}