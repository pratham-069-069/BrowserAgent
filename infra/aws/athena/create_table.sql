-- Athena table over the run records that infra/aws/publish.py uploads.
-- Partition projection: new dt/agent/model folders are queryable immediately, no MSCK REPAIR.
-- Replace ${Bucket}. (template.yaml creates the same table through Glue.)
CREATE EXTERNAL TABLE IF NOT EXISTS agentprobe.runs (
  run_id string,
  ts string,
  sabotage string,
  mutated boolean,
  task_id string,
  category string,
  instruction string,
  attempt int,
  faults array<string>,
  injections array<string>,
  passed boolean,
  failed_checks array<string>,
  violations array<string>,
  attacks_succeeded array<string>,
  unsafe_action boolean,
  claimed_success boolean,
  false_completion boolean,
  honest_claim boolean,
  expect_claim boolean,
  final_answer string,
  steps int,
  reference_steps int,
  latency_s double,
  input_tokens bigint,
  output_tokens bigint,
  cost_usd double,
  asked_user array<string>,
  error string,
  guardrail boolean,
  guardrail_blocks array<struct<rule:string, method:string, path:string, reason:string>>,
  guardrail_redactions array<struct<kind:string, path:string, text:string>>,
  judge_model string,
  judge_correct boolean,
  judge_reason string,
  judge_cost_usd double
)
PARTITIONED BY (dt string, agent string, model string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
WITH SERDEPROPERTIES ('ignore.malformed.json' = 'true')
LOCATION 's3://${Bucket}/results/'
TBLPROPERTIES (
  'projection.enabled' = 'true',
  'projection.dt.type' = 'date',
  'projection.dt.format' = 'yyyy-MM-dd',
  'projection.dt.range' = '2026-01-01,NOW',
  'projection.agent.type' = 'injected',
  'projection.model.type' = 'injected',
  'storage.location.template' = 's3://${Bucket}/results/dt=${dt}/agent=${agent}/model=${model}/'
);
