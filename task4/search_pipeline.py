from __future__ import annotations

import asyncio
import hashlib
import random
from typing import Annotated

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str,
        Field(
            min_length=3,
            max_length=500,
            description="检索语句，直接驱动关键词路与向量路召回。",
        ),
    ]
    top_k: Annotated[
        int,
        Field(
            ge=1,
            le=100,
            description="最终返回的候选人数上限。",
        ),
    ] = 10


class CandidateScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(description="候选人唯一ID。")
    fused_score: float = Field(description="RRF 融合得分。")
    has_cert_fingerprint: bool = Field(description="是否具备防伪确权标识。")
    is_l9_internal: bool = Field(description="是否属于 L9 内部人才库。")
    strategic_boost: float = Field(description="策略重排附加分。")
    final_score: float = Field(description="策略重排后的最终排序分。")


class StageReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vector_hits: list[str] = Field(default_factory=list, description="向量检索召回ID。")
    keyword_hits: list[str] = Field(default_factory=list, description="关键词检索召回ID。")
    fused_hits: list[str] = Field(default_factory=list, description="RRF 融合去重后ID。")
    dropped_by_policy: list[str] = Field(default_factory=list, description="被硬过滤淘汰的ID。")


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    top_k: int
    total_candidates_after_fusion: int
    stage_report: StageReport
    results: list[CandidateScore]


def _seed_from_query(query: str) -> int:
    digest: str = hashlib.sha256(query.encode("utf-8")).hexdigest()[:16]
    return int(digest, 16)


def reciprocal_rank_fusion(
    vector_results: list[str],
    keyword_results: list[str],
    k: int = 60,
) -> list[tuple[str, float]]:
    """
    手写 RRF 核心算法:
    score = Σ(1 / (k + rank))

    这里我们把 rank 视为 1-based 排名，避免第一名出现过强偏置。
    为什么用 RRF:
    - 向量路和关键词路分布不同，原始分值不可直接线性叠加。
    - RRF 只依赖秩信息，在工业检索系统中更稳健，能抗“单路分值标定漂移”。
    """
    if k <= 0:
        raise ValueError("RRF k 必须为正数。")

    fused_scores: dict[str, float] = {}
    for rank, candidate_id in enumerate(vector_results, start=1):
        fused_scores[candidate_id] = fused_scores.get(candidate_id, 0.0) + (1.0 / (k + rank))
    for rank, candidate_id in enumerate(keyword_results, start=1):
        fused_scores[candidate_id] = fused_scores.get(candidate_id, 0.0) + (1.0 / (k + rank))

    return sorted(fused_scores.items(), key=lambda item: item[1], reverse=True)


async def mock_vector_search(query: str, limit: int = 80) -> list[str]:
    """
    模拟向量检索 RPC:
    - 严禁连真实库
    - 用 query 派生种子，保证同 query 输出稳定，便于压测与回归验证
    """
    await asyncio.sleep(0.02)
    rng: random.Random = random.Random(_seed_from_query(query) + 17)
    pool_size: int = max(200, limit * 3)
    pool: list[str] = [f"CAND-{idx:05d}" for idx in range(1, pool_size + 1)]
    return rng.sample(pool, k=min(limit, len(pool)))


async def mock_keyword_search(query: str, limit: int = 80) -> list[str]:
    """
    模拟关键词检索 RPC（BM25 路）:
    与向量路使用不同种子扰动，制造可控差异，便于验证融合价值。
    """
    await asyncio.sleep(0.02)
    rng: random.Random = random.Random(_seed_from_query(query) + 53)
    pool_size: int = max(220, limit * 3)
    pool: list[str] = [f"CAND-{idx:05d}" for idx in range(1, pool_size + 1)]
    return rng.sample(pool, k=min(limit, len(pool)))


def _candidate_flags(candidate_id: str) -> tuple[bool, bool]:
    """
    业务策略标识:
    - has_cert_fingerprint: 模拟是否具备确权标识
    - is_l9_internal: 模拟是否为 L9 内部人才池
    """
    numeric_id: int = int(candidate_id.split("-")[1])
    has_cert_fingerprint: bool = (numeric_id % 3) != 0
    is_l9_internal: bool = (numeric_id % 7) == 0
    return has_cert_fingerprint, is_l9_internal


def strategic_rerank(
    fused_results: list[tuple[str, float]],
    top_k: int,
) -> tuple[list[CandidateScore], list[str]]:
    """
    L3 策略重排:
    - 先做硬过滤: 无确权标识直接淘汰（防伪优先）
    - 再做业务加权: L9 内部人才池给定小幅 boost

    为什么拆 L1-L3:
    1) L1 负责高速召回，吞吐优先；
    2) L2 负责跨模态秩融合，相关性优先；
    3) L3 负责业务策略和风控约束，商业规则优先。
    这是工业检索常见的“性能-相关性-策略”解耦架构。
    """
    scored: list[CandidateScore] = []
    dropped: list[str] = []

    for candidate_id, fused_score in fused_results:
        has_cert_fingerprint, is_l9_internal = _candidate_flags(candidate_id)
        if not has_cert_fingerprint:
            dropped.append(candidate_id)
            continue

        strategic_boost: float = 0.03 if is_l9_internal else 0.0
        final_score: float = fused_score + strategic_boost
        scored.append(
            CandidateScore(
                candidate_id=candidate_id,
                fused_score=round(fused_score, 8),
                has_cert_fingerprint=has_cert_fingerprint,
                is_l9_internal=is_l9_internal,
                strategic_boost=strategic_boost,
                final_score=round(final_score, 8),
            )
        )

    scored.sort(key=lambda item: item.final_score, reverse=True)
    return scored[:top_k], dropped


async def run_hybrid_search_pipeline(query: str, top_k: int) -> SearchResponse:
    # L1 - 粗排: 并发执行向量路 + 关键词路
    vector_hits, keyword_hits = await asyncio.gather(
        mock_vector_search(query=query, limit=80),
        mock_keyword_search(query=query, limit=80),
    )

    # L2 - 精排: RRF 秩融合
    fused_ranked: list[tuple[str, float]] = reciprocal_rank_fusion(
        vector_results=vector_hits,
        keyword_results=keyword_hits,
        k=60,
    )
    fused_hit_ids: list[str] = [candidate_id for candidate_id, _ in fused_ranked]

    # L3 - 策略重排: 硬过滤 + 业务 boost + Top-K 裁切
    final_results, dropped_ids = strategic_rerank(fused_ranked, top_k=top_k)

    return SearchResponse(
        query=query,
        top_k=top_k,
        total_candidates_after_fusion=len(fused_ranked),
        stage_report=StageReport(
            vector_hits=vector_hits,
            keyword_hits=keyword_hits,
            fused_hits=fused_hit_ids,
            dropped_by_policy=dropped_ids,
        ),
        results=final_results,
    )


app = FastAPI(title="L9 Hybrid Search Pipeline", version="1.0.0")


@app.post("/v1/search/hybrid", response_model=SearchResponse)
async def hybrid_search_endpoint(payload: SearchRequest) -> SearchResponse:
    return await run_hybrid_search_pipeline(query=payload.query, top_k=payload.top_k)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("search_pipeline:app", host="0.0.0.0", port=8000, reload=True)
