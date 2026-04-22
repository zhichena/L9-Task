# DDL 缺陷分析（高并发向量检索场景）

## 1. 潜在死锁链路

### 1.1 跨触发器更新同一候选人导致锁序不一致
- `assessments` 状态变更触发 `trigger_update_assessment_embedding()`
- `personal_profiles` 变更触发 `trigger_generate_resume_embedding()`
- 两条链路都可能更新 `candidates` 与 `embedding_queue`
- 若事务锁顺序不一致（如 A: `assessments -> candidates -> embedding_queue`，B: `personal_profiles -> embedding_queue -> candidates`），高并发下会形成环形等待

### 1.2 队列表唯一约束热点导致等待放大
- `embedding_queue` 上存在唯一键 `(candidate_id, embedding_type)`
- 并发 `INSERT ... ON CONFLICT DO UPDATE` 同一候选人同一向量类型时，会在唯一索引页形成热点
- 在高压下会显著增加锁等待，扩大死锁窗口

### 1.3 向量列更新带来的长事务占锁
- `candidates` 同时维护多个 HNSW 索引（`assessment_embedding` / `resume_embedding` / `skill_vector`）
- 向量更新触发索引维护成本高，事务持续时间拉长，行锁保持更久
- 与队列处理、状态回写叠加时，容易形成“慢事务 + 热行冲突”

## 2. 索引失效与性能退化点

### 2.1 队列消费查询与索引不匹配
- 典型消费模式：`WHERE status='pending' ORDER BY created_at LIMIT N FOR UPDATE SKIP LOCKED`
- 仅有 `status` 与 `created_at` 分离索引，缺失 `(status, created_at, id)` 复合索引
- 导致排序/回表开销增大，吞吐下降

### 2.2 向量检索与业务过滤协同不足
- 向量检索通常附带过滤条件（如可见性、私库、城市、企业来源）
- 若过滤与 ANN 查询策略不协同，会出现“向量召回后大量被过滤”现象
- 结果是命中不足、补扫增多、延迟抖动

### 2.3 重复索引带来的写放大
- `personal_profiles.resume_text` 存在重复 FTS GIN 索引（表达式等价）
- 重复索引会增加写成本、vacuum 压力和缓存污染

### 2.4 低基数字段索引在数据倾斜后失效
- 多个布尔/枚举字段索引在分布改变后选择性变差
- 优化器可能退回顺序扫描，导致并发场景下响应不稳定

## 3. 优化目标

- 固化事务锁顺序，降低环形等待概率
- 将向量重算改为队列驱动短事务，削减主事务持锁时间
- 针对队列消费和检索路径建立“可命中”的复合/部分索引
- 通过维度约束和 HNSW 参数规范化，提高检索稳定性与可维护性
- 提供可回滚、分阶段、低停机风险的无缝迁移方案

## 4. 证据片段（来自 `schema.md`）

### 4.1 跨触发器并发写链路

```sql
create trigger after_assessment_complete
after
update on assessments for EACH row when (
  new.status::text = 'scored'::text
  and old.status::text <> 'scored'::text
)
execute FUNCTION trigger_update_assessment_embedding ();
```

```sql
create trigger after_resume_upload
after INSERT
or
update on personal_profiles for EACH row when (new.resume_text is not null)
execute FUNCTION trigger_generate_resume_embedding ();
```

### 4.2 向量列与 HNSW 索引共存（更新成本高）

```sql
create table public.candidates (
  -- ...
  skill_vector extensions.vector null,
  assessment_embedding extensions.vector null,
  resume_embedding extensions.vector null,
  -- ...
);
```

```sql
create index IF not exists idx_candidates_assessment_embedding_hnsw on public.candidates using hnsw (assessment_embedding extensions.vector_cosine_ops)
with
  (m = '16', ef_construction = '64') TABLESPACE pg_default;

create index IF not exists idx_candidates_resume_embedding_hnsw on public.candidates using hnsw (resume_embedding extensions.vector_cosine_ops)
with
  (m = '16', ef_construction = '64') TABLESPACE pg_default;

create index IF not exists idx_candidates_skill_vector_hnsw on public.candidates using hnsw (skill_vector extensions.vector_cosine_ops)
with
  (m = '16', ef_construction = '64') TABLESPACE pg_default;
```

### 4.3 队列表唯一键热点

```sql
create table public.embedding_queue (
  id uuid not null default gen_random_uuid (),
  candidate_id uuid not null,
  embedding_type character varying(20) not null,
  -- ...
  constraint embedding_queue_candidate_id_embedding_type_key unique (candidate_id, embedding_type),
  constraint embedding_queue_candidate_id_fkey foreign KEY (candidate_id) references candidates (id) on delete CASCADE
  -- ...
);
```

```sql
create index IF not exists idx_embedding_queue_created on public.embedding_queue using btree (created_at) TABLESPACE pg_default;
create index IF not exists idx_embedding_queue_status on public.embedding_queue using btree (status) TABLESPACE pg_default;
```

### 4.4 重复 FTS 索引

```sql
create index IF not exists idx_personal_profiles_resume_text_fts on public.personal_profiles using gin (
  to_tsvector(
    'simple'::regconfig,
    COALESCE(resume_text, ''::text)
  )
) TABLESPACE pg_default;
```

```sql
create index IF not exists idx_personal_profiles_resume_text_gin on public.personal_profiles using gin (
  to_tsvector(
    'simple'::regconfig,
    COALESCE(resume_text, ''::text)
  )
) TABLESPACE pg_default;
```
