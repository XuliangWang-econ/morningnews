from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field

class RawArticle(BaseModel):
    title: str
    summary: str
    url: str
    source_name: str
    published_at: Optional[datetime] = None

class NewsItem(BaseModel):
    title: str = Field(description="中文提炼标题")
    summary: str = Field(description="2-3 句中文核心事件经过")
    impact: str = Field(description="深度解读 / 商业市场影响 / 后续看点")
    source_name: str = Field(description="原媒体名称")
    url: str = Field(default="", description="原文链接")

class MarketQuote(BaseModel):
    name: str
    symbol: str
    price_str: str
    change_pct: float
    change_str: str

class SourceHealth(BaseModel):
    total: int = 0
    succeeded: int = 0
    failed_sources: List[str] = Field(default_factory=list)

class PredictionMarketItem(BaseModel):
    title: str
    original_title: str = ""
    outcome_summary: str
    change_24h_str: str = ""
    change_24h_pct: float = 0.0
    volume_24h_str: str = ""
    url: str

class MorningDigest(BaseModel):
    date_str: str = Field(description="格式：YYYY年MM月DD日 星期X")
    headline_quote: str = Field(description="今日晨报宏观脉搏一句话金句")
    macro_markets: List[NewsItem] = Field(default_factory=list, description="欧美财经与商业要闻")
    global_affairs: List[NewsItem] = Field(default_factory=list, description="国际重要焦点事件")
    finland_nordic: List[NewsItem] = Field(default_factory=list, description="芬兰本地与北欧观察")
    quick_bites: List[str] = Field(default_factory=list, description="3-5条 一句话速览短快讯")
    email_sent: bool = Field(default=False, description="是否已成功通过邮件推送")
    market_snapshot: List[MarketQuote] = Field(default_factory=list, description="隔夜核心市场行情快照")
    source_health: Optional[SourceHealth] = Field(default=None, description="本次信源抓取健康统计")
    prediction_markets: List[PredictionMarketItem] = Field(default_factory=list, description="Polymarket 热门时政与宏观预测赔率")
