-- =========================================================
-- schema_v2_supabase.sql
-- 目标:
-- 1) 主外键约束优化
-- 2) 高维向量 HNSW 检索设计
-- 3) 无缝迁移(双写 + 回填 + 切流)
-- 适配: Supabase PostgreSQL + pgvector
-- =========================================================

begin;

create extension if not exists vector with schema extensions;

-- ---------------------------------------------------------
-- Phase A: 新结构(与旧表并存, 不破坏现网)
-- ---------------------------------------------------------

-- 1) 候选人主档(去向量化，降低热行写冲突)
create table if not exists public.candidates_v2 (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique,
  real_name varchar(100),
  preferred_city varchar(100),
  is_remote_ok boolean not null default false,
  is_visible boolean not null default true,
  is_private_pool boolean not null default false,
  source_enterprise_id uuid,
  concurrency_count int not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint fk_candidates_v2_user
    foreign key (user_id) references public.users(id) on delete cascade,
  constraint fk_candidates_v2_source_enterprise
    foreign key (source_enterprise_id) references public.employers(id) on delete set null,
  constraint chk_candidates_v2_concurrency
    check (concurrency_count >= 0 and concurrency_count <= 3)
);

-- 2) 向量副表(高并发更新隔离)
-- 与全链路方案统一为 1024 维原子能力口径
create table if not exists public.candidate_vectors_v2 (
  candidate_id uuid primary key,
  vector_version bigint not null default 1,
  -- 兼容旧字段名，语义对齐 capability_vector(1024)
  skill_vector vector(1024),
  assessment_embedding vector(1024),
  resume_embedding vector(1024),
  updated_at timestamptz not null default now(),
  constraint fk_candidate_vectors_v2_candidate
    foreign key (candidate_id) references public.candidates_v2(id) on delete cascade
);

-- 3) 评测表(保留核心关系并强化索引可用性)
create table if not exists public.assessments_v2 (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null,
  job_cert_id uuid not null,
  status varchar(20) not null default 'started',
  started_at timestamptz not null default now(),
  completed_at timestamptz,
  updated_at timestamptz not null default now(),
  constraint fk_assessments_v2_candidate
    foreign key (candidate_id) references public.candidates_v2(id) on delete cascade,
  constraint fk_assessments_v2_job_cert
    foreign key (job_cert_id) references public.job_certifications(id) on delete restrict,
  constraint chk_assessments_v2_status
    check (status in (
      'started','exam_done','interviewing','interview_done',
      'processing','processed','scored','failed_cheating','abandoned'
    ))
);

-- 4) 简历主表(与候选人 1:1)
create table if not exists public.personal_profiles_v2 (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null unique,
  resume_text text,
  resume_url varchar(500),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint fk_profiles_v2_candidate
    foreign key (candidate_id) references public.candidates_v2(id) on delete cascade
);

-- 5) 向量任务队列(替代触发器重事务)
create table if not exists public.embedding_jobs_v2 (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null,
  embedding_type varchar(20) not null,
  vector_version bigint not null,
  status varchar(20) not null default 'pending',
  priority int not null default 100,
  retry_count int not null default 0,
  max_retry int not null default 5,
  last_error text,
  available_at timestamptz not null default now(),
  next_retry_at timestamptz,
  locked_by text,
  locked_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  completed_at timestamptz,
  constraint fk_embedding_jobs_v2_candidate
    foreign key (candidate_id) references public.candidates_v2(id) on delete cascade,
  constraint chk_embedding_jobs_v2_type
    check (embedding_type in ('resume', 'assessment', 'skill_vector', 'capability_vector')),
  constraint chk_embedding_jobs_v2_status
    check (status in ('pending', 'processing', 'retrying', 'completed', 'failed')),
  constraint chk_embedding_jobs_v2_retry
    check (retry_count >= 0 and max_retry >= 0),
  constraint uq_embedding_jobs_v2_dedup
    unique (candidate_id, embedding_type, vector_version)
);

-- ---------------------------------------------------------
-- Phase B: 索引设计 (HNSW + 过滤 + 队列消费)
-- ---------------------------------------------------------

-- 候选人过滤条件索引
create index if not exists idx_candidates_v2_visible
  on public.candidates_v2 (is_visible)
  where is_visible = true;

create index if not exists idx_candidates_v2_private_pool
  on public.candidates_v2 (is_private_pool)
  where is_private_pool = true;

create index if not exists idx_candidates_v2_city
  on public.candidates_v2 (preferred_city);

create index if not exists idx_candidates_v2_source_enterprise
  on public.candidates_v2 (source_enterprise_id)
  where source_enterprise_id is not null;

create index if not exists idx_candidates_v2_concurrency
  on public.candidates_v2 (concurrency_count)
  where concurrency_count < 3;

-- 向量 HNSW 索引(部分索引避免 NULL 污染)
create index if not exists idx_candidate_vectors_v2_skill_hnsw
  on public.candidate_vectors_v2
  using hnsw (skill_vector vector_cosine_ops)
  with (m = 16, ef_construction = 128)
  where skill_vector is not null;

create index if not exists idx_candidate_vectors_v2_assessment_hnsw
  on public.candidate_vectors_v2
  using hnsw (assessment_embedding vector_cosine_ops)
  with (m = 16, ef_construction = 128)
  where assessment_embedding is not null;

create index if not exists idx_candidate_vectors_v2_resume_hnsw
  on public.candidate_vectors_v2
  using hnsw (resume_embedding vector_cosine_ops)
  with (m = 16, ef_construction = 128)
  where resume_embedding is not null;

-- 任务消费核心索引: 匹配 SKIP LOCKED 消费模式
create index if not exists idx_embedding_jobs_v2_claim
  on public.embedding_jobs_v2 (status, priority desc, available_at, created_at, id)
  where status in ('pending', 'retrying');

create index if not exists idx_embedding_jobs_v2_candidate
  on public.embedding_jobs_v2 (candidate_id, created_at desc);

create index if not exists idx_embedding_jobs_v2_locked
  on public.embedding_jobs_v2 (locked_at)
  where status = 'processing';

-- assessments/profile 常用索引
create index if not exists idx_assessments_v2_candidate_status
  on public.assessments_v2 (candidate_id, status);

create index if not exists idx_profiles_v2_resume_fts
  on public.personal_profiles_v2
  using gin (to_tsvector('simple', coalesce(resume_text, '')));

-- ---------------------------------------------------------
-- Phase C: 并发安全函数 (固定锁顺序 + 队列消费)
-- ---------------------------------------------------------

-- 入队: 使用 advisory lock 对 candidate_id 去热点，避免同键并发冲突放大
create or replace function public.enqueue_embedding_job_v2(
  p_candidate_id uuid,
  p_embedding_type varchar,
  p_vector_version bigint,
  p_priority int default 100
) returns void
language plpgsql
as $$
declare
  v_lock_key bigint;
begin
  -- 统一锁顺序第一步: 先拿 candidate 维度 advisory lock
  v_lock_key := ('x' || substr(md5(p_candidate_id::text), 1, 16))::bit(64)::bigint;
  perform pg_advisory_xact_lock(v_lock_key);

  insert into public.embedding_jobs_v2 (
    candidate_id, embedding_type, vector_version, status, priority
  ) values (
    p_candidate_id, p_embedding_type, p_vector_version, 'pending', p_priority
  )
  on conflict (candidate_id, embedding_type, vector_version)
  do update set
    status = case
      when public.embedding_jobs_v2.status in ('completed', 'failed') then 'pending'
      else public.embedding_jobs_v2.status
    end,
    priority = greatest(public.embedding_jobs_v2.priority, excluded.priority),
    updated_at = now();
end;
$$;

-- 消费任务: 事务内 claim + 标记 processing
create or replace function public.claim_embedding_jobs_v2(
  p_worker text,
  p_batch_size int default 20
) returns setof public.embedding_jobs_v2
language sql
as $$
  with picked as (
    select id
    from public.embedding_jobs_v2
    where status in ('pending', 'retrying')
      and coalesce(next_retry_at, available_at) <= now()
    order by priority desc, available_at asc, created_at asc, id asc
    for update skip locked
    limit p_batch_size
  )
  update public.embedding_jobs_v2 j
  set status = 'processing',
      locked_by = p_worker,
      locked_at = now(),
      updated_at = now()
  from picked
  where j.id = picked.id
  returning j.*;
$$;

-- ---------------------------------------------------------
-- Phase D: 无缝迁移逻辑
-- ---------------------------------------------------------

-- 1) 回填主档数据(如果 candidates_v2 为空可执行)
insert into public.candidates_v2 (
  id, user_id, real_name, preferred_city, is_remote_ok, is_visible,
  is_private_pool, source_enterprise_id, concurrency_count, created_at, updated_at
)
select
  c.id, c.user_id, c.real_name, c.preferred_city, coalesce(c.is_remote_ok, false), coalesce(c.is_visible, true),
  coalesce(c.is_private_pool, false), c.source_enterprise_id, coalesce(c.concurrency_count, 0), now(), coalesce(c.updated_at, now())
from public.candidates c
on conflict (id) do nothing;

-- 2) 回填向量数据
insert into public.candidate_vectors_v2 (
  candidate_id, vector_version, skill_vector, assessment_embedding, resume_embedding, updated_at
)
select
  c.id, 1, c.skill_vector, c.assessment_embedding, c.resume_embedding, now()
from public.candidates c
on conflict (candidate_id) do nothing;

-- 3) 回填简历数据
insert into public.personal_profiles_v2 (
  id, candidate_id, resume_text, resume_url, created_at, updated_at
)
select
  p.id, p.candidate_id, p.resume_text, p.resume_url, now(), now()
from public.personal_profiles p
on conflict (candidate_id) do nothing;

-- 4) 双写触发器(迁移窗口保障读写无缝)
create or replace function public.sync_candidates_to_v2()
returns trigger
language plpgsql
as $$
begin
  insert into public.candidates_v2 (
    id, user_id, real_name, preferred_city, is_remote_ok, is_visible,
    is_private_pool, source_enterprise_id, concurrency_count, updated_at
  )
  values (
    new.id, new.user_id, new.real_name, new.preferred_city, coalesce(new.is_remote_ok, false), coalesce(new.is_visible, true),
    coalesce(new.is_private_pool, false), new.source_enterprise_id, coalesce(new.concurrency_count, 0), now()
  )
  on conflict (id) do update set
    user_id = excluded.user_id,
    real_name = excluded.real_name,
    preferred_city = excluded.preferred_city,
    is_remote_ok = excluded.is_remote_ok,
    is_visible = excluded.is_visible,
    is_private_pool = excluded.is_private_pool,
    source_enterprise_id = excluded.source_enterprise_id,
    concurrency_count = excluded.concurrency_count,
    updated_at = now();

  insert into public.candidate_vectors_v2 (
    candidate_id, vector_version, skill_vector, assessment_embedding, resume_embedding, updated_at
  )
  values (
    new.id, 1, new.skill_vector, new.assessment_embedding, new.resume_embedding, now()
  )
  on conflict (candidate_id) do update set
    skill_vector = excluded.skill_vector,
    assessment_embedding = excluded.assessment_embedding,
    resume_embedding = excluded.resume_embedding,
    updated_at = now();

  return new;
end;
$$;

drop trigger if exists trg_sync_candidates_to_v2 on public.candidates;
create trigger trg_sync_candidates_to_v2
after insert or update on public.candidates
for each row execute function public.sync_candidates_to_v2();

-- 5) 兼容读视图 (逐步切换应用查询)
create or replace view public.candidates_search_v2 as
select
  c.id,
  c.user_id,
  c.real_name,
  c.preferred_city,
  c.is_remote_ok,
  c.is_visible,
  c.is_private_pool,
  c.source_enterprise_id,
  c.concurrency_count,
  v.skill_vector as capability_vector,
  v.assessment_embedding,
  v.resume_embedding,
  greatest(c.updated_at, v.updated_at) as updated_at
from public.candidates_v2 c
left join public.candidate_vectors_v2 v
  on v.candidate_id = c.id;

commit;

-- ---------------------------------------------------------
-- Phase E: 切流后清理(手工在稳定观察后执行)
-- ---------------------------------------------------------
-- 1) 应用写入切至 *_v2
-- 2) 读路径切至 candidates_search_v2 或直接 join v2 表
-- 3) 下线旧触发器后，删除双写触发器 trg_sync_candidates_to_v2
-- 4) 经过回归验证后，再考虑移除旧向量列或旧表
