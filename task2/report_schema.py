from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


Float0To10 = Annotated[
    float,
    Field(
        ge=0.0,
        le=10.0,
        description="L9 判别标尺：0.0=不可用，10.0=可在高压生产环境独立负责。",
    ),
]

Vector1024 = Annotated[
    list[float],
    Field(
        min_length=1024,
        max_length=1024,
        description="1024维受控能力向量，每一维映射固定原子能力索引，不允许变长或稀释。",
    ),
]


class CandidateProject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str = Field(description="项目代号，需体现工程强度。")
    domain: str = Field(description="技术战区：分布式、存储、调度、可观测性。")
    impact: str = Field(description="可量化战果，必须包含吞吐/延迟/稳定性指标。")
    tech_stack: list[str] = Field(
        min_length=2,
        description="核心技术栈，不接受空泛名词。",
    )


class CandidateDNA(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: UUID = Field(description="候选人唯一标识。")
    codename: str = Field(description="候选人战术代号，要求可追踪。")
    target_role: str = Field(description="目标岗位，不允许通用描述。")
    years_of_experience: Annotated[float, Field(ge=0.0, le=30.0)]
    top_skills: list[str] = Field(
        min_length=3,
        max_length=12,
        description="经过验证的硬技能清单，用于检索与防伪交叉校验。",
    )
    flagship_projects: list[CandidateProject] = Field(
        min_length=2,
        max_length=6,
        description="高压项目证据，支撑 Oracle 判分与前端溯源展示。",
    )
    generated_at: datetime = Field(description="DNA生成时间，ISO 8601 UTC。")


class RadarData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code_quality: Float0To10 = Field(description="代码洁净度、边界处理与可维护性。")
    security_awareness: Float0To10 = Field(description="鉴权、RLS、注入防护、密钥隔离能力。")
    architectural_depth: Float0To10 = Field(description="架构分层、弹性设计、容量推演能力。")
    logic_rigor: Float0To10 = Field(description="推理严谨度、故障归因闭环、反例处理能力。")
    real_world_problem_solving: Float0To10 = Field(description="真实生产问题处置效率与质量。")


class AntiCounterfeit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fingerprint: Annotated[
        str,
        Field(
            pattern=r"^[a-f0-9]{64}$",
            description="报告正文的 SHA-256 指纹（hex 小写），用于完整性确权。",
        ),
    ]
    signature: str = Field(
        pattern=r"^L9_AUTH_SIG:[A-F0-9]{24,128}$",
        description="L9 模拟数字签名，服务端私钥链路应在生产替换为真实签名。",
    )
    timestamp: datetime = Field(description="签发时间，严格 ISO 8601。")


class GeekCertificationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_id: UUID = Field(description="认证报告ID。")
    candidate_dna: CandidateDNA = Field(description="候选人结构化 DNA。")
    radar_data: RadarData = Field(description="雷达图五维评分。")
    vector_1024: Vector1024
    anti_counterfeit: AntiCounterfeit = Field(description="防伪确权字段。")
    summary: str = Field(
        min_length=40,
        max_length=300,
        description="150词级别战役摘要，直击并发、事务、一致性与恢复力。",
    )


def generate_mock_candidate(seed: int | None = None) -> CandidateDNA:
    rng: random.Random = random.Random(seed)

    codenames: list[str] = ["IRON-THREAD", "NOVA-LOCK", "VECTOR-SMITH", "KERNEL-GUARD", "SHARD-WALKER"]
    roles: list[str] = ["L9_Backend_Architect", "L9_Distributed_Systems_Lead", "L9_Infrastructure_Engineer"]
    skills_pool: list[str] = [
        "Python",
        "FastAPI",
        "Supabase",
        "PostgreSQL",
        "pgvector",
        "AsyncIO",
        "Redis",
        "Kubernetes",
        "OpenTelemetry",
        "Pydantic",
        "Chaos Engineering",
    ]
    domains: list[str] = ["consensus", "high_concurrency", "storage", "reliability", "security"]
    impacts: list[str] = [
        "将P99延迟从420ms压缩至85ms，峰值QPS提升3.4倍",
        "重构分布式锁回收路径，死锁事件月均下降至0",
        "通过异步批处理与幂等键治理，错误重放率下降92%",
        "引入熔断与舱壁隔离，故障扩散半径缩小80%",
    ]
    project_names: list[str] = [
        "Raft-Fusion Control Plane",
        "EdgeLock Zero-Trust Gateway",
        "Nebula Queue Reconciler",
        "SupraCache Conflict Resolver",
        "ShardPulse Observability Mesh",
    ]

    top_skills: list[str] = rng.sample(skills_pool, k=6)
    projects: list[CandidateProject] = []
    for _ in range(3):
        projects.append(
            CandidateProject(
                project_name=rng.choice(project_names),
                domain=rng.choice(domains),
                impact=rng.choice(impacts),
                tech_stack=rng.sample(skills_pool, k=4),
            )
        )

    return CandidateDNA(
        candidate_id=uuid4(),
        codename=rng.choice(codenames),
        target_role=rng.choice(roles),
        years_of_experience=round(rng.uniform(4.0, 14.0), 1),
        top_skills=top_skills,
        flagship_projects=projects,
        generated_at=datetime.now(timezone.utc),
    )


def _generate_vector_1024(seed: int | None = None) -> list[float]:
    rng: random.Random = random.Random(seed)
    return [round(rng.uniform(0.0, 1.0), 6) for _ in range(1024)]


def _build_fingerprint_payload(report: GeekCertificationReport) -> str:
    payload: dict[str, Any] = report.model_dump(mode="json")
    payload["anti_counterfeit"] = None
    canonical: str = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    return canonical


def build_mock_report(seed: int | None = None) -> GeekCertificationReport:
    rng: random.Random = random.Random(seed)
    dna: CandidateDNA = generate_mock_candidate(seed=seed)
    vector: list[float] = _generate_vector_1024(seed=seed)

    report: GeekCertificationReport = GeekCertificationReport(
        report_id=uuid4(),
        candidate_dna=dna,
        radar_data=RadarData(
            code_quality=round(rng.uniform(7.0, 9.8), 2),
            security_awareness=round(rng.uniform(6.5, 9.6), 2),
            architectural_depth=round(rng.uniform(7.2, 9.9), 2),
            logic_rigor=round(rng.uniform(7.0, 9.7), 2),
            real_world_problem_solving=round(rng.uniform(6.8, 9.8), 2),
        ),
        vector_1024=vector,
        anti_counterfeit=AntiCounterfeit(
            fingerprint="0" * 64,
            signature="L9_AUTH_SIG:" + ("A" * 24),
            timestamp=datetime.now(timezone.utc),
        ),
        summary=(
            "候选人在高并发 FastAPI + Supabase 战场中完成锁冲突消解、异步竞态收敛与RLS旁路修复，"
            "具备在真实生产流量下执行可回滚发布与故障隔离的工程能力。"
        ),
    )

    digest_input: str = _build_fingerprint_payload(report)
    fingerprint: str = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()
    signature: str = f"L9_AUTH_SIG:{fingerprint[:48].upper()}"
    signed_at: datetime = datetime.now(timezone.utc).replace(microsecond=0)

    report.anti_counterfeit = AntiCounterfeit(
        fingerprint=fingerprint,
        signature=signature,
        timestamp=signed_at,
    )
    return report


def _draft2020_to_draft7(schema: dict[str, Any]) -> dict[str, Any]:
    converted: dict[str, Any] = dict(schema)
    converted["$schema"] = "http://json-schema.org/draft-07/schema#"

    if "$defs" in converted:
        defs: Any = converted.pop("$defs")
        converted["definitions"] = defs

    text: str = json.dumps(converted, ensure_ascii=False)
    text = text.replace("#/$defs/", "#/definitions/")
    return json.loads(text)


def export_json_schema(target_path: Path) -> dict[str, Any]:
    raw_schema: dict[str, Any] = GeekCertificationReport.model_json_schema()
    schema_v7: dict[str, Any] = _draft2020_to_draft7(raw_schema)
    target_path.write_text(json.dumps(schema_v7, ensure_ascii=False, indent=2), encoding="utf-8")
    return schema_v7


if __name__ == "__main__":
    output: Path = Path(__file__).resolve().parent / "certification_report.schema.json"
    exported_schema: dict[str, Any] = export_json_schema(output)
    mock_report: GeekCertificationReport = build_mock_report(seed=int(datetime.now().timestamp()) % 100000)
    print(json.dumps({"schema_path": str(output), "schema_title": exported_schema.get("title")}, ensure_ascii=False))
    print(mock_report.model_dump_json(indent=2))
