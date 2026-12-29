/**
 * @fileoverview API resource types shared across pages.
 */

/** A skill or Claude Code plugin in the extension market. */
/** A skill or plugin installed for a local agent framework on the server host. */
export interface LocalItem {
  source: string;
  source_label: string;
  kind: 'skill' | 'plugin';
  name: string;
  description: string;
  imported_id: number | null;
}

/** What a GitHub import would bring in, read before anything is saved. */
export interface ImportPreview {
  /** Where to look at the source in a browser. */
  url: string | null;
  /** Pinned source string to import exactly what was previewed. */
  source?: string | null;
  registry?: 'github' | 'npm' | null;
  commit: string | null;
  /** Resolved npm package version. */
  version?: string | null;
  kind: 'skill' | 'plugin' | null;
  name: string | null;
  description: string | null;
  files: {path: string; size: number; script: boolean}[];
  manifest: string | null;
  notes: string[];
  choices: {path: string; name: string; description: string; source: string}[];
}

/** A skill listed on the skills.sh open directory. */
export interface SkillHit {
  source: string;
  skill: string;
  name: string;
  installs: number;
  ref: string;
  page_url: string;
  repo_url: string;
}

export interface Extension {
  id: number;
  owner_id: number | null;
  owner_name: string | null;
  kind: 'skill' | 'plugin';
  /** Slug from SKILL.md or plugin.json; what the agent sees. */
  name: string;
  title: string;
  description: string;
  category: string;
  visibility: 'private' | 'public';
  source: 'upload' | 'github' | 'npm' | 'paste' | 'created' | 'preset' | 'bot';
  source_url: string | null;
  is_preset: boolean;
  /** Owner, or an admin on a built-in plugin. */
  can_edit: boolean;
  forked_from_id: number | null;
  created_at: string;
  updated_at: string;
  /** Import notes such as `hooks_removed` or `has_mcp`. */
  notes: string[];
  /** Counts of what the extension bundles: skills, commands, agents, mcp_stdio, ... */
  components: Record<string, number>;
  /** Harnesses that can mount it; `null` means every harness. */
  harnesses: string[] | null;
}

/** A file inside an extension or a job draft. */
export interface FileEntry {
  path: string;
  size: number;
}

/** An extension with its file list. */
export interface ExtensionDetail extends Extension {
  files: FileEntry[];
}

/** Text of one file; `content` is null for binary files. */
export interface FileContent {
  path: string;
  content: string | null;
}

/** A background skill-creator run. */
export interface SkillJob {
  id: number;
  prompt: string;
  status: 'queued' | 'running' | 'done' | 'failed' | 'accepted';
  error: string | null;
  extension_id: number | null;
  created_at: string;
  finished_at: string | null;
}

/** A job with its log and drafted files. */
export interface SkillJobDetail extends SkillJob {
  log: string;
  files: FileEntry[];
}

/** An environment variable; the value is always masked. */
export interface EnvVar {
  id: number;
  name: string;
  scope: 'user' | 'project';
  project_id: number | null;
  sensitive: boolean;
  description: string;
  /** Group name, '' for none; groups are per scope and bindable as a whole. */
  group: string;
  masked_value: string;
  /** Plain value for non-sensitive variables; null when sensitive. */
  value: string | null;
  created_at: string;
  updated_at: string;
}

/** A project and its root directory on the server. */
export interface Project {
  id: number;
  owner_id: number;
  owner_name: string;
  name: string;
  description: string;
  path: string;
  is_owner: boolean;
  danger_config: Record<string, unknown>;
  repos: Repo[];
  created_at: string;
}

/** Live progress of a background `git clone`. */
export interface CloneProgress {
  stage: string;
  percent: number | null;
  detail: string;
  elapsed_seconds: number;
  shallow: boolean;
}

/** A local repository attached to a project. */
export interface Repo {
  id: number;
  name: string;
  path: string;
  is_git: boolean;
  /** Remote address when the repo was cloned. */
  url?: string | null;
  /** `cloning` while a background clone runs; `failed` keeps the reason in `error`. */
  status?: 'ready' | 'cloning' | 'failed';
  error?: string | null;
  clone_progress?: CloneProgress | null;
}

/** Public metadata for the server's default SSH key (never includes the private key). */
export interface ServerSshKey {
  exists: boolean;
  key_type: string | null;
  public_key: string | null;
  fingerprint: string | null;
}

/** Result of probing SSH authentication against a Git host. */
export interface SshKeyTest {
  ok: boolean;
  host: string;
  message: string;
}

/** A danger rule from the built-in catalog. */
export interface DangerRule {
  id: string;
  label: string;
  description: string;
}

/** Per-bot danger overrides. */
export interface DangerConfig {
  disabled?: string[];
  extra?: {label: string; kind: 'shell' | 'path' | 'mcp'; pattern: string}[];
}

/** A bot; owner-only fields are `null` for other viewers. */
export interface Bot {
  id: number;
  owner_id: number | null;
  owner_name: string | null;
  name: string;
  description: string;
  harness: string;
  model: string | null;
  effort: string | null;
  visibility: 'private' | 'public';
  allow_reference: boolean;
  allow_edit: boolean;
  forked_from_id: number | null;
  system_kind: string | null;
  is_owner: boolean;
  /** Owner, or an admin on a system bot. */
  can_edit: boolean;
  can_use: boolean;
  avatar_url: string;
  extensions: {id: number; kind: 'skill' | 'plugin'; name: string; title: string}[];
  danger_config: DangerConfig;
  env_var_ids: number[] | null;
  /** Whole user-scope env var groups bound to the bot (owner only). */
  env_groups?: string[] | null;
  has_api_key: boolean | null;
  /** Shared harness account the bot runs on; null follows the harness default. */
  account_id: number | null;
  email: string | null;
  smtp: {host: string; port: number; user: string | null; starttls: boolean; ssl: boolean; has_password: boolean} | null;
  created_at: string;
  updated_at: string;
}

/** A harness driver with its availability and model catalog. */
export interface Harness {
  name: string;
  label: string;
  available: boolean;
  version: string | null;
  detail: string | null;
  models: {id: string; label: string}[];
  efforts: {id: string; label: string}[];
  /** Per-model reasoning efforts when models differ; empty array means not tunable. */
  model_efforts?: Record<string, {id: string; label: string}[]>;
  default_model: string | null;
  default_effort: string | null;
  /** The CLI is on PATH; with `available` false it is present but does not run. */
  found?: boolean;
  /** Command the install button runs; `null` when it can't be installed from the UI. */
  install_command?: string | null;
  /** What to do after installing (log in, set an API key). */
  login_hint?: string | null;
  /** Latest install job since the server started. */
  install?: HarnessInstall | null;
}

/** An install run of a harness CLI on the server. */
export interface HarnessInstall {
  name: string;
  command: string;
  status: 'running' | 'succeeded' | 'failed';
  log: string[];
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

/** Result of POST /api/admin/settings/image/test. */
export interface ImageTestResult {
  ok: boolean;
  error: string | null;
  hint: string | null;
  elapsed_ms: number;
  format: string | null;
  size: number | null;
  preview: string | null;
}

/** Result of POST /api/admin/settings/feishu/test. */
export interface FeishuTestResult {
  ok: boolean;
  error: string | null;
  hint: string | null;
  elapsed_ms: number;
  app_name: string | null;
}

/** Instance-wide admin settings. */
export interface InstanceSettings {
  image_api_base: string | null;
  image_api_key_set: boolean;
  image_model: string | null;
  feishu_app_id: string | null;
  feishu_app_secret_set: boolean;
}

/** A harness CLI's own login on the server, as last checked. */
export interface ServerLogin {
  harness: string;
  status: 'ok' | 'failed' | 'unknown';
  detail: string;
  checked_at: string | null;
}

/** A chat in the conversation list. */
export interface Chat {
  id: number;
  kind: 'dm' | 'group';
  title: string;
  project_id: number | null;
  project_name: string | null;
  created_by: number | null;
  updated_at: string;
  avatar_url: string | null;
  last_message: string;
  unread: number;
  /** A bot is taking a turn in this chat right now. */
  busy?: boolean;
}

/** A project-scope env var group bound in a group chat. */
export interface EnvGroupRef {
  owner_id: number;
  name: string;
}

/** A user or bot in a chat. */
export interface ChatMember {
  id: number;
  user_id: number | null;
  bot_id: number | null;
  name: string;
  avatar_url: string | null;
  harness: string | null;
  added_by: number | null;
  repo_ids: number[];
  env_var_ids: number[];
  /** Whole project-scope env var groups; a group belongs to one owner. */
  env_groups?: EnvGroupRef[];
  /** Works in its own git worktrees of `repo_ids`. */
  worktree?: boolean;
  /** Branch those worktrees use, when `worktree` is on. */
  worktree_branch?: string | null;
}

/** A chat with members and which bots are working. */
export interface ChatDetail extends Chat {
  members: ChatMember[];
  busy_bot_ids: number[];
  /** Busy bots still waiting for a free slot or their project folder. */
  queued_bot_ids?: number[];
}

/** A tool call shown under a bot reply. */
export interface ToolCall {
  id: string;
  name: string;
  summary: string;
  ok: boolean | null;
  /** Id of the subagent call (Task / Agent) that made this call. */
  parent?: string | null;
  /** What the agent said just before this call; narration, not the answer. */
  before?: string;
  /** Shortened tool input, when it is safe to show. */
  input?: string;
  /** Shortened tool output, when it is safe to show. */
  output?: string;
  /** Set on history pages, which leave the output out; fetch the message for it. */
  has_output?: boolean;
  started_at?: string;
  finished_at?: string;
}

/** A chat message. */
/** A quoted message as summarized on the quoting message. */
export interface QuoteRef {
  id: number;
  sender_name: string;
  excerpt: string;
}

export interface ChatMessage {
  id: number;
  chat_id: number;
  user_id: number | null;
  bot_id: number | null;
  sender_name: string;
  kind: 'text' | 'system' | 'card' | 'approval' | 'draft' | 'recalled';
  content: string;
  meta: {
    attachments?: {id: number; filename: string; size: number; content_type: string}[];
    mentions?: number[];
    /** The earlier message this one quotes. */
    quote?: QuoteRef;
    tools?: ToolCall[];
    /** The agent's visible reasoning for this reply. */
    thinking?: string;
    /** History page copy: outputs and long reasoning were left out. */
    trimmed?: boolean;
    started_at?: string;
    finished_at?: string;
    error?: string;
    card?: Record<string, unknown>;
    /** Token accounting of the turn; any field may be missing. */
    usage?: Usage;
    /** Earlier messages handed to a fresh session after an engine switch. */
    handoff?: number;
    /** The bot's edited persona was resent to its existing session. */
    persona_updated?: boolean;
    /** System note that starts a new topic. */
    reset?: boolean;
    /** Set on a new-topic note that only one bot's context restarts at. */
    bot_id?: number;
    /** A bot's own summary of the conversation, written to compact its context. */
    compact?: boolean;
    /** New-topic note after a compaction: id of the summary it continues from. */
    compacted?: number;
    [key: string]: unknown;
  };
  status: 'done' | 'streaming' | 'error' | 'interrupted';
  created_at: string;
  /** Present on cross-chat search results so cards can show which chat matched. */
  chat_title?: string;
  chat_kind?: 'dm' | 'group';
}

/** Token accounting a harness reported for one reply. */
export interface Usage {
  context_tokens?: number;
  context_window?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
}

/** Meta of an approval card message. */
export interface ApprovalMeta {
  approval_id: number;
  status: 'pending' | 'approved' | 'denied' | 'cancelled';
  tool: string;
  summary: string;
  categories: {id: string; label: string}[];
  decided_by: string | null;
}

/** Meta of a draft card posted by a preset bot. */
export interface DraftMeta {
  draft_type: 'bot' | 'extension';
  status: 'pending' | 'confirmed' | 'discarded';
  data: Record<string, unknown>;
  result_id?: number;
  schedule_ids?: number[];
  decided_by?: string;
}

/** An active bypass grant in a chat. */
export interface BypassGrant {
  id: number;
  bot_id: number;
  bot_name: string;
  user_id: number;
  user_name: string;
  category: string;
  label: string;
  expires_at: string | null;
  created_at: string;
}

/** An audit log entry. */
export interface AuditEntry {
  id: number;
  action: string;
  actor_name: string | null;
  bot_name: string | null;
  chat_id: number | null;
  detail: Record<string, unknown>;
  created_at: string;
}

/** A cron-triggered instruction for a bot. */
export interface Schedule {
  id: number;
  bot_id: number;
  bot_name: string;
  /** Who assigned the task. */
  owner_id: number;
  owner_name: string;
  /** Only the assigner may pause, run, edit or delete it. */
  can_manage: boolean;
  /** Where each run's output is posted. */
  chat_id: number;
  chat_kind: 'dm' | 'group';
  chat_title: string;
  project_id: number | null;
  description: string;
  cron: string;
  timezone: string;
  instruction: string;
  enabled: boolean;
  last_run_at: string | null;
  last_status: string | null;
  next_run_at: string | null;
  created_at: string;
}

/** A meeting registered in chat whose minutes the bot should fetch. */
export interface Meeting {
  id: number;
  bot_id: number;
  bot_name: string;
  /** Who registered the meeting; only they may cancel or retry it. */
  owner_id: number;
  owner_name: string;
  can_manage: boolean;
  /** Where the minutes are posted. */
  chat_id: number;
  chat_kind: 'dm' | 'group';
  chat_title: string;
  platform: 'feishu' | 'zoom' | 'google';
  platform_label: string;
  invite_url: string;
  meeting_no: string;
  note: string;
  topic: string;
  status: 'pending' | 'done' | 'failed' | 'unsupported' | 'cancelled';
  /** Expected start and end; shown on the calendar, the end drives the first check. */
  starts_at: string;
  ends_at: string;
  started_at: string | null;
  ended_at: string | null;
  minute_token: string;
  attempts: number;
  last_error: string;
  minutes_attachment_id: number | null;
  registered_at: string;
}

/**
 * Builds select options for a harness's models, labelled with the full name
 * and id. Keeps the current value selectable even if the catalog dropped it.
 */
export function modelOptions(models: {id: string; label: string}[], current = ''): {value: string; label: string}[] {
  const opts = models
    .filter((m) => m.id !== 'default')
    .map((m) => ({value: m.id, label: m.label && m.label !== m.id ? `${m.label}（${m.id}）` : m.id}));
  if (current && !opts.some((o) => o.value === current)) opts.unshift({value: current, label: current});
  return [{value: '', label: '默认'}, ...opts];
}

/** A shared model account (Claude Code, Codex, CodeBuddy, ZCode) colleagues maintain together. */
export interface HarnessAccount {
  id: number;
  harness: 'claude' | 'codex' | 'antigravity' | 'codebuddy' | 'zcode';
  name: string;
  kind: 'subscription' | 'api_key';
  base_url: string | null;
  model: string | null;
  /** CodeBuddy edition ('' overseas, internal, ioa) or ZCode platform (zai, bigmodel). */
  region: string | null;
  is_default: boolean;
  note: string;
  masked_secret: string | null;
  logged_in: boolean;
  status: 'unknown' | 'ok' | 'error';
  status_detail: string;
  checked_at: string | null;
  bot_count: number;
  created_by_name: string | null;
  updated_by_name: string | null;
  can_delete: boolean;
  created_at: string;
  updated_at: string;
}

/** A Codex device login, ZCode web login, or Antigravity OAuth login started from the accounts page. */
export interface AccountLogin {
  status: 'idle' | 'running' | 'done' | 'failed';
  url: string | null;
  code: string | null;
  needs_input?: boolean;
  message: string;
}

/** A verified colleague, as listed by `GET /api/users` for invitations. */
export interface DirectoryUser {
  id: number;
  email: string;
  display_name: string;
}

/** One persisted memory entry: project-scoped (groups) or user×bot personal (DMs). */
export interface Memory {
  id: number;
  scope: 'project' | 'bot';
  project_id: number | null;
  bot_id: number | null;
  category: string;
  title: string;
  content: string;
  source: 'manual' | 'bot' | 'auto';
  created_by_name: string | null;
  created_at: string;
  updated_at: string;
}

/** A memory store with its label, suggested categories and entries. */
export interface MemoryList {
  scope: 'project' | 'bot';
  scope_label: string;
  project_id: number | null;
  bot_id: number | null;
  categories: string[];
  items: Memory[];
}

/** Response of `POST /api/chats/:id/memories/extract`. */
export interface MemoryExtractResult {
  added: number;
  updated: number;
  deleted: number;
  items: Memory[];
}

/** Daily bucket in the admin AI token usage dashboard. */
export interface DailyUsagePoint {
  date: string;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_usd: number;
  turns: number;
  active_users: number;
}

/** Per-member row in the admin token usage leaderboard. */
export interface MemberUsageRow {
  user_id: number | null;
  display_name: string;
  email: string;
  is_admin: boolean;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cost_usd: number;
  turns: number;
  estimated_turns: number;
  avg_tokens_per_turn: number;
  share: number;
  top_bot: string | null;
  top_harness: string | null;
  last_active_at: string | null;
}

/** Usage breakdown by harness or source. */
export interface UsageBreakdownRow {
  key: string;
  label: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  turns: number;
  share: number;
}

/** Usage breakdown by harness + model. */
export interface ModelUsageRow {
  harness: string;
  harness_label: string;
  model: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  turns: number;
  share: number;
}

/** Usage breakdown by bot. */
export interface BotUsageRow {
  bot_id: number | null;
  bot_name: string;
  harness: string;
  harness_label: string;
  avatar_url: string | null;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  turns: number;
  avg_context_tokens: number | null;
  share: number;
}

/** Response of `GET /api/admin/usage/summary`. */
export interface UsageSummary {
  range: {
    days: number;
    tz: string;
    start_at: string | null;
    end_at: string;
  };
  totals: {
    total_tokens: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    cost_usd: number;
    cost_recorded_turns: number;
    turns: number;
    estimated_turns: number;
    unreported_turns: number;
    active_users: number;
    total_users: number;
    active_bots: number;
    avg_tokens_per_turn: number;
    avg_duration_ms: number | null;
  };
  previous: {
    total_tokens: number;
    turns: number;
    cost_usd: number;
    active_users: number;
  } | null;
  daily: DailyUsagePoint[];
  members: MemberUsageRow[];
  by_harness: UsageBreakdownRow[];
  by_model: ModelUsageRow[];
  by_bot: BotUsageRow[];
  by_source: UsageBreakdownRow[];
  filters: {
    harnesses: {value: string; label: string}[];
    sources: {value: string; label: string}[];
  };
}

/** Recent call metadata entry inside a member's usage drill-down. */
export interface RecentUsageRecord {
  id: number;
  created_at: string;
  source: string;
  source_label: string;
  bot_id: number | null;
  bot_name: string;
  harness: string;
  harness_label: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  total_tokens: number;
  context_tokens: number | null;
  context_window: number | null;
  estimated: boolean;
  cost_usd: number | null;
  duration_ms: number | null;
  status: string;
  project_name: string | null;
}

/** Response of `GET /api/admin/usage/members/:userId`. */
export interface MemberUsageDetail {
  range: UsageSummary['range'];
  member: MemberUsageRow;
  daily: DailyUsagePoint[];
  by_bot: BotUsageRow[];
  by_model: ModelUsageRow[];
  by_source: UsageBreakdownRow[];
  recent: RecentUsageRecord[];
}
