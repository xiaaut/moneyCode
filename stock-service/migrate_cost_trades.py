"""建 position_cost_trades（买卖流水，纯买价核算专用）：幂等，可重复执行。

    python migrate_cost_trades.py
"""

import asyncio

from sqlalchemy import text

from app.db.session import engine


async def main() -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS position_cost_trades (
                    id BIGSERIAL PRIMARY KEY,
                    code VARCHAR(16) NOT NULL,
                    trade_date DATE NOT NULL,
                    direction VARCHAR(4) NOT NULL,
                    price NUMERIC(14, 4) NOT NULL,
                    quantity INTEGER NOT NULL,
                    fee NUMERIC(18, 2) NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_position_cost_trades_code "
                "ON position_cost_trades (code)"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_position_cost_trades_code_date "
                "ON position_cost_trades (code, trade_date, id)"
            )
        )
        cnt = (await conn.execute(text("SELECT count(*) FROM position_cost_trades"))).scalar()
        print(f"position_cost_trades ok, rows={cnt}")


if __name__ == "__main__":
    asyncio.run(main())
