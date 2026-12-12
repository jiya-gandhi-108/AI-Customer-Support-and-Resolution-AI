// Mirrors backend Pydantic schemas (app/schemas/*).

export type Role = "owner" | "admin" | "support_manager" | "support_agent" | "viewer";
export type Priority = "low" | "normal" | "high" | "critical";
export type TicketStatus =
  | "new" | "open" | "in_progress" | "waiting_for_customer" | "waiting_for_internal" | "escalated" | "resolved" | "closed";
export type ConversationStatus =
  | "open" | "waiting_for_customer" | "waiting_for_agent" | "escalated" | "resolved" | "archived";
export type HandlingMode = "ai" | "human" | "copilot";
export type Sentiment = "positive" | "neutral" | "negative" | "highly_frustrated";
export type MessageSender = "customer" | "ai" | "agent" | "system";
export type CustomerStatus = "active" | "inactive" | "blocked" | "vip";
export type AIHandlingStatus = "not_handled" | "ai_handling" | "ai_resolved" | "human_takeover" | "escalated";

export type Page<T> = { items: T[]; total: number; page: number; page_size: number };

export type User = { id: string; email: string; full_name: string; avatar_url?: string | null };
export type WorkspaceSummary = { id: string; name: string; slug: string; role: Role; is_demo: boolean };
export type TokenResponse = { access_token: string; expires_in: number; user: User; workspaces: WorkspaceSummary[] };
export type Workspace = WorkspaceSummary & {
  public_key: string;
  timezone: string;
  default_language: string;
  default_handling_mode: HandlingMode;
  permissions: string[];
};

export type AgentBrief = { id: string; full_name: string };
export type CustomerBrief = {
  id: string; name: string; email: string | null; phone: string | null; status: CustomerStatus; tags: string[];
  is_demo: boolean;
};
export type Customer = CustomerBrief & {
  external_id: string | null; preferred_language: string | null; registered_at: string | null;
  last_interaction_at: string | null; notes: string | null; ai_summary: string | null; created_at: string;
  open_tickets: number; total_tickets: number; total_orders: number; lifetime_value: string;
};
export type Order = {
  id: string; order_number: string; status: string; total_amount: string; currency: string;
  line_items: { sku: string; name: string; quantity: number; unit_price: string }[];
  carrier: string | null; tracking_number: string | null; placed_at: string; estimated_delivery_at: string | null;
  delivered_at: string | null; refunded_amount: string;
};
export type Subscription = {
  id: string; subscription_number: string; plan_name: string; status: string; amount: string; currency: string;
  billing_interval: string; started_at: string; current_period_end: string | null; cancelled_at: string | null;
};
export type ActivityItem = { at: string; kind: string; title: string; ref_id: string | null };

export type Ticket = {
  id: string; number: number; subject: string; description: string | null; category: string | null;
  priority: Priority; status: TicketStatus; ai_handling_status: AIHandlingStatus; tags: string[];
  customer_id: string; conversation_id: string | null; assigned_agent_id: string | null; merged_into_id: string | null;
  created_at: string; updated_at: string; resolved_at: string | null; first_response_at: string | null;
  resolution_due_at: string | null; sla_status: string | null; reopened_count: number; is_demo: boolean;
  customer: CustomerBrief | null; assigned_agent: AgentBrief | null;
};
export type TicketEvent = {
  id: string; actor_type: string; actor_user_id: string | null; event_type: string; from_value: string | null;
  to_value: string | null; data: Record<string, unknown>; created_at: string;
};
export type Note = {
  id: string; body: string; author_user_id: string | null; is_ai_drafted: boolean; created_at: string;
  author_name: string | null;
};

export type Message = {
  id: string; sender_type: MessageSender; sender_user_id: string | null; original_text: string;
  normalized_text: string | null; language: string | null; is_mixed_language: boolean;
  ai_annotations: Record<string, unknown> | null; attachments: unknown[]; edited_at: string | null;
  edited_text: string | null; created_at: string; sender_name: string | null;
};
export type Conversation = {
  id: string; channel: string; status: ConversationStatus; handling_mode: HandlingMode; priority: Priority;
  sentiment: Sentiment | null; category: string | null; subject: string | null; language: string | null;
  summary: string | null; unread_count: number; last_message_at: string | null; first_response_at: string | null;
  resolved_at: string | null; escalation_reason: string | null; created_at: string; is_demo: boolean; is_test?: boolean;
  handoff_summary: HandoffSummary | null; pending_question: PendingQuestion | null;
  customer: CustomerBrief; assigned_agent: AgentBrief | null; last_message_preview: string | null;
  last_message_sender: MessageSender | null; ticket_id: string | null; ticket_number: number | null;
};
export type ConversationDetail = Conversation & { messages: Message[]; notes: Note[] };

export type Member = {
  id: string; user_id: string | null; full_name: string | null; email: string; role: Role;
  status: "invited" | "active" | "disabled"; created_at: string; last_login_at: string | null;
  open_tickets: number; open_conversations: number;
};
export type Language = {
  code: string; name: string; native_name: string; is_rtl: boolean; is_enabled: boolean; is_default: boolean;
  offline_detection: boolean;
};
export type SearchHit = { kind: string; id: string; title: string; subtitle: string | null; href: string };

export type IntentScore = { label: string; score: number };
export type AIEntity = {
  type: string; value: string; normalized: string; verified: boolean; source: string; reason: string | null;
};
export type MessageAnnotations = {
  execution_id?: string; intents?: IntentScore[]; entities?: AIEntity[]; sentiment?: string | null;
  urgency?: string | null; is_follow_up?: boolean; wants_human?: boolean; injection_signals?: string[];
  provider?: string | null; test_channel?: boolean; seeded_demo?: boolean; kind?: string;
  sources?: { title: string; section: string; document_id: string }[];
  tools?: { tool: string; status: string }[];
  quality?: { outcome: QualityOutcome; score: number };
  approval_id?: string;
  translations?: Record<string, { text: string; provider: string; model: string; at: string }>;
};
export type HandoffSummary = {
  issue: string; intents: string[]; entities: { type: string; normalized: string; verified: boolean; reason: string | null }[];
  sentiment: string | null; language: string | null; reason: string | null; suggested_next_steps: string[];
  held_draft?: string;
};
export type PendingQuestion = { kind: string; intent: string | null; entity: string | null; candidates: string[]; attempts: number };
export type ExecutionBrief = {
  id: string; conversation_id: string | null; trigger: string; status: string; outcome: string | null;
  outcome_reason: string | null; started_at: string; duration_ms: number | null; total_input_tokens: number;
  total_output_tokens: number; estimated_cost_usd: string | null; provider: string | null; top_intent: string | null;
  language: string | null; suggested_reply: string | null;
};
export type TraceStep = {
  sequence: number; node: string; status: string; started_at: string; duration_ms: number; decision_summary: string | null;
  model_provider?: string | null; model_name?: string | null; input_tokens?: number | null; output_tokens?: number | null;
  output?: Record<string, unknown> | null; input_summary?: Record<string, unknown> | null; error?: string | null;
};
export type ExecutionDetail = ExecutionBrief & {
  graph_version: string; summary: Record<string, unknown>; error: string | null; traces: TraceStep[]; debug: boolean;
};
export type QualitySettings = { pass_min: number; review_min: number; review_action: "hold" | "send"; llm_judge: boolean };
export type AISettings = {
  thresholds: { intent_min: number; language_min: number; max_clarifications: number };
  quality: QualitySettings;
  analyze_in_human_mode: boolean;
  provider: { provider: string; configured: boolean; model: string; fallback: string; pricing_configured: boolean };
  execution_mode: string; graph_version: string; pipeline: { node: string; description: string; phase: number }[];
};

export type DocStatus = "uploaded" | "processing" | "indexed" | "failed" | "inactive";
export type KnowledgeDoc = {
  id: string; document_key: string; version: number; title: string; doc_type: string; status: DocStatus;
  category: string | null; language: string; tags: string[]; is_active: boolean; file_name: string | null;
  size_bytes: number | null; chunk_count: number; retrieval_count: number; error: string | null; is_demo: boolean;
  created_at: string; updated_at: string; published_at: string | null;
};
export type KnowledgeChunk = { id: string; chunk_index: number; heading_path: string | null; content: string; token_count: number };
export type KnowledgeDocDetail = KnowledgeDoc & { chunks: KnowledgeChunk[]; versions: KnowledgeDoc[]; content_preview: string | null };
export type KnowledgeStats = {
  documents_by_status: Record<string, number>; active_by_type: Record<string, number>;
  active_by_category: Record<string, number>; chunks: number; chunks_missing_current_embeddings: number;
  embedding_model: string; semantic: boolean; most_retrieved: { id: string; title: string; retrievals: number }[];
};
export type SearchResult = {
  chunk_id: string; document_id: string; document_title: string; heading_path: string | null; content: string;
  snippet: string; category: string | null; semantic: number; keyword: number; coverage: number; score: number; relevant: boolean;
};
export type ToolInfo = {
  name: string; category: string; description: string; read_only: boolean; permission: string; ai_allowed: boolean;
  approval: "never" | "always" | "policy"; allowed_for_you: boolean;
};
export type Approval = {
  id: string; tool_call_id: string; tool_name: string; conversation_id: string | null; execution_id: string | null;
  action_summary: string; risk_level: string; required_permission: string; evidence: Record<string, unknown>;
  status: string; decided_by_id: string | null; decided_at: string | null; decision_note: string | null;
  created_at: string; expires_at: string | null;
};

export type QualityOutcome = "pass" | "review" | "block";
export type QualityDimension = { label: string; score: number; passed: boolean; evidence: string };
export type QualityCheck = { name: string; dimension: string; passed: boolean; evidence: string; critical: boolean };
export type QualityScore = {
  id: string; created_at: string; execution_id: string | null; message_id: string | null; conversation_id: string | null;
  customer_name: string | null; draft_text: string; overall_score: number; outcome: QualityOutcome;
  dimensions: Record<string, QualityDimension>; deterministic_checks: QualityCheck[]; failed_checks: string[];
  suggestions: string[]; thresholds: { pass_min?: number; review_min?: number }; evaluator_model: string | null;
  sent: boolean; human_label: QualityOutcome | null; human_reviewer_id: string | null;
};
export type QualitySummary = {
  days: number; evaluated: number; average_score: number | null; outcomes: Record<QualityOutcome, number>; sent: number;
  dimensions: { key: string; label: string; average: number | null }[];
  top_failed_checks: { check: string; count: number }[];
  daily: { date: string; average: number; count: number }[]; labelled: number;
  by_language: { language: string; evaluated: number; average: number; pass_rate: number; language_mismatch: number }[];
};
export type Calibration = {
  labelled: number; agreement: number | null; evaluator_pass_human_block: number;
  confusion: Record<QualityOutcome, Record<QualityOutcome, number>>;
  recommended: { pass_min: number; accuracy: number } | null; enough_data: boolean;
};
export type DraftCheck = {
  outcome: QualityOutcome; score: number; dimensions: Record<string, QualityDimension>; checks: QualityCheck[];
  failed_checks: string[]; critical_failures: string[]; suggestions: string[];
};
export type CopilotView = {
  conversation_id: string; execution_id: string | null; analysed_at: string | null; stale: boolean; analysed: boolean;
  summary: { text: string | null; intents: string[]; sentiment: string | null; language: string | null };
  suggested_reply: { text: string; origin: "copilot" | "held_draft"; quality?: { outcome: QualityOutcome; score: number; failed_checks: string[]; suggestions: string[] } } | null;
  articles: { document_id: string; title: string; section: string; excerpt: string; score: number }[];
  missing_information: { kind: string; detail: string; options: string[] }[];
  resolution: {
    recommended: string | null; reason: string | null; next_steps: string[];
    suggested_actions: { tool: string; args: Record<string, unknown>; description: string; needs_approval: boolean }[];
    pending_approvals: { id: string; summary: string }[]; facts: string[];
  };
  note_draft: string;
};

export type GapSignal = "no_retrieval" | "low_confidence" | "repeated_clarification" | "escalated_topic" | "unresolved" | "contradictory_docs";
export type GapStatus = "open" | "drafting" | "in_review" | "resolved" | "dismissed";
export type Gap = {
  id: string; topic: string; status: GapStatus; signals: GapSignal[]; primary_signal: GapSignal; affected_conversations: number;
  sample_questions: string[]; suggested_category: string | null; recommendation: string | null; avg_retrieval_score: number | null;
  first_seen_at: string; last_seen_at: string; has_draft: boolean; published_at: string | null; published_document_id: string | null;
  evidence: { conflicts?: { unit: string; values: Record<string, string[]> }[] };
};
export type GapDetail = Gap & {
  draft_title: string | null; draft_content: string | null; draft_origin: "llm" | "template" | "human" | null; draft_placeholders: string[];
  recent_events: { signal: GapSignal; question: string; language: string | null; conversation_id: string | null; retrieval_score: number | null; created_at: string }[];
  impact: { window_days: number; before: number; after: number; days_since_publish: number; after_per_window: number; enough_time: boolean } | null;
  events_by_language: Record<string, number>;
};
export type GapSummary = {
  days: number; open_gaps: number; affected_conversations: number; signals: Record<GapSignal, number>; top_gaps: Gap[];
  unanswered_questions: { question: string; count: number }[];
  missing_categories: { category: string; gaps: number; conversations: number }[];
  recommended_faqs: { gap_id: string; topic: string; question: string; conversations: number }[];
  suggested_articles: { gap_id: string; topic: string; recommendation: string | null; conversations: number }[];
  coverage: { answered: number; total: number; rate: number | null; daily: { date: string; answered: number; total: number; rate: number }[] };
};

export type SLAStatus = "on_track" | "at_risk" | "breached" | "paused" | "met" | "none";
export type RiskFactor = { key: string; label: string; weight: number; detail: string };
export type SLAMetricView = { due_at: string | null; target_minutes: number | null; status: string; elapsed_minutes?: number; remaining_minutes?: number; completed_at?: string };
export type TicketSLA = {
  policy: { id: string; name: string; business_hours: boolean; timezone: string; at_risk_threshold: number } | null;
  status: SLAStatus; active_metric: "first_response" | "resolution" | null; target_minutes: number | null; due_at: string | null;
  elapsed_minutes: number | null; remaining_minutes: number | null; risk: number | null; risk_level: "low" | "medium" | "high" | null;
  factors: RiskFactor[]; first_response: SLAMetricView; resolution: SLAMetricView; paused_minutes: number; paused_since: string | null;
  escalated_at: string | null; model: string;
  events: { metric: string; type: string; at: string; due_at: string | null; risk: number | null; detail: string | null }[];
};
export type SLAPolicy = {
  id: string; name: string; is_default: boolean; is_active: boolean;
  targets: Record<"low" | "normal" | "high" | "critical", { first_response_minutes: number; resolution_minutes: number }>;
  timezone: string; use_business_hours: boolean; business_hours: Record<string, string[][]>; holidays: string[];
  at_risk_threshold: number; escalation_policy: { when: "at_risk" | "breached"; priority_min: string; action: string }[];
  applies_to_categories: string[]; open_tickets: number;
};
export type SLAOverview = {
  counts: Record<"on_track" | "at_risk" | "breached" | "paused", number>; unmonitored: number; last_checked_at: string | null;
  queue: { id: string; number: number; subject: string; priority: string; status: string; sla_status: SLAStatus; risk: number | null;
    factors: RiskFactor[]; assignee: string | null; first_response_due_at: string | null; resolution_due_at: string | null }[];
};
export type Workload = {
  capacity: number; team_average: number; unassigned: number;
  agents: { user_id: string; name: string; role: string; open_tickets: number; capacity: number; utilisation: number | null; at_risk: number; breached: number; overloaded: boolean }[];
  recommendations: { ticket_id: string; number: number; subject: string; risk: number | null; from: { user_id: string; name: string }; to: { user_id: string; name: string }; reason: string }[];
};
export type SLAAnalytics = {
  days: number; resolution: { met: number; breached: number; compliance: number | null }; first_response: { met: number; breached: number; compliance: number | null };
  open_breaches: number; escalations: number; at_risk_alerts: number;
  daily: { date: string; met: number; breached: number; compliance: number | null }[];
  by_priority: { priority: string; met: number; breached: number; compliance: number | null }[];
  by_category: { category: string; met: number; breached: number; compliance: number | null }[];
  metric_note: string;
};
export type RuleCondition = { field: string; op: string; value?: unknown };
export type RuleAction = { type: string; [k: string]: unknown };
export type AutomationRule = {
  id: string; name: string; description: string | null; trigger: string; conditions: { match: "all" | "any"; conditions: RuleCondition[] };
  actions: RuleAction[]; is_enabled: boolean; run_order: number; stop_processing: boolean; execution_count: number;
  last_executed_at: string | null; created_at: string; failures_7d: number;
};
export type AutomationCatalogue = {
  triggers: { key: string; label: string }[];
  fields: { key: string; type: "enum" | "text" | "list" | "bool" | "number"; label: string; values: string[] | null; ops: string[] }[];
  no_value_ops: string[]; actions: { type: string; label: string }[]; placeholders: string[];
  templates: { key: string; name: string; description: string; trigger: string; conditions: AutomationRule["conditions"]; actions: RuleAction[] }[];
};
export type AutomationExecution = {
  id: string; rule_id: string; rule_name: string | null; trigger_event: string; subject_type: string; subject_id: string;
  status: string; error: string | null; actions_result: Record<string, unknown>[]; duration_ms: number | null; created_at: string;
};
export type AppNotification = { id: string; type: string; title: string; body: string | null; link: string | null; data: Record<string, unknown>; read_at: string | null; created_at: string };

// ---------------------------------------------------------------- Phase 8: integrations and widget
export type IntegrationStatus = "connected" | "disconnected" | "error" | "unavailable" | "syncing";
export type IntegrationItem = {
  provider: string; name: string; category: string; description: string;
  status: IntegrationStatus; detail: string | null; available: boolean;
};
export type IntegrationCatalogue = { categories: Record<string, string>; items: IntegrationItem[] };
export type IntegrationField = { key: string; label: string; secret: boolean; required: boolean; placeholder: string | null; help: string | null };
export type IntegrationHistory = { at: string; kind: string; ok: boolean; detail: string; stats: Record<string, number>; user_id: string | null };
export type IntegrationDetail = {
  provider: string; name: string; category: string; description: string; can_sync: boolean;
  status: IntegrationStatus; fields: IntegrationField[];
  config: Record<string, string | null>; secrets: Record<string, { set: boolean; hint: string | null }>;
  last_sync_at: string | null; last_error: string | null; history: IntegrationHistory[];
  inbound: { configured: boolean } | null;
  test?: { ok: boolean; detail: string }; sync?: { ok: boolean; stats: Record<string, number> };
};
export type WidgetSettings = {
  title: string; welcome_message: string; brand_color: string; logo_url: string | null;
  position: "bottom-right" | "bottom-left"; supported_languages: string[]; handling_mode: "ai" | "copilot" | "human";
  knowledge_categories: string[]; business_hours: Record<string, [string, string][]>; escalation_contact: string | null;
  enabled_features: Record<string, boolean>; allowed_origins: string[]; is_enabled: boolean; test_mode: boolean;
  rate_limit_per_minute: number;
};
export type WidgetSessionRow = {
  id: string; origin: string; test: boolean; messages: number; language: string | null;
  last_seen_at: string | null; conversation_id: string | null; blocked: boolean;
};
export type WidgetAdmin = {
  provider: "widget"; public_key: string; snippet: string; hosted_url: string; identity_verification: { enabled: boolean };
  config: WidgetSettings; recent_sessions: WidgetSessionRow[];
};

// ---------------------------------------------------------------- Phase 9: analytics and audit
export type MetricKind = "measured" | "evaluation" | "estimate";
export type MetricUnit = "count" | "ratio" | "minutes" | "ms" | "score_5" | "score_1" | "tokens" | "usd";
export type Metric = { value: number | null; n: number | null; kind: MetricKind; unit: MetricUnit; previous?: number | null };
export type PeriodMeta = { start: string; end: string; timezone: string; days: number };
export type KeyCount = { key: string; count: number };
export type Insight = { kind: string; title: string; detail: string; evidence: Record<string, unknown>; link: string | null; severity: "info" | "warning" };
export type DailyRow = Record<string, number | string | null> & { date: string };
export type OverviewData = {
  period: PeriodMeta; kpis: Record<string, Metric>; daily: DailyRow[]; categories: KeyCount[]; priorities: KeyCount[];
  workload: { name: string; open: number; resolved: number }[];
};
export type SupportData = { period: PeriodMeta; metrics: Record<string, Metric>; daily: DailyRow[]; categories: KeyCount[]; priorities: KeyCount[] };
export type EvaluationSummary = {
  id: string; status: string; dataset: string; cases: number; provider: string | null; model: string | null;
  human_reviewed_cases: number; started_at: string; finished_at: string | null; metrics: Record<string, { value: number | null; n: number }>;
  per_language: Record<string, { value: number | null; n: number }>; failures: number; error: string | null;
};
export type AIData = {
  period: PeriodMeta; metrics: Record<string, Metric>; daily: DailyRow[]; outcomes: KeyCount[]; quality_outcomes: KeyCount[];
  providers: KeyCount[]; tokens: { input: number; output: number }; approvals: Record<string, number>;
  tools: { tool: string; calls: number; succeeded: number; failed: number; blocked: number; success_rate: number | null; latency_p50_ms: number | null }[];
  evaluation: EvaluationSummary | null; cost_note: string | null;
};
export type KnowledgeData = {
  period: PeriodMeta; metrics: Record<string, Metric>; daily: DailyRow[]; signals: KeyCount[];
  unanswered: { question: string; count: number }[]; top_gaps: { id: string; topic: string; conversations: number }[];
  cited_articles: { document_id: string; title: string; category: string | null; citations: number }[];
  most_retrieved_all_time: { document_id: string; title: string; category: string | null; retrievals: number }[];
  never_retrieved: { document_id: string; title: string }[];
};
export type AgentRow = {
  user_id: string; name: string; role: string; tickets_resolved: number; resolution_median_min: number | null; replies: number;
  open_workload: number; csat: number | null; csat_n: number; sla_rate: number | null; escalation_rate: number | null; assigned_in_period: number;
};
export type ExecutionRow = {
  id: string; conversation_id: string | null; trigger: string; status: string; outcome: string | null; outcome_reason: string | null;
  started_at: string; duration_ms: number | null; intent: string | null; language: string | null; provider: string | null;
  model: string | null; tokens: number; estimated_cost_usd: number | null; has_error: boolean;
};
export type TimelineEvent = { at: string; kind: string; label: string; node?: string; status?: string; duration_ms?: number; attempt?: number; audit_id?: number };
export type ExecutionTrail = {
  execution: ExecutionRow; graph_version: string; timeline: TimelineEvent[];
  trail: {
    original_message: { text: string | null; received_at: string | null; sender: string | null };
    language: { code: string | null; detected: unknown };
    normalized: string | null;
    intents: { label: string; score: number }[];
    entities: { type: string; value: string; normalized: string | null; verified: boolean | null; source: string | null; reason: string | null }[];
    sentiment: { sentiment: string | null; urgency: string | null };
    context: { summary: string | null; details: Record<string, unknown> | null };
    knowledge: { document_id: string; title: string; section: string; score: number; keyword: number; semantic: number }[];
    retrieval: { relevant: boolean | null; best_score: number | null; threshold: number | null };
    plan: { action?: string; reason?: string; tool_calls?: { tool: string; args: Record<string, unknown> }[] } | null;
    policy: { summary: string | null; decisions: unknown };
    tool_calls: { id: string; tool: string; state_changing: boolean; arguments: Record<string, unknown>; status: string; policy_decision: Record<string, unknown> | null; result: unknown; error: string | null; attempt: number; duration_ms: number | null; requested_by: string; created_at: string }[];
    approvals: { id: string; action: string; risk: string; status: string; decided_by: string | null; decided_at: string | null; note: string | null; requested_at: string }[];
    response: { text: string | null; sent: boolean; sent_at: string | null; suggested: string | null; message_id: string | null };
    quality: { outcome: string | null; score: number | null; failed_checks: string[]; dimensions: Record<string, { label: string; score: number; passed: boolean; evidence: string }> };
    outcome: { outcome: string | null; reason: string | null; handoff: unknown; clarification: unknown };
  };
  debug: null | {
    nodes: { sequence: number; node: string; status: string; started_at: string; duration_ms: number; attempt: number; model_provider: string | null; model_name: string | null; input_tokens: number; output_tokens: number; estimated_cost_usd: number | null; error: string | null; input_summary: unknown; output: unknown }[];
    error: string | null; tokens: { input: number; output: number }; estimated_cost_usd: number | null; cost_known: boolean;
    fallback_reason: string | null; state_keys: string[]; retries: number;
  };
};
export type AuditLogRow = {
  id: number; created_at: string; actor_type: string; actor: string | null; action: string; entity_type: string | null;
  entity_id: string | null; conversation_id: string | null; execution_id: string | null; data: Record<string, unknown>;
  request_id: string | null; row_hash: string;
};
