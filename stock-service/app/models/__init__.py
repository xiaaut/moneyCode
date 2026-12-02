"""模型包。

统一在此导入全部模型，保证 `Base.metadata` 在 import app.models 后即完整，
init_db / Alembic 无需逐个模块查找。
"""

from app.models.grid import GridCycle, GridStrategy, GridTradeRecord
from app.models.kline import StockKlineDaily
from app.models.financial import StockAnalysisNote, StockFinancialStatement
from app.models.msci_meta import MsciMeta
from app.models.portfolio import Position, PositionCostTrade, TradeHistory
from app.models.rebalance import RebalancePlan
from app.models.stock import Stock
from app.models.strategy import StrategyConfig
from app.models.fund_flow import StockFundFlowDaily, StockLhbDaily
from app.models.system_meta import SystemMeta
from app.models.watchlist import WatchlistItem

__all__ = [
    "Stock",
    "Position",
    "TradeHistory",
    "PositionCostTrade",
    "GridStrategy",
    "GridTradeRecord",
    "GridCycle",
    "WatchlistItem",
    "MsciMeta",
    "StrategyConfig",
    "StockFundFlowDaily",
    "StockLhbDaily",
    "SystemMeta",
    "StockKlineDaily",
    "StockFinancialStatement",
    "StockAnalysisNote",
    "RebalancePlan",
]
