export type Role = 'ADMIN' | 'EDITOR' | 'VIEWER';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  createdAt: string;
}

export interface ApiToken {
  id: string;
  name: string;
  displayPrefix: string;
  createdAt: string;
  lastUsedAt: string | null;
  expiresAt: string | null;
  revokedAt: string | null;
}

export interface ModelTarget {
  id: string;
  name: string;
  provider: 'local' | 'openai' | 'anthropic';
  providerModel: string;
  description: string;
  config: Record<string, unknown>;
  inputPricePerMtok: number;
  outputPricePerMtok: number;
  enabled: boolean;
  available: boolean;
  createdAt: string;
}

export interface ProviderStatus {
  provider: string;
  configured: boolean;
  baseUrl: string | null;
  detail: string;
}

export interface PromptVersion {
  id: string;
  version: number;
  systemTemplate: string | null;
  userTemplate: string;
  variables: string[];
  temperature: number | null;
  maxTokens: number | null;
  message: string;
  authorName: string | null;
  createdAt: string;
}

export interface PromptSummary {
  id: string;
  slug: string;
  name: string;
  description: string;
  latestVersion: number;
  versionCount: number;
  suiteCount: number;
  updatedAt: string;
}

export interface Prompt extends PromptSummary {
  versions: PromptVersion[];
}

export type DiffOpKind = 'equal' | 'insert' | 'delete';
export interface DiffOp {
  op: DiffOpKind;
  text: string;
}

export interface LineDiff {
  op: DiffOpKind;
  text: string;
  leftNo: number | null;
  rightNo: number | null;
  words: DiffOp[] | null;
}

export interface PromptDiff {
  from: PromptVersion;
  to: PromptVersion;
  system: LineDiff[];
  user: LineDiff[];
  systemSimilarity: number;
  userSimilarity: number;
  addedVariables: string[];
  removedVariables: string[];
  params: { temperature: { from: number | null; to: number | null }; maxTokens: { from: number | null; to: number | null } };
}

export type Assertion = { type: string } & Record<string, unknown>;

export interface GateConfig {
  min_pass_rate: number | null;
  max_error_rate: number | null;
  max_new_failures: number | null;
  max_score_drop: number | null;
  max_latency_p95_increase_pct: number | null;
  max_cost_increase_pct: number | null;
  require_baseline: boolean;
}

export interface TestCase {
  id: string;
  key: string;
  name: string;
  variables: Record<string, unknown>;
  assertions: Assertion[];
  tags: string[];
  enabled: boolean;
  position: number;
  updatedAt: string;
}

export interface RunBrief {
  id: string;
  status: RunStatus;
  label: string;
  models: string[];
  promptVersion: number;
  passRate: number | null;
  gatePassed: boolean | null;
  createdAt: string;
}

export interface Suite {
  id: string;
  slug: string;
  name: string;
  description: string;
  prompt: { id: string; slug: string; name: string; latestVersion: number | null };
  promptVersion: number | null;
  defaultModels: string[];
  defaultAssertions: Assertion[];
  gate: GateConfig;
  concurrency: number;
  timeoutMs: number;
  maxRetries: number;
  baselineRunId: string | null;
  baseline: RunBrief | null;
  lastRun: RunBrief | null;
  caseCount: number;
  runCount: number;
  updatedAt: string;
  cases?: TestCase[];
}

export type RunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface ModelSummary {
  model: string;
  total: number;
  passed: number;
  failed: number;
  errors: number;
  passRate: number;
  avgScore: number;
  latencyP50Ms: number | null;
  latencyP95Ms: number | null;
  latencyAvgMs: number | null;
  promptTokens: number;
  completionTokens: number;
  costUsd: number;
}

export interface GateCheck {
  name: string;
  model: string | null;
  status: 'pass' | 'fail' | 'skip';
  actual: number | null;
  threshold: number | null;
  message: string;
}

export interface GateResult {
  passed: boolean;
  checks: GateCheck[];
}

export interface Run {
  id: string;
  suite: { id: string; slug: string | null; name: string | null };
  promptVersion: number;
  status: RunStatus;
  models: string[];
  label: string;
  source: string;
  gitRef: string | null;
  gitSha: string | null;
  triggeredBy: string | null;
  totalJobs: number;
  completedJobs: number;
  passRate: number | null;
  summary: { models?: ModelSummary[]; gate?: GateResult | null; baselineRunId?: string | null; newlyFailing?: number | null };
  isBaseline: boolean;
  error: string | null;
  cancelRequested: boolean;
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
}

export interface AssertionResult {
  type: string;
  name: string;
  passed: boolean;
  score: number;
  message: string;
  weight: number;
}

export interface CaseResult {
  id?: string;
  caseKey: string;
  caseName: string;
  model: string;
  status: 'passed' | 'failed' | 'error';
  output: string | null;
  score: number;
  assertions: AssertionResult[];
  latencyMs: number | null;
  promptTokens: number;
  completionTokens: number;
  costUsd: number;
  attempts: number;
  error: string | null;
  finishReason: string | null;
  usageEstimated: boolean;
}

export interface MetricDelta {
  baseline: number | null;
  candidate: number | null;
  delta: number | null;
  deltaPct: number | null;
}

export type Change = 'newly_failing' | 'newly_passing' | 'still_failing' | 'still_passing' | 'new_case' | 'removed_case';

export interface CaseDelta {
  caseKey: string;
  caseName: string;
  model: string;
  baselineModel: string;
  change: Change;
  baselineStatus: string | null;
  candidateStatus: string | null;
  baselineScore: number | null;
  candidateScore: number | null;
  scoreDelta: number | null;
  latencyDeltaMs: number | null;
  costDeltaUsd: number | null;
}

export interface ModelDelta {
  model: string;
  baselineModel: string;
  passRate: MetricDelta;
  avgScore: MetricDelta;
  latencyP50Ms: MetricDelta;
  latencyP95Ms: MetricDelta;
  costUsd: MetricDelta;
  totalTokens: MetricDelta;
  newlyFailing: number;
  newlyPassing: number;
}

export interface Comparison {
  baselineRunId: string | null;
  candidateRunId: string | null;
  models: ModelDelta[];
  cases: CaseDelta[];
  newlyFailing: number;
  newlyPassing: number;
  hasRegressions: boolean;
}

export interface Evaluation {
  summaries: ModelSummary[];
  comparison: Comparison | null;
  gate: GateResult;
  baseline: Run | null;
}

export interface OutputDiff {
  kind: 'model' | 'baseline';
  left: { runId: string; model: string };
  right: { runId: string; model: string };
  ops: DiffOp[];
  similarity: number;
  insertedWords: number;
  deletedWords: number;
  identical: boolean;
}

export interface CaseDetail {
  caseKey: string;
  caseName: string;
  variables: Record<string, unknown>;
  results: CaseResult[];
  baselineRunId: string | null;
  baselineResults: CaseResult[];
  diffs: OutputDiff[];
}

export interface TrendPoint {
  runId: string;
  label: string;
  createdAt: string;
  promptVersion: number;
  isBaseline: boolean;
  gatePassed: boolean | null;
  models: ModelSummary[];
}

export interface Overview {
  totals: {
    prompts: number;
    suites: number;
    cases: number;
    runs: number;
    runs7d: number;
    activeRuns: number;
    gateFailures: number;
    gatedRuns: number;
    spend30dUsd: number;
  };
  passRateTrend: { runId: string; suite: string; createdAt: string; passRate: number; gatePassed: boolean | null }[];
  models: {
    model: string;
    calls: number;
    avgLatencyMs: number | null;
    p95LatencyMs: number | null;
    avgCostUsd: number;
    totalCostUsd: number;
    avgTokens: number;
    passRate: number | null;
  }[];
  recentRuns: Run[];
}

export interface Paged<T> {
  data: T[];
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
}

/** Dispatched on window whenever an API call reports an expired or missing session. */
export const UNAUTHORIZED_EVENT = 'ps:unauthorized';

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: { path: string; message: string }[],
  ) {
    super(message);
  }
}

/** Fetch wrapper for the same-origin /api proxy; the session rides in an httpOnly cookie. */
export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const res = await fetch(`/api${path}`, {
    ...rest,
    credentials: 'same-origin',
    headers: { ...(json !== undefined ? { 'content-type': 'application/json' } : {}), ...rest.headers },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  if (res.status === 204) return undefined as T;
  const data = (await res.json().catch(() => ({}))) as {
    error?: { code: string; message: string; details?: { path: string; message: string }[] };
  };
  if (!res.ok) {
    const err = data.error ?? { code: 'HTTP_ERROR', message: `Request failed (${res.status})` };
    const detail = err.details?.[0];
    const message = detail ? `${detail.path ? `${detail.path}: ` : ''}${detail.message}` : err.message;
    if (res.status === 401 && typeof window !== 'undefined' && !path.startsWith('/auth/')) {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    throw new ApiError(res.status, err.code, message, err.details);
  }
  return data as T;
}
