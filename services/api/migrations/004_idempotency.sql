DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='verimed_mutation') THEN
   CREATE ROLE verimed_mutation NOLOGIN NOSUPERUSER NOBYPASSRLS;
 END IF;
END $$;
-- statement-break
GRANT verimed_mutation TO CURRENT_USER;
-- statement-break
GRANT USAGE ON SCHEMA public TO verimed_mutation;
-- statement-break
CREATE TABLE public.mutation_requests (
 tenant_id uuid NOT NULL,
 actor_hash text NOT NULL CHECK (actor_hash ~ '^[a-f0-9]{64}$'),
 operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_.]{0,63}$'),
 key_hash text NOT NULL CHECK (key_hash ~ '^[a-f0-9]{64}$'),
 request_hash text NOT NULL CHECK (request_hash ~ '^[a-f0-9]{64}$'),
 owner_hash text NOT NULL CHECK (owner_hash ~ '^[a-f0-9]{64}$'),
 operation_id uuid NOT NULL,
 state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','COMPLETED','UNKNOWN')),
 resource_id uuid,
 outcome text CHECK (outcome IN ('ACCEPTED','COMPLETED')),
 http_status integer CHECK (http_status IN (200,201,202)),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (tenant_id,actor_hash,operation,key_hash),
 UNIQUE (tenant_id,operation_id),
 CHECK ((state='COMPLETED' AND resource_id IS NOT NULL AND outcome IS NOT NULL AND http_status IS NOT NULL)
   OR (state IN ('PENDING','UNKNOWN') AND resource_id IS NULL AND outcome IS NULL AND http_status IS NULL))
);
-- statement-break
ALTER TABLE public.mutation_requests ENABLE ROW LEVEL SECURITY;
-- statement-break
ALTER TABLE public.mutation_requests FORCE ROW LEVEL SECURITY;
-- statement-break
CREATE POLICY mutation_scope ON public.mutation_requests
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND actor_hash=nullif(current_setting('app.actor_hash',true),''))
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid
 AND actor_hash=nullif(current_setting('app.actor_hash',true),''));
-- statement-break
REVOKE ALL ON public.mutation_requests FROM PUBLIC,verimed_api;
-- statement-break
GRANT SELECT,INSERT ON public.mutation_requests TO verimed_mutation;
-- statement-break
GRANT UPDATE(state,resource_id,outcome,http_status) ON public.mutation_requests TO verimed_mutation;
