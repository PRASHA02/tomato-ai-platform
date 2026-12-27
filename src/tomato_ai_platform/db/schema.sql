CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS teams (
  id SERIAL PRIMARY KEY, name TEXT NOT NULL,
  rpm INT NOT NULL DEFAULT 60,
  budget_inr DOUBLE PRECISION NOT NULL DEFAULT 1000,
  token_budget BIGINT NOT NULL DEFAULT 10000000,
  policy TEXT NOT NULL DEFAULT 'cheapest',
  route_policies JSONB NOT NULL DEFAULT '{}',
  blocked_topics TEXT[] NOT NULL DEFAULT '{}',
  cache_threshold DOUBLE PRECISION NOT NULL DEFAULT 0.95,
  cache_ttl INT NOT NULL DEFAULT 3600,
  shadow_model TEXT, ab_model TEXT, ab_percent INT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS api_keys (
  key_hash TEXT PRIMARY KEY, team_id INT NOT NULL REFERENCES teams(id), created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS traces (
  id TEXT PRIMARY KEY, created_at TIMESTAMPTZ DEFAULT now(), team_id INT, route TEXT, provider TEXT, model TEXT,
  prompt_tokens INT, completion_tokens INT, cost_inr DOUBLE PRECISION, latency_ms INT, overhead_ms INT,
  cache_status TEXT, cache_hit BOOLEAN, fallback_used BOOLEAN, variant TEXT, prompt_ref TEXT,
  status INT, error TEXT, preview TEXT);
CREATE INDEX IF NOT EXISTS traces_time ON traces (created_at);
CREATE TABLE IF NOT EXISTS prompts (
  name TEXT, version INT, template TEXT NOT NULL, is_active BOOLEAN DEFAULT false,
  created_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (name, version));
CREATE TABLE IF NOT EXISTS semantic_cache (
  id SERIAL PRIMARY KEY, team_id INT NOT NULL, context_hash TEXT NOT NULL,
  embedding vector(768) NOT NULL, response JSONB NOT NULL, expires_at TIMESTAMPTZ NOT NULL);
CREATE INDEX IF NOT EXISTS cache_lookup ON semantic_cache (team_id, context_hash, expires_at);
CREATE TABLE IF NOT EXISTS datasets (name TEXT PRIMARY KEY, cases JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS eval_runs (
  id SERIAL PRIMARY KEY, created_at TIMESTAMPTZ DEFAULT now(), prompt_name TEXT, dataset TEXT,
  versions INT[], models TEXT[], status TEXT DEFAULT 'queued', results JSONB);
CREATE TABLE IF NOT EXISTS shadow_results (
  id TEXT PRIMARY KEY, created_at TIMESTAMPTZ DEFAULT now(), team_id INT, primary_model TEXT, shadow_model TEXT,
  primary_latency_ms INT, shadow_latency_ms INT, primary_cost DOUBLE PRECISION, shadow_cost DOUBLE PRECISION,
  similarity DOUBLE PRECISION, primary_text TEXT, shadow_text TEXT, error TEXT);
