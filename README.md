# 归心笔试项目说明

## 项目定位

本项目实现了一套面向 `Python FastAPI + Supabase(PostgreSQL + pgvector)` 的 L9 级动态评估与混合检索方案，核心目标是：

- 将候选人评估从静态题库升级为动态沙盒战役
- 用可审计的数据契约输出认证结果（向量 + JSON 报告 + 防伪标识）
- 用工业级分层检索链路完成 B 端混合搜索（关键词 + 向量 + RRF + 策略重排）

---

## 核心链路（4 Agent）

流程固定为：

`Ingestion -> Battlefield -> X-RAG -> Oracle`

- **Ingestion Agent**：将简历提取为结构化 `Candidate_DNA`
- **Battlefield Agent**：渲染可执行战场（代码残卷/业务高压场景）
- **X-RAG Agent**：进行防伪对抗，注入异常并追问（含 `await` 缺失、`Depends/RLS` 漏洞）
- **Oracle Judge Agent**：受控确权，输出 1024 维能力向量与报告字段

---

## 目录结构

```text
归心笔试/
├─ schema.md                         # 原始 DDL
├─ 方案设计.md                        # 方案主文档（分层能力/检索设计）
├─ 出题和检索重构方案.md               # 动态出题与混检重构法典
├─ task1/
│  └─ 4-agent-system-prompts-final.md
├─ task2/
│  ├─ workflow_orchestrator.py
│  ├─ report_schema.py
│  └─ certification_report.schema.json
├─ task3/
│  ├─ ddl_issues_analysis.md
│  └─ schema_v2_supabase.sql
└─ task4/
   └─ search_pipeline.py
```

---

## 各 Task 交付说明

### Task 1：Agent System Prompt

文件：`task1/4-agent-system-prompts-final.md`

- 4 个 Agent 的高压 Prompt 完整定义
- 使用 XML 嵌套逻辑与伪代码协议
- 强制 JSON 输出策略
- X-RAG 已包含异常注入与安全扫描规则（A-F）

### Task 2：编排与报告 Schema

文件：

- `task2/workflow_orchestrator.py`
- `task2/report_schema.py`
- `task2/certification_report.schema.json`

能力点：

- `EvaluationState` 上下文在 Agent 间传递
- `EvaluationMeltDown` 熔断（X-RAG 安全分 < 4.0 或致命脆弱点）
- `retry_with_backoff` 指数退避重试
- `GeekCertificationReport` Pydantic 模型 + Draft-07 JSON Schema 导出
- `vector_1024` 强制 `minItems/maxItems = 1024`
- `generate_mock_candidate()` 动态生成极客风格 Mock 候选人数据

### Task 3：DDL 审计与重构

文件：

- `task3/ddl_issues_analysis.md`
- `task3/schema_v2_supabase.sql`

能力点：

- 高并发向量检索场景下死锁/索引失效风险定位
- Supabase PostgreSQL v2 DDL：主外键优化、HNSW 索引、无缝迁移逻辑
- 与全项目统一为 **1024 维**能力口径

### Task 4：混合搜索管线

文件：`task4/search_pipeline.py`

能力点：

- 手写 `reciprocal_rank_fusion`（RRF）
- 三层路由：
  - L1 粗排：Mock 向量路 + 关键词路并发召回
  - L2 精排：RRF 秩融合
  - L3 策略重排：防伪优先与人才池策略
- FastAPI 接口：`POST /v1/search/hybrid`

---

## 运行说明

> 建议 Python 3.11+

### 1) 安装依赖

```bash
pip install fastapi uvicorn pydantic
```

### 2) 生成报告 Schema（Task2）

```bash
cd task2
python report_schema.py
```

执行后会生成/更新：

- `task2/certification_report.schema.json`

### 3) 运行工作流编排 Demo（Task2）

```bash
cd task2
python workflow_orchestrator.py
```

### 4) 启动混合检索 API（Task4）

```bash
cd task4
python search_pipeline.py
```

或：

```bash
cd task4
uvicorn search_pipeline:app --reload --port 8000
```

### 5) 调用搜索接口

```bash
curl -X POST "http://127.0.0.1:8000/v1/search/hybrid" \
  -H "Content-Type: application/json" \
  -d "{\"query\":\"需要一个能处理高并发和Redis死锁的后端\",\"top_k\":10}"
```

---

## 一致性口径（重要）

项目已统一以下核心约束：

- 能力向量维度：`1024`
- Agent 主流程：`Ingestion -> Battlefield -> X-RAG -> Oracle`
- X-RAG 熔断阈值：`security_score < 4.0`
- 报告输出：`vector_1024 + radar_data + anti_counterfeit`
- 检索融合算法：`RRF(k=60)` 基于秩融合

---

## 工程注意事项

- 当前检索与评估调用均为 Mock/模拟实现，用于验证架构与协议，不连接真实数据库
- 生产化落地时应接入：
  - Supabase Auth/RLS 上下文
  - 真正的 pgvector 检索与 JSONB/BM25 索引策略
  - 签名私钥托管（替换模拟 `L9_AUTH_SIG`）
  - 全链路审计日志与可观测性

