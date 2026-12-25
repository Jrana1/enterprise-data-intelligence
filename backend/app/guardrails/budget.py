"""Token and cost budgets for the assistant.

- Per question: a LangChain callback counts the tokens of every chat model call of one run
  (router-independent: RAG, SQL, synthesis and guard models) and refuses further model calls
  once the question's budget is used up. The departments still answer with what they have.
- Per user and UTC day: tokens and cost are added to a ledger after each run; new questions are
  refused once a daily limit is reached.

Cost needs a price per model (EDI_BUDGET__PRICES, USD per million tokens); models without a
price count tokens only. The ledger is in memory, per process.
"""

import datetime as dt
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from langchain_core.callbacks import UsageMetadataCallbackHandler

from app.config import BudgetSettings, ModelPrice

logger = logging.getLogger(__name__)


class BudgetExceededError(RuntimeError):
    """A token or cost budget is used up."""

    def __init__(self, message: str, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    # Models used without a configured price (their tokens are not in cost_usd).
    unpriced_models: frozenset[str] = frozenset()

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cost_usd=self.cost_usd + other.cost_usd,
            unpriced_models=self.unpriced_models | other.unpriced_models,
        )


def price_usage(
    usage_by_model: Mapping[str, Mapping[str, Any]], prices: Mapping[str, ModelPrice]
) -> Usage:
    total = Usage()
    for model, usage in usage_by_model.items():
        input_tokens = int(usage.get("input_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        price = prices.get(model)
        cost = 0.0
        if price is not None:
            cost = (
                input_tokens * price.input_per_million + output_tokens * price.output_per_million
            ) / 1_000_000
        total += Usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            unpriced_models=frozenset() if price is not None else frozenset({model}),
        )
    return total


class QuestionBudget(UsageMetadataCallbackHandler):
    """Counts the tokens of one run and refuses model calls beyond ``max_tokens``."""

    raise_error = True

    def __init__(self, prices: Mapping[str, ModelPrice], max_tokens: int | None) -> None:
        super().__init__()
        self._prices = prices
        self._max_tokens = max_tokens

    @property
    def usage(self) -> Usage:
        with self._lock:
            snapshot = dict(self.usage_metadata)
        return price_usage(snapshot, self._prices)

    def _check(self) -> None:
        if self._max_tokens is not None and self.usage.tokens >= self._max_tokens:
            raise BudgetExceededError("the token budget for this question is used up")

    def on_chat_model_start(self, serialized: Any, messages: Any, **kwargs: Any) -> None:
        self._check()

    def on_llm_start(self, serialized: Any, prompts: Any, **kwargs: Any) -> None:
        self._check()


def _utc_today() -> dt.date:
    return dt.datetime.now(dt.UTC).date()


class UsageLedger:
    """Usage per user key and UTC day (in memory; only today's entries are kept)."""

    def __init__(self, today: Callable[[], dt.date] = _utc_today) -> None:
        self._today = today
        self._day = today()
        self._usage: dict[str, Usage] = {}
        self._lock = threading.Lock()

    def usage(self, user: str) -> Usage:
        with self._lock:
            self._roll()
            return self._usage.get(user, Usage())

    def add(self, user: str, usage: Usage) -> None:
        with self._lock:
            self._roll()
            self._usage[user] = self._usage.get(user, Usage()) + usage

    def _roll(self) -> None:
        today = self._today()
        if today != self._day:
            self._day = today
            self._usage.clear()


def seconds_until_utc_midnight() -> int:
    now = dt.datetime.now(dt.UTC)
    tomorrow = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(), dt.UTC)
    return max(int((tomorrow - now).total_seconds()), 1)


class BudgetGuard:
    def __init__(self, settings: BudgetSettings, ledger: UsageLedger | None = None) -> None:
        self._settings = settings
        self._ledger = ledger or UsageLedger()

    @property
    def settings(self) -> BudgetSettings:
        return self._settings

    def check(self, user: str) -> None:
        """Raises BudgetExceededError when the user's daily budget is used up."""
        used = self._ledger.usage(user)
        limits = self._settings
        if (limits.daily_tokens and used.tokens >= limits.daily_tokens) or (
            limits.daily_cost_usd and used.cost_usd >= limits.daily_cost_usd
        ):
            raise BudgetExceededError(
                "Your daily assistant budget is used up; it resets at 00:00 UTC.",
                retry_after_seconds=seconds_until_utc_midnight(),
            )

    def question_budget(self, user: str) -> QuestionBudget:
        limits = self._settings
        caps = [limits.question_tokens] if limits.question_tokens else []
        if limits.daily_tokens:
            caps.append(max(limits.daily_tokens - self._ledger.usage(user).tokens, 0))
        return QuestionBudget(limits.prices, min(caps) if caps else None)

    def record(self, user: str, budget: QuestionBudget) -> Usage:
        usage = budget.usage
        self._ledger.add(user, usage)
        if usage.unpriced_models:
            logger.info(
                "Assistant usage without prices",
                extra={"models": sorted(usage.unpriced_models), "tokens": usage.tokens},
            )
        return usage

    def status(self, user: str) -> dict[str, Any]:
        used = self._ledger.usage(user)
        limits = self._settings
        return {
            "date": _utc_today().isoformat(),
            "tokens": used.tokens,
            "cost_usd": round(used.cost_usd, 4),
            "daily_tokens": limits.daily_tokens or None,
            "daily_cost_usd": limits.daily_cost_usd or None,
            "question_tokens": limits.question_tokens or None,
            "cost_complete": not used.unpriced_models,
        }
