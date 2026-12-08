"""Parameterized statements shared by the Data API adapter and real PostgreSQL checks."""

RESERVE = """INSERT INTO public.mutation_requests
 (tenant_id,actor_hash,operation,key_hash,request_hash,owner_hash,operation_id)
 VALUES (CAST(:tenant AS uuid),:actor,:operation,:key,:request,:owner,CAST(:id AS uuid))
 ON CONFLICT (tenant_id,actor_hash,operation,key_hash) DO NOTHING RETURNING operation_id::text AS id"""

READ = """SELECT operation_id::text AS id,request_hash,state,
 resource_id::text AS resource,outcome,http_status,
 created_at < clock_timestamp()-interval '5 minutes' AS stale
 FROM public.mutation_requests WHERE tenant_id=CAST(:tenant AS uuid)
 AND actor_hash=:actor AND operation=:operation AND key_hash=:key"""

COMPLETE = """UPDATE public.mutation_requests SET state='COMPLETED',
 resource_id=CAST(:resource AS uuid),outcome=:outcome,http_status=:status
 WHERE tenant_id=CAST(:tenant AS uuid) AND actor_hash=:actor AND operation=:operation
 AND key_hash=:key AND state='PENDING' AND owner_hash=:owner AND operation_id=CAST(:id AS uuid)
 RETURNING operation_id::text AS id"""

UNKNOWN = """UPDATE public.mutation_requests SET state='UNKNOWN'
 WHERE tenant_id=CAST(:tenant AS uuid) AND actor_hash=:actor AND operation=:operation
 AND key_hash=:key AND state='PENDING' AND owner_hash=:owner"""
