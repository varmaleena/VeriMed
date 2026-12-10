DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='verimed_ingestion') THEN
  CREATE ROLE verimed_ingestion NOLOGIN NOSUPERUSER NOBYPASSRLS;
 END IF;
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='verimed_simulator_api') THEN
  CREATE ROLE verimed_simulator_api NOLOGIN NOSUPERUSER NOBYPASSRLS;
 END IF;
END $$;
-- statement-break
GRANT verimed_ingestion,verimed_simulator_api TO CURRENT_USER;
-- statement-break
GRANT USAGE ON SCHEMA public TO verimed_ingestion,verimed_simulator_api;
-- statement-break
CREATE TABLE public.ingestion_runs (
 tenant_id uuid NOT NULL,
 id uuid NOT NULL,
 actor_id uuid NOT NULL,
 fhir_patient_id text NOT NULL CHECK (fhir_patient_id ~ '^[A-Za-z0-9.-]{1,64}$'),
 stage text NOT NULL DEFAULT 'PLANNING' CHECK (stage IN ('PLANNING','DIALOGUE','AUDIO','SCRIBE','NORMALIZING','READY','FAILED')),
 mode text NOT NULL DEFAULT 'organic' CHECK (mode IN ('organic','injected')),
 execution_arn text,
 source_info jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(source_info)='object'),
 usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage)='object'),
 failure_reason text CHECK (failure_reason IN ('GENERATION_FAILED','SCRIBE_FAILED','NORMALIZATION_FAILED','WORKFLOW_FAILED','WORKFLOW_EXPIRED')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (tenant_id,id),
 CHECK ((stage='FAILED' AND failure_reason IS NOT NULL) OR (stage<>'FAILED' AND failure_reason IS NULL))
);
-- statement-break
ALTER TABLE public.ingestion_runs ENABLE ROW LEVEL SECURITY;
-- statement-break
ALTER TABLE public.ingestion_runs FORCE ROW LEVEL SECURITY;
-- statement-break
CREATE POLICY tenant_scope ON public.ingestion_runs
USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
-- statement-break
REVOKE ALL ON public.ingestion_runs FROM PUBLIC;
-- statement-break
GRANT SELECT ON public.ingestion_runs TO verimed_api,verimed_simulator_api,verimed_ingestion;
-- statement-break
GRANT INSERT ON public.ingestion_runs TO verimed_simulator_api;
-- statement-break
GRANT UPDATE(execution_arn) ON public.ingestion_runs TO verimed_simulator_api;
-- statement-break
GRANT UPDATE(stage,source_info,usage,failure_reason,updated_at) ON public.ingestion_runs TO verimed_ingestion;
-- statement-break
GRANT SELECT,INSERT ON public.patients,public.encounters,public.audio_assets,public.transcripts,public.transcript_turns,public.transcript_words,public.note_versions TO verimed_ingestion;
-- statement-break
GRANT UPDATE(status) ON public.encounters TO verimed_ingestion;
