import aiosqlite
from datetime import date
from typing import Optional


class Database:
    def __init__(self, db_path: str = "freelancer.db"):
        self.db_path = db_path
        self._db: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._create_tables()

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None

    async def _create_tables(self) -> None:
        await self._db.executescript("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                platform TEXT NOT NULL,
                external_id TEXT NOT NULL,
                title TEXT,
                description TEXT,
                budget REAL DEFAULT 0,
                deadline_hours REAL DEFAULT 24,
                task_type TEXT,
                status TEXT DEFAULT 'found',
                ai_result TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                submitted_at TEXT,
                earned REAL DEFAULT 0
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_platform_external
                ON orders(platform, external_id);

            CREATE TABLE IF NOT EXISTS stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL UNIQUE,
                orders_found INTEGER DEFAULT 0,
                orders_submitted INTEGER DEFAULT 0,
                orders_paid INTEGER DEFAULT 0,
                total_earned REAL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT,
                module TEXT,
                message TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
        """)
        await self._db.commit()

    async def add_order(self, platform: str, external_id: str, title: str,
                        description: str, budget: float, deadline_hours: float,
                        task_type: str) -> int:
        today = date.today().isoformat()
        try:
            async with self._db.execute(
                """INSERT OR IGNORE INTO orders
                   (platform, external_id, title, description, budget, deadline_hours, task_type)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (platform, external_id, title, description, budget, deadline_hours, task_type)
            ) as cur:
                row_id = cur.lastrowid

            await self._db.commit()

            if row_id:
                await self._db.execute(
                    """INSERT INTO stats(date, orders_found) VALUES(?, 1)
                       ON CONFLICT(date) DO UPDATE SET orders_found = orders_found + 1""",
                    (today,)
                )
                await self._db.commit()

            return row_id or 0
        except Exception:
            return 0

    async def update_order_status(self, order_id: int, status: str) -> None:
        await self._db.execute(
            "UPDATE orders SET status=? WHERE id=?",
            (status, order_id)
        )
        await self._db.commit()

    async def save_ai_result(self, order_id: int, ai_result: str) -> None:
        await self._db.execute(
            "UPDATE orders SET ai_result=?, status='in_progress' WHERE id=?",
            (ai_result, order_id)
        )
        await self._db.commit()

    async def mark_submitted(self, order_id: int) -> None:
        today = date.today().isoformat()
        await self._db.execute(
            "UPDATE orders SET status='submitted', submitted_at=datetime('now') WHERE id=?",
            (order_id,)
        )
        await self._db.execute(
            """INSERT INTO stats(date, orders_submitted) VALUES(?, 1)
               ON CONFLICT(date) DO UPDATE SET orders_submitted = orders_submitted + 1""",
            (today,)
        )
        await self._db.commit()

    async def mark_paid(self, order_id: int, earned: float) -> None:
        today = date.today().isoformat()
        await self._db.execute(
            "UPDATE orders SET status='paid', earned=? WHERE id=?",
            (earned, order_id)
        )
        await self._db.execute(
            """INSERT INTO stats(date, orders_paid, total_earned) VALUES(?, 1, ?)
               ON CONFLICT(date) DO UPDATE SET
                   orders_paid = orders_paid + 1,
                   total_earned = total_earned + excluded.total_earned""",
            (today, earned)
        )
        await self._db.commit()

    async def get_order(self, order_id: int) -> Optional[dict]:
        async with self._db.execute(
            "SELECT * FROM orders WHERE id=?", (order_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def get_orders_by_status(self, status: str) -> list:
        async with self._db.execute(
            "SELECT * FROM orders WHERE status=? ORDER BY created_at DESC LIMIT 50",
            (status,)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def is_order_exists(self, platform: str, external_id: str) -> bool:
        async with self._db.execute(
            "SELECT 1 FROM orders WHERE platform=? AND external_id=?",
            (platform, external_id)
        ) as cur:
            return await cur.fetchone() is not None

    async def get_today_stats(self) -> dict:
        today = date.today().isoformat()
        async with self._db.execute(
            "SELECT * FROM stats WHERE date=?", (today,)
        ) as cur:
            row = await cur.fetchone()
            if row:
                return dict(row)
            return {
                "date": today,
                "orders_found": 0,
                "orders_submitted": 0,
                "orders_paid": 0,
                "total_earned": 0.0,
            }

    async def get_total_stats(self) -> dict:
        async with self._db.execute(
            """SELECT
               COUNT(*) as total_orders,
               SUM(CASE WHEN status IN ('submitted','paid') THEN 1 ELSE 0 END) as total_submitted,
               SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END) as total_paid,
               COALESCE(SUM(earned), 0) as total_earned
               FROM orders"""
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else {}

    async def get_today_approved_count(self) -> int:
        today = date.today().isoformat()
        async with self._db.execute(
            """SELECT COUNT(*) as cnt FROM orders
               WHERE date(created_at) = ? AND status NOT IN ('found', 'skipped')""",
            (today,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0

    async def get_recent_logs(self, limit: int = 20) -> list:
        async with self._db.execute(
            "SELECT * FROM logs ORDER BY created_at DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    async def log(self, level: str, module: str, message: str) -> None:
        try:
            await self._db.execute(
                "INSERT INTO logs(level, module, message) VALUES(?, ?, ?)",
                (level, module, message)
            )
            await self._db.commit()
        except Exception:
            pass
