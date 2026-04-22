from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from functools import wraps
from typing import Any, Awaitable, Callable, Coroutine, TypeVar
from uuid import UUID, uuid4


class EvaluationStatus(str, Enum):
    PENDING = "PENDING"
    INGESTION_DONE = "INGESTION_DONE"
    BATTLEFIELD_DONE = "BATTLEFIELD_DONE"
    XRAG_DONE = "XRAG_DONE"
    ORACLE_DONE = "ORACLE_DONE"
    FAILED = "FAILED"


class EvaluationMeltDown(RuntimeError):
    """X-RAG 熔断异常：检测到致命风险立即终止评估。"""


@dataclass(slots=True)
class AgentResult:
    agent_name: str
    score: float
    payload: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class EvaluationState:
    evaluation_id: UUID
    candidate_id: UUID
    role_id: str
    status: EvaluationStatus = EvaluationStatus.PENDING
    trace: list[str] = field(default_factory=list)
    agent_results: dict[str, AgentResult] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime | None = None
    failure_reason: str | None = None

    def mark(self, status: EvaluationStatus, line: str) -> None:
        self.status = status
        self.trace.append(line)


T = TypeVar("T")


def retry_with_backoff(
    *,
    max_attempts: int = 3,
    base_delay_seconds: float = 0.2,
    max_delay_seconds: float = 2.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError),
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Coroutine[Any, Any, T]]]:
    def decorator(func: Callable[..., Awaitable[T]]) -> Callable[..., Coroutine[Any, Any, T]]:
        @wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> T:
            attempt: int = 1
            while True:
                try:
                    return await func(*args, **kwargs)
                except retryable_exceptions:
                    if attempt >= max_attempts:
                        raise
                    backoff: float = min(max_delay_seconds, base_delay_seconds * (2 ** (attempt - 1)))
                    jitter: float = random.uniform(0.0, backoff * 0.2)
                    await asyncio.sleep(backoff + jitter)
                    attempt += 1

        return wrapper

    return decorator


class WorkflowOrchestrator:
    def __init__(self) -> None:
        self.agent_order: tuple[str, ...] = ("ingestion", "battlefield", "xrag", "oracle")

    @retry_with_backoff()
    async def run_ingestion(self, state: EvaluationState) -> AgentResult:
        await asyncio.sleep(0.02)
        score: float = random.uniform(6.5, 9.3)
        payload: dict[str, Any] = {
            "candidate_dna": {
                "strength_tags": ["distributed_systems", "fastapi", "postgresql"],
                "risk_tags": ["locking_strategy"],
            }
        }
        return AgentResult(agent_name="ingestion", score=score, payload=payload)

    @retry_with_backoff()
    async def run_battlefield(self, state: EvaluationState) -> AgentResult:
        await asyncio.sleep(0.02)
        score: float = random.uniform(5.8, 9.2)
        payload: dict[str, Any] = {
            "battlefield_blueprint": {
                "scenario": "fastapi_supabase_concurrency_breach",
                "required_fixes": ["idempotency_key", "row_level_security", "transaction_boundary"],
            }
        }
        return AgentResult(agent_name="battlefield", score=score, payload=payload)

    @retry_with_backoff()
    async def run_xrag(self, state: EvaluationState) -> AgentResult:
        await asyncio.sleep(0.02)
        security_score: float = random.uniform(2.5, 9.5)
        fatal_vulns: list[str] = []
        if security_score < 4.0:
            fatal_vulns.append("critical_logic_fragility")
        if random.random() < 0.15:
            fatal_vulns.append("depends_injection_bypass")

        payload: dict[str, Any] = {
            "security_score": round(security_score, 2),
            "fatal_findings": fatal_vulns,
            "injections": ["deadlock", "await_missing", "depends_injection"],
        }
        return AgentResult(agent_name="xrag", score=security_score, payload=payload, warnings=fatal_vulns)

    @retry_with_backoff()
    async def run_oracle(self, state: EvaluationState) -> AgentResult:
        await asyncio.sleep(0.02)
        score: float = random.uniform(5.0, 9.8)
        payload: dict[str, Any] = {
            "oracle_packet": {
                "vector_dim": 1024,
                "json_report_ready": True,
            }
        }
        return AgentResult(agent_name="oracle", score=score, payload=payload)

    def _circuit_breaker(self, xrag_result: AgentResult) -> None:
        security_score: float = float(xrag_result.payload.get("security_score", 0.0))
        fatal_findings: list[str] = list(xrag_result.payload.get("fatal_findings", []))
        if security_score < 4.0 or len(fatal_findings) > 0:
            raise EvaluationMeltDown(
                f"X-RAG 熔断: security_score={security_score}, fatal_findings={fatal_findings}"
            )

    async def evaluate(self, *, candidate_id: UUID, role_id: str) -> EvaluationState:
        state: EvaluationState = EvaluationState(
            evaluation_id=uuid4(),
            candidate_id=candidate_id,
            role_id=role_id,
        )

        try:
            ingestion: AgentResult = await self.run_ingestion(state)
            state.agent_results["ingestion"] = ingestion
            state.mark(EvaluationStatus.INGESTION_DONE, "ingestion_completed")

            battlefield: AgentResult = await self.run_battlefield(state)
            state.agent_results["battlefield"] = battlefield
            state.mark(EvaluationStatus.BATTLEFIELD_DONE, "battlefield_completed")

            xrag: AgentResult = await self.run_xrag(state)
            state.agent_results["xrag"] = xrag
            self._circuit_breaker(xrag)
            state.mark(EvaluationStatus.XRAG_DONE, "xrag_completed")

            oracle: AgentResult = await self.run_oracle(state)
            state.agent_results["oracle"] = oracle
            state.mark(EvaluationStatus.ORACLE_DONE, "oracle_completed")
        except EvaluationMeltDown as err:
            state.status = EvaluationStatus.FAILED
            state.failure_reason = str(err)
            state.trace.append("evaluation_meltdown")
        except Exception as err:  # noqa: BLE001
            state.status = EvaluationStatus.FAILED
            state.failure_reason = f"unexpected_failure: {err}"
            state.trace.append("unexpected_failure")
        finally:
            state.ended_at = datetime.now(timezone.utc)

        return state


async def _demo() -> None:
    orchestrator: WorkflowOrchestrator = WorkflowOrchestrator()
    state: EvaluationState = await orchestrator.evaluate(candidate_id=uuid4(), role_id="backend_l9")
    print(
        {
            "evaluation_id": str(state.evaluation_id),
            "candidate_id": str(state.candidate_id),
            "status": state.status.value,
            "failure_reason": state.failure_reason,
            "trace": state.trace,
            "agents": list(state.agent_results.keys()),
        }
    )


if __name__ == "__main__":
    asyncio.run(_demo())
