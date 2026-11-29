/**
 * @fileoverview Approval and draft cards, the per-chat bypass manager and the audit log.
 */
import { useState } from "react";
import { Link } from "react-router";

import { useAuth } from "../auth";
import { useApi } from "../hooks";
import { HarnessNote, KindBadge, NOTE_TEXT, partsText } from "../pages/ExtensionsPage";
import type {
  ApprovalMeta,
  AuditEntry,
  BypassGrant,
  ChatMessage,
  DraftMeta,
  Extension,
} from "../types";
import { CategoryPicker, DEFAULT_CATEGORY } from "./CategoryPicker";
import { Icon } from "./icons";
import {
  PillSelect,
  Badge,
  Button,
  EmptyState,
  Loading,
  Modal,
  Notice,
  PageHeader,
  SearchField,
  TextArea,
  TextInput,
} from "./ui";

/** Bypass choices offered when approving. */
export const BYPASS_OPTIONS = [
  { value: "", label: "仅本次" },
  { value: "1h", label: "1 小时内免审" },
  { value: "1d", label: "1 天内免审" },
  { value: "7d", label: "7 天内免审" },
  { value: "forever", label: "永久免审" },
];

const STATUS: Record<
  ApprovalMeta["status"],
  { label: string; tone: "amber" | "emerald" | "red" | "slate" }
> = {
  pending: { label: "等待审批", tone: "amber" },
  approved: { label: "已批准", tone: "emerald" },
  denied: { label: "已拒绝", tone: "red" },
  cancelled: { label: "已取消", tone: "slate" },
};

function formatTime(iso: string | null): string {
  if (!iso) return "永久";
  return new Date(iso).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** A bot's request to run a dangerous operation; any human in the chat may answer. */
export function ApprovalCard({ msg }: { msg: ChatMessage }) {
  const { authed } = useAuth();
  const meta = msg.meta as unknown as ApprovalMeta;
  const [bypass, setBypass] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = STATUS[meta.status] ?? STATUS.pending;
  const pending = meta.status === "pending";

  const decide = async (approve: boolean) => {
    setBusy(true);
    setError(null);
    try {
      await authed(`/api/approvals/${meta.approval_id}`, {
        body: { approve, bypass: approve && bypass ? bypass : null },
      });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="group"
      aria-label={`${msg.sender_name} 请求审批`}
      className={`mx-auto max-w-xl rounded-xl border bg-white p-3 shadow-sm sm:p-4 ${pending ? "border-amber-300" : "border-slate-200"}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Icon
          name="shield"
          size={18}
          className={pending ? "text-amber-600" : "text-slate-500"}
        />
        <span className="text-sm font-semibold text-slate-900">
          {msg.sender_name} 请求执行危险操作
        </span>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {meta.categories.map((c) => (
          <Badge key={c.id} tone="red">
            {c.label}
          </Badge>
        ))}
      </div>
      <pre className="mt-2 max-h-48 overflow-auto rounded-lg border border-slate-200 bg-neutral-950 px-3 py-2 font-mono text-xs whitespace-pre-wrap text-neutral-100">
        {meta.summary || msg.content}
      </pre>
      <Notice tone="error">{error}</Notice>
      {pending ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <PillSelect
            aria-label="免审时长"
            value={bypass}
            onChange={(e) => setBypass(e.target.value)}
          >
            {BYPASS_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </PillSelect>
          <div className="ml-auto flex gap-2">
            <Button
              size="sm"
              variant="danger"
              disabled={busy}
              onClick={() => decide(false)}
            >
              拒绝
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={busy}
              onClick={() => decide(true)}
            >
              <Icon name="check" size={14} />
              批准
            </Button>
          </div>
        </div>
      ) : (
        meta.decided_by && (
          <p className="mt-2 text-xs text-slate-500">
            由 {meta.decided_by} 处理
          </p>
        )
      )}
    </div>
  );
}

const DRAFT_STATUS: Record<
  DraftMeta["status"],
  { label: string; tone: "amber" | "emerald" | "slate" }
> = {
  pending: { label: "待确认", tone: "amber" },
  confirmed: { label: "已创建", tone: "emerald" },
  discarded: { label: "已放弃", tone: "slate" },
};

/** Editable fields shown on a draft card, per draft type. */
const DRAFT_FIELDS: Record<
  DraftMeta["draft_type"],
  { key: string; label: string; long?: boolean }[]
> = {
  bot: [
    { key: "name", label: "名称" },
    { key: "description", label: "人设与职责", long: true },
  ],
  extension: [],
};

/** A scheduled task drafted together with a bot. */
interface DraftSchedule {
  description?: string;
  cron: string;
  timezone?: string;
  instruction: string;
}

/** The drafted schedules, with a remove button on each while pending. */
function DraftSchedules({
  items,
  onRemove,
}: {
  items: DraftSchedule[];
  onRemove?: (i: number) => void;
}) {
  if (!items.length) return null;
  return (
    <section aria-label="定时任务" className="mb-3">
      <p className="mb-1 text-sm font-medium text-slate-700">
        定时任务（{items.length}）
      </p>
      <ul className="space-y-1.5">
        {items.map((s, i) => (
          <li
            key={i}
            className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2"
          >
            <Icon
              name="clock"
              size={14}
              className="mt-0.5 shrink-0 text-slate-500"
            />
            <div className="min-w-0 flex-1 text-sm">
              <p className="font-medium break-words text-slate-900">
                {s.description || s.instruction}
              </p>
              <p className="text-xs text-slate-600">
                <code>{s.cron}</code> · {s.timezone || "Asia/Shanghai"}
              </p>
              {s.description && (
                <p className="mt-0.5 line-clamp-2 text-xs break-words text-slate-600">
                  {s.instruction}
                </p>
              )}
            </div>
            {onRemove && (
              <button
                type="button"
                aria-label={`移除定时任务 ${s.description || s.cron}`}
                onClick={() => onRemove(i)}
                className="shrink-0 cursor-pointer rounded-md p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-900"
              >
                <Icon name="close" size={14} />
              </button>
            )}
          </li>
        ))}
      </ul>
      {onRemove && (
        <p className="mt-1 text-xs text-slate-600">
          确认后随 Bot 一起创建，结果发到你和这个 Bot 的私聊。
        </p>
      )}
    </section>
  );
}

/** A draft card: a bot from the bot creator, or a skill / plugin from the Skill 助手. */
export function DraftCard({ msg }: { msg: ChatMessage }) {
  const meta = msg.meta as unknown as DraftMeta;
  if (meta.draft_type === "extension") return <ExtensionDraftCard msg={msg} />;
  return <BotDraftCard msg={msg} />;
}

/**
 * A skill or plugin the Skill 助手 wants to install or create. Nothing is added
 * until a human confirms; the confirmer becomes its owner.
 */
function ExtensionDraftCard({ msg }: { msg: ChatMessage }) {
  const { authed } = useAuth();
  const meta = msg.meta as unknown as DraftMeta;
  const data = meta.data;
  const kind = (data.kind === "plugin" ? "plugin" : "skill") as Extension["kind"];
  const create = data.mode === "create";
  const [category, setCategory] = useState(String(data.category ?? ""));
  const [visibility, setVisibility] = useState(
    data.visibility === "private" ? "private" : "public",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pending = meta.status === "pending";
  const label = kind === "plugin" ? "插件" : "Skill";
  const scripts = Array.isArray(data.scripts)
    ? (data.scripts as string[])
    : [];
  const notes = (
    Array.isArray(data.installed_notes) ? data.installed_notes : data.notes
  ) as string[] | undefined;
  const parts = partsText(data.components as Record<string, number> | undefined);
  const status =
    meta.status === "confirmed"
      ? { label: create ? "已创建" : "已安装", tone: "emerald" as const }
      : (DRAFT_STATUS[meta.status] ?? DRAFT_STATUS.pending);

  const act = async (path: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      await authed(`/api/drafts/${msg.id}/${path}`, { method: "POST", body });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="group"
      aria-label={`${msg.sender_name} 的${label}${create ? "创建" : "安装"}草稿`}
      className={`mx-auto max-w-xl rounded-xl border bg-white p-3 shadow-sm sm:p-4 ${pending ? "border-indigo-300" : "border-slate-200"}`}
    >
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Icon
          name="sparkles"
          size={18}
          className={pending ? "text-indigo-600" : "text-slate-500"}
        />
        <span className="text-sm font-semibold text-slate-900">
          {msg.sender_name} 准备{create ? "创建" : "安装"}{label}
        </span>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <div className="mb-3 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <KindBadge kind={kind} />
          <span className="font-mono text-sm font-medium break-all text-slate-900">
            {String(data.name ?? "")}
          </span>
        </div>
        {typeof data.description === "string" && data.description && (
          <p className="text-sm break-words text-slate-700">
            {data.description}
          </p>
        )}
        {!create && typeof data.url === "string" && (
          <a
            href={data.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex max-w-full cursor-pointer items-center gap-1 text-xs text-indigo-700 hover:underline"
          >
            <span className="truncate">{data.url}</span>
            <Icon name="external" size={12} className="shrink-0" />
          </a>
        )}
        {parts && <p className="text-xs text-slate-600">包含 {parts}</p>}
        <HarnessNote
          harnesses={data.harnesses as string[] | null | undefined}
        />
      </div>
      {pending && scripts.length > 0 && (
        <Notice tone="warning">
          包含 {scripts.length} 个脚本文件（{scripts.slice(0, 3).join("、")}
          {scripts.length > 3 ? " 等" : ""}）。挂载后 bot 可能会运行它们，请先确认来源可信。
        </Notice>
      )}
      {(notes ?? []).map((n) => (
        <Notice key={n} tone="warning">
          {NOTE_TEXT[n] ?? n}
        </Notice>
      ))}
      {pending ? (
        <>
          <CategoryPicker value={category} onChange={setCategory} />
          <Notice tone="error">{error}</Notice>
          <div className="flex flex-wrap items-center gap-2">
            <PillSelect
              aria-label="可见范围"
              value={visibility}
              onChange={(e) => setVisibility(e.target.value)}
            >
              <option value="public">公开到市场</option>
              <option value="private">仅自己可见</option>
            </PillSelect>
            <div className="ml-auto flex gap-2">
              <Button size="sm" disabled={busy} onClick={() => act("discard")}>
                放弃
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={busy}
                onClick={() =>
                  act("confirm", {
                    data: { category: category.trim() || DEFAULT_CATEGORY },
                    visibility,
                  })
                }
              >
                <Icon name="check" size={14} />
                {create ? "确认创建" : "确认安装"}
              </Button>
            </div>
          </div>
        </>
      ) : (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {meta.status === "confirmed" && meta.result_id && (
            <Link
              to={`/skills/${meta.result_id}`}
              className="cursor-pointer text-indigo-700 underline"
            >
              查看{label}
            </Link>
          )}
          {meta.decided_by && (
            <span className="text-xs text-slate-500">
              由 {meta.decided_by} 处理
            </span>
          )}
        </div>
      )}
    </div>
  );
}

/** A bot proposed by the bot creator; created only after a human confirms. */
function BotDraftCard({ msg }: { msg: ChatMessage }) {
  const { authed } = useAuth();
  const meta = msg.meta as unknown as DraftMeta;
  const fields = DRAFT_FIELDS[meta.draft_type] ?? DRAFT_FIELDS.bot;
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      fields.map((f) => [f.key, String(meta.data[f.key] ?? "")]),
    ),
  );
  const drafted = Array.isArray(meta.data.schedules)
    ? (meta.data.schedules as DraftSchedule[])
    : null;
  const [schedules, setSchedules] = useState<DraftSchedule[]>(drafted ?? []);
  const [visibility, setVisibility] = useState("private");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = DRAFT_STATUS[meta.status] ?? DRAFT_STATUS.pending;
  const pending = meta.status === "pending";
  const update = typeof meta.data.bot_id === "number";
  const target = String(meta.data.target_name ?? meta.data.name ?? "");

  const act = async (path: string, body?: unknown) => {
    setBusy(true);
    setError(null);
    try {
      await authed(`/api/drafts/${msg.id}/${path}`, { method: "POST", body });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="group"
      aria-label={`${msg.sender_name} 的 Bot ${update ? "修改" : ""}草稿`}
      className={`mx-auto max-w-xl rounded-xl border bg-white p-3 shadow-sm sm:p-4 ${pending ? "border-indigo-300" : "border-slate-200"}`}
    >
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Icon
          name="bot"
          size={18}
          className={pending ? "text-indigo-600" : "text-slate-500"}
        />
        <span className="text-sm font-semibold text-slate-900">
          {update
            ? `${msg.sender_name} 草拟了修改 Bot「${target}」`
            : `${msg.sender_name} 草拟了新建 Bot`}
        </span>
        <Badge tone={status.tone}>
          {update && meta.status === "confirmed" ? "已更新" : status.label}
        </Badge>
      </div>
      {pending ? (
        <>
          {fields.map((f) =>
            f.long ? (
              <TextArea
                key={f.key}
                label={f.label}
                rows={6}
                value={values[f.key]}
                onChange={(e) =>
                  setValues({ ...values, [f.key]: e.target.value })
                }
              />
            ) : (
              <TextInput
                key={f.key}
                label={f.label}
                value={values[f.key]}
                onChange={(e) =>
                  setValues({ ...values, [f.key]: e.target.value })
                }
              />
            ),
          )}
          {typeof meta.data.harness === "string" && (
            <p className="mb-3 text-xs text-slate-600">
              引擎 {meta.data.harness}
              {meta.data.model ? ` · 模型 ${String(meta.data.model)}` : ""}
            </p>
          )}
          <DraftSchedules
            items={schedules}
            onRemove={(i) => setSchedules(schedules.filter((_, j) => j !== i))}
          />
          <Notice tone="error">{error}</Notice>
          {update && (
            <p className="mb-3 text-xs text-slate-600">
              确认后会直接更新这个 Bot，不会新建。未列出的配置保持不变。
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {!update && (
              <PillSelect
                aria-label="可见范围"
                value={visibility}
                onChange={(e) => setVisibility(e.target.value)}
              >
                <option value="private">仅自己可见</option>
                <option value="public">公开</option>
              </PillSelect>
            )}
            <div className="ml-auto flex gap-2">
              <Button size="sm" disabled={busy} onClick={() => act("discard")}>
                放弃
              </Button>
              <Button
                size="sm"
                variant="primary"
                disabled={busy}
                onClick={() =>
                  act("confirm", {
                    data: drafted ? { ...values, schedules } : values,
                    visibility,
                  })
                }
              >
                <Icon name="check" size={14} />
                {update ? "确认更新" : "确认创建"}
              </Button>
            </div>
          </div>
        </>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium text-slate-900">
              {String(meta.data.name ?? meta.data.title ?? msg.content)}
            </span>
            {meta.status === "confirmed" && meta.result_id && (
              <Link
                to={`/bots/${meta.result_id}`}
                className="cursor-pointer text-indigo-700 underline"
              >
                查看 Bot
              </Link>
            )}
            {meta.decided_by && (
              <span className="text-xs text-slate-500">
                由 {meta.decided_by} 处理
              </span>
            )}
          </div>
          {meta.status === "confirmed" &&
            (meta.schedule_ids?.length ?? 0) > 0 && (
              <p className="mt-1 text-xs text-slate-600">
                已创建 {meta.schedule_ids!.length} 个定时任务
              </p>
            )}
        </>
      )}
    </div>
  );
}

/** Renders non-text message kinds; returns null for unknown ones. */
export function MessageCard({ msg }: { msg: ChatMessage }) {
  if (msg.kind === "approval") return <ApprovalCard msg={msg} />;
  if (msg.kind === "draft") return <DraftCard msg={msg} />;
  return null;
}

/** Header button plus modal listing the chat's bypass grants. */
export function BypassButton({ chatId }: { chatId: number }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => setOpen(true)}
        aria-label="免审授权"
      >
        <Icon name="shield" size={18} />
      </Button>
      {open && <BypassModal chatId={chatId} onClose={() => setOpen(false)} />}
    </>
  );
}

function BypassModal({ chatId, onClose }: { chatId: number; onClose(): void }) {
  const { authed } = useAuth();
  const grants = useApi<BypassGrant[]>(`/api/chats/${chatId}/bypass`);
  const [error, setError] = useState<string | null>(null);

  const revoke = async (g: BypassGrant) => {
    setError(null);
    try {
      await authed(`/api/bypass/${g.id}`, { method: "DELETE" });
      grants.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <Modal open title="免审授权" onClose={onClose}>
      <p className="mb-3 text-sm text-slate-600">
        授权期内，对应类别的操作不再弹出审批。授权人离开会话后自动失效，任何成员都可以撤销。
      </p>
      <Notice tone="error">{error ?? grants.error}</Notice>
      {grants.data === undefined ? (
        <Loading />
      ) : grants.data.length === 0 ? (
        <EmptyState title="没有生效中的授权" />
      ) : (
        <ul className="divide-y divide-slate-100">
          {grants.data.map((g) => (
            <li key={g.id} className="flex items-center gap-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium text-slate-900">
                  {g.bot_name} · {g.label}
                </p>
                <p className="text-xs text-slate-500">
                  {g.user_name} 授权 · 到期 {formatTime(g.expires_at)}
                </p>
              </div>
              <Button
                size="sm"
                onClick={() => revoke(g)}
                aria-label={`撤销 ${g.bot_name} ${g.label}`}
              >
                撤销
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}

const ACTIONS: Record<string, string> = {
  "approval.requested": "请求审批",
  "approval.approved": "批准",
  "approval.denied": "拒绝",
  "bypass.granted": "授予免审",
  "bypass.used": "免审放行",
  "bypass.revoked": "撤销免审",
  "secret.read": "读取敏感变量",
  "email.sent": "发送邮件",
};

function describe(detail: Record<string, unknown>): string {
  const parts: string[] = [];
  if (typeof detail.summary === "string") parts.push(detail.summary);
  if (Array.isArray(detail.categories))
    parts.push(`类别 ${detail.categories.join(", ")}`);
  if (typeof detail.name === "string") parts.push(detail.name);
  if (typeof detail.duration === "string")
    parts.push(`时长 ${detail.duration}`);
  if (Array.isArray(detail.to)) parts.push(`收件人 ${detail.to.join(", ")}`);
  return parts.join(" · ");
}

/** Admin view of the audit log, newest first. */
export function AuditPage() {
  const [before, setBefore] = useState<number | null>(null);
  const [actionFilter, setActionFilter] = useState("");
  const [query, setQuery] = useState("");
  const page = useApi<AuditEntry[]>(
    `/api/audit?limit=100${before ? `&before=${before}` : ""}`,
  );
  const rows = page.data;
  const distinctActions = rows
    ? [...new Set(rows.map((r) => r.action))].filter((a) => a in ACTIONS)
    : [];
  const q = query.trim().toLowerCase();
  const filtered = rows?.filter((r) => {
    if (actionFilter && r.action !== actionFilter) return false;
    if (!q) return true;
    const text = [
      ACTIONS[r.action] ?? r.action,
      r.actor_name ?? "",
      r.bot_name ?? "",
      describe(r.detail),
    ]
      .join(" ")
      .toLowerCase();
    return text.includes(q);
  });

  return (
    <section>
      <PageHeader
        title="审计日志"
        subtitle="审批、免审授权、敏感变量读取与邮件发送记录。"
      />
      {rows && rows.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          {distinctActions.length > 1 && (
            <PillSelect
              aria-label="按动作筛选"
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
            >
              <option value="">全部动作</option>
              {distinctActions.map((k) => (
                <option key={k} value={k}>
                  {ACTIONS[k]}
                </option>
              ))}
            </PillSelect>
          )}
          <SearchField
            label="搜索操作人、Bot 或详情"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="flex-1 basis-48 sm:max-w-xs"
          />
        </div>
      )}
      <Notice tone="error">{page.error}</Notice>
      {rows === undefined ? (
        <Loading />
      ) : rows.length === 0 ? (
        <EmptyState title="暂无记录" />
      ) : filtered && filtered.length === 0 ? (
        <EmptyState title="没有匹配的审计记录">调整筛选条件试试。</EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-600">
              <tr>
                <th className="px-3 py-2 font-medium">时间</th>
                <th className="px-3 py-2 font-medium">动作</th>
                <th className="px-3 py-2 font-medium">操作人</th>
                <th className="px-3 py-2 font-medium">Bot</th>
                <th className="px-3 py-2 font-medium">详情</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(filtered ?? rows).map((r) => (
                <tr key={r.id} className="hover:bg-slate-50">
                  <td className="px-3 py-2 whitespace-nowrap tabular-nums text-slate-600">
                    {formatTime(r.created_at)}
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <Badge
                      tone={
                        r.action === "approval.denied"
                          ? "red"
                          : r.action === "approval.approved"
                            ? "emerald"
                            : r.action === "secret.read" || r.action === "bypass.granted"
                              ? "amber"
                              : "slate"
                      }
                    >
                      {ACTIONS[r.action] ?? r.action}
                    </Badge>
                  </td>
                  <td className="px-3 py-2 text-slate-700">
                    {r.actor_name ?? "—"}
                  </td>
                  <td className="px-3 py-2 text-slate-700">
                    {r.bot_name ?? "—"}
                  </td>
                  <td
                    className="max-w-md truncate px-3 py-2 text-slate-600"
                    title={describe(r.detail)}
                  >
                    {describe(r.detail)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-3 flex justify-end gap-2">
        {before !== null && (
          <Button onClick={() => setBefore(null)}>回到最新</Button>
        )}
        {rows && rows.length === 100 && (
          <Button onClick={() => setBefore(rows[rows.length - 1].id)}>
            更早的记录
          </Button>
        )}
      </div>
    </section>
  );
}
