/** The API client and the shapes it returns (src/tracer/entrypoints/http/schemas). */

export type Amount = { amount: string; currency: string };
export type Need = "decision" | "attention" | "new_plan" | "affected" | "closing" | "help" | "by_hand";

export type CaseSummary = {
  id: string;
  kind: string;
  summary: string;
  status: "detected" | "investigating" | "resolved" | "dismissed";
  detected_at: string;
  run: "queued" | "running" | "waiting" | "done" | "failed" | null;
  // Costs are expected totals: spend plus penalties, weighted over the scenarios.
  late_orders: number | null; // if nobody acts, as the next one
  if_nothing: Amount | null;
  late_with_plan: number | null;
  spend: Amount | null;
  with_plan: Amount | null;
  proposal: string | null;
  needs: Need | null;
  decide_by: string | null; // until when the plan waiting for a decision still works
};

/** An email in which no disruption was recognised and that nobody has judged yet. */
export type UnreadEmail = { id: string; received_at: string; title: string; text: string };

export type CasePage = { items: CaseSummary[]; next_cursor: string | null };

export type OrderOutcome = {
  id: string;
  label: string;
  customer: string;
  due_at: string;
  complete_at: string | null;
  late_days: number;
  penalty: Amount;
  because: string[];
  without_disruption: number | null;
};

export type Outcome = { late_orders: number; penalty: Amount; orders: OrderOutcome[] };

/** Order, product, kind of source, source, quantity. */
export type Flow = [string, string, "lot" | "shipment" | "offer" | "production", string, string];

export type Option = {
  strategy: string;
  recommended: boolean;
  spend: Amount;
  saved?: Amount; // no longer to be paid for what it cancels; older cases do not have it
  expected_total: Amount;
  worst_total: Amount;
  proven_optimal: boolean;
  decide_by?: string | null; // cases from before this was recorded do not have these two
  made_later?: string[]; // orders this makes later than if nobody acts
  likely: Outcome;
  scenarios: { name: string; percent: number; late_orders: number; total: Amount }[];
  actions: { kind: string; description: string }[];
  flows: Flow[];
  expedited?: string[];
};

type Seen = { signal: string; present: boolean; evidence_id: string; quote: string };
export type Hypothesis = {
  cause: string;
  label: string;
  strength: "strong" | "moderate" | "weak";
  supported_by: Seen[];
  weakened_by: Seen[];
};

export type Limits = {
  max_spend: Amount | null;
  excluded_suppliers: string[];
  protected_orders: string[];
};

/** Sections appear one after the other while the case is being worked on. */
export type Analysis = {
  situation?: {
    data_as_of: string | null;
    assumptions: string[];
    gaps: string[];
    named: { id: string; type: string; label: string }[];
    shipments: { id: string; label: string; arrives_at: string; delay_days: number }[];
    stock_on_hold: string[];
    suppliers: { id: string; label: string }[];
    intended?: Flow[]; // cases from before this was recorded do not have these three
    hit?: string[];
    names?: Record<string, string>;
  };
  // unclear: the report names nothing (or not only things) that is known. Older cases do not say.
  impact?: Outcome & { expected_total: Amount; unclear?: boolean };
  diagnosis?: {
    verdict: string;
    next_question: string | null;
    read_by: "model" | "keywords";
    hypotheses: Hypothesis[];
  };
  evidence?: {
    document_id: string;
    source: string;
    title: string;
    received_at: string;
    withheld?: string[]; // sentences addressed to software; no reader was shown them
  }[];
  similar?: {
    case_id: string;
    summary: string;
    succeeded: boolean;
    happened_at: string;
    because: string[];
  }[];
  options?: { computed_at: string; because: string | null; limits: Limits; items: Option[] };
  proposal?: (Option & { fingerprint: string }) | null;
  explanation?: {
    text: string;
    written_by: string;
    rejected_because: string | null;
    sources: Record<string, { text: string; source: string; untrusted: boolean }>;
  };
  execution?: { result: "completed" | "reversed" | "needs_attention" | "by_hand"; problem: string | null } | null;
};

export type Plan = {
  revision: number;
  status: "proposed" | "validated" | "approved" | "rejected" | "withdrawn";
  fingerprint: string;
  rationale: string;
  cost: Amount;
  valid_until: string | null;
  expired: boolean;
  policy_version: number;
  status_reason: string | null;
  violations: string[];
  approvals: { by: string; at: string }[];
  approvals_needed: number | null;
  approval_note: string | null;
};

export type Attempt = {
  action_index: number;
  target: string;
  status: "pending" | "executing" | "committed" | "failed" | "compensated" | "outcome_unknown";
  tries: number;
  reference: string | null;
  problem: string | null;
};

export type Case = CaseSummary & {
  evidence_ids: string[];
  closure: { at: string; by: string; outcome: string; text: string } | null;
  run_error: string | null;
  steps: { step: string; started_at: string; milliseconds: number; result: string; failed: boolean }[];
  plan: Plan | null;
  attempts: Attempt[];
  connected: boolean;
  analysis: Analysis;
};

export type Me = {
  name: string;
  role: "viewer" | "planner" | "approver" | "admin" | "connector";
  tenant: string;
  time_zone: string;
  demo: boolean;
};

export type Node = { id: string; type: string; label: string; keys: string[] };
export type Edge = {
  id: string;
  relation: string;
  source: string;
  target: string;
  status: string;
  confidence: string | null;
  properties: Record<string, unknown>;
  valid_from: string | null;
  valid_to: string | null;
  recorded_from: string;
  evidence: string[];
};
export type Neighbourhood = {
  center: Node & { properties: Record<string, unknown>; aliases: string[] };
  nodes: Node[];
  edges: Edge[];
  truncated: boolean;
};
export type Ontology = {
  packages: string[];
  entity_types: { key: string; name: string; abstract: boolean }[];
  relation_types: { key: string; name: string; description: string }[];
};
export type SourceDocument = {
  title: string;
  text: string;
  source: string;
  channel: string;
  received_at: string;
};
export type Policy = {
  version: number;
  changed_at: string | null;
  changed_by: string | null;
  settings: {
    currency: string;
    time_zone: string;
    exchange_rates: Record<string, string>; // one unit of it in the currency above
    scenarios: [name: string, weight: number, days: number, purchaseDays: number][];
    assumed_delay_days: Record<string, number>;
    default_penalty_per_day: string;
    horizon_days: number;
    approval_limits: Record<string, string | null>;
    dual_approval_above: string | null;
    plan_valid_hours: number;
  };
};
/** A table a business system can export, and what is known of it. */
export type Table = {
  key: string;
  label: string;
  gives: string;
  needed: boolean;
  fields: Field[];
  known: number;
  as_of: string | null; // of what changes daily
  mappings: { source_system: string; version: number; saved_at: string; saved_by: string }[];
};
export type Field = {
  name: string;
  label: string;
  reads: "code" | "text" | "quantity" | "money" | "days" | "count" | "date" | "unit" | "currency" | "status";
  required: boolean;
  gives: string;
  choices: Record<string, string> | null;
  known: number | null; // how many entries have it; null: not counted
};
export type Mapping = {
  columns: Record<string, string>; // field -> column
  constants: Record<string, string>; // field -> the same on every line
  units: Record<string, string>;
  statuses: Record<string, string>;
  decimal: "." | "," | null; // null: the file does not say
  dates: "DMY" | "MDY" | "YMD" | null;
  repeats: boolean;
  complete: boolean;
};
export type Look = {
  file_id: string;
  lines: number;
  columns: { name: string; examples: string[] }[];
  table: string;
  mapping: Mapping;
  questions: string[];
};
export type LinesRead = {
  lines: number;
  used: number;
  problem_count: number;
  problems: { line: number; text: string; left_out: boolean }[];
  unknown_words: { unit?: string[]; status?: string[] };
  sample: Record<string, string>[];
};
export type Preview = {
  read: LinesRead;
  new: Record<string, number>;
  unnamed: Record<string, string[]>;
  ends: number;
  of: number;
};
export type ImportReport = {
  created: number;
  updated: number;
  unchanged: number;
  rejected: number;
  ended: number;
  problems: string[];
};
export type Connection = { id: string; name: string; expires_at: string };

export type Insights = {
  plans_finished: number;
  plans_carried_out: number;
  late_orders_avoided: number;
  deliveries: { promised: number; delivered: number; later_than_promised: number };
  recent: {
    case_id: string;
    kind: string;
    summary: string;
    succeeded: boolean;
    happened_at: string;
    promised: number;
    delivered: number;
    later: string[];
  }[];
  patterns: {
    context: string;
    action: string;
    tried: number;
    succeeded: number;
    at_least: number;
    without_it: number | null;
    status: "candidate" | "supported";
  }[];
};
export type Operations = {
  outbox: Record<string, number>;
  runs: Record<string, number>;
  models: { task: string; model: string; outcome: string; calls: number; tokens: number; average_milliseconds: number }[];
  reads_signals: "model" | "keywords";
};

const TOKEN = "tracer-token";

/** Kept for this browser tab only: closing it signs out. */
export const session = {
  token: () => sessionStorage.getItem(TOKEN),
  start: (token: string) => sessionStorage.setItem(TOKEN, token),
  end: () => {
    sessionStorage.removeItem(TOKEN);
    window.dispatchEvent(new Event("signed-out"));
  },
};

/** A refusal, with the sentence the server wrote for people. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function call<T>(
  method: "GET" | "POST" | "PATCH" | "DELETE",
  path: string,
  body?: unknown, // a file is sent as it is
  headers: Record<string, string> = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers: {
        ...(session.token() && { Authorization: `Bearer ${session.token()}` }),
        ...(body === undefined || body instanceof Blob ? {} : { "Content-Type": "application/json" }),
        ...headers,
      },
      body: body === undefined || body instanceof Blob || typeof body === "string" ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check the connection and try again.");
  }
  if (response.ok) return (response.status === 204 ? undefined : await response.json()) as T;
  if (response.status === 401 && session.token()) session.end();
  const problem = (await response.json().catch(() => null)) as {
    detail?: string;
    errors?: { loc: string[]; msg: string }[];
  } | null;
  const fields = problem?.errors?.map((e) => (e.loc.length ? `${e.loc.at(-1)}: ${e.msg}` : e.msg)).join("; ");
  throw new ApiError(
    response.status,
    fields || problem?.detail || `The server answered with an error (${response.status}).`,
  );
}
