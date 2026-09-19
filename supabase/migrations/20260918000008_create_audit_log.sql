create table public.audit_log (
  id bigserial primary key,
  user_id uuid,
  action text not null check (action in ('read', 'create', 'update', 'delete')),
  table_name text not null,
  row_id uuid,
  ip_address inet,
  user_agent text,
  created_at timestamptz default now()
);

create index idx_audit_log_user_id on public.audit_log(user_id, created_at);
create index idx_audit_log_table on public.audit_log(table_name, created_at);
