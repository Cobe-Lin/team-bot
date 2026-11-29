/**
 * @fileoverview Admin-only AI token usage dashboard: KPI overview with period
 * comparison, daily trend chart, member leaderboard with drill-down detail,
 * bot/harness/model/source breakdowns and CSV export.
 */
import {useMemo, useState} from 'react';
import {useSearchParams} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {formatDuration} from '../components/RunTrace';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Loading,
  Modal,
  Notice,
  PageHeader,
  PillSelect,
  SearchField,
  Segmented,
} from '../components/ui';
import {useApi} from '../hooks';
import type {
  BotUsageRow,
  DailyUsagePoint,
  MemberUsageDetail,
  UsageSummary,
} from '../types';
import {BotAvatar} from './BotsPage';
import {InitialAvatar} from './ChatsPage';

type RangeKey = '1' | '7' | '30' | '90' | '0';
type ChartMetric = 'tokens' | 'turns' | 'cost';
type MemberSort = 'tokens' | 'turns' | 'cost' | 'recent';
type BreakdownTab = 'harness' | 'model' | 'source';

const RANGE_OPTIONS: readonly {id: RangeKey; label: string}[] = [
  {id: '1', label: '今日'},
  {id: '7', label: '近 7 天'},
  {id: '30', label: '近 30 天'},
  {id: '90', label: '近 90 天'},
  {id: '0', label: '全部'},
];

const METRIC_OPTIONS: readonly {id: ChartMetric; label: string}[] = [
  {id: 'tokens', label: 'Token'},
  {id: 'turns', label: '调用次数'},
  {id: 'cost', label: '费用'},
];

const BREAKDOWN_TABS: readonly {id: BreakdownTab; label: string}[] = [
  {id: 'harness', label: '按引擎'},
  {id: 'model', label: '按模型'},
  {id: 'source', label: '按场景'},
];

/** Formats large token counts compactly while staying readable (`12.4k`, `1.28M`). */
export function formatTokenCount(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '0';
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2).replace(/\.?0+$/, '')}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2).replace(/\.?0+$/, '')}M`;
  if (n >= 10_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, '')}k`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(2).replace(/\.?0+$/, '')}k`;
  return n.toLocaleString('en-US');
}

/** Formats USD amounts with sensible precision. */
export function formatUsd(amount: number | null | undefined): string {
  if (amount == null || !Number.isFinite(amount) || amount <= 0) return '—';
  if (amount < 0.0001) return '<$0.0001';
  if (amount < 0.01) return `$${amount.toFixed(4)}`;
  if (amount < 100) return `$${amount.toFixed(2)}`;
  return `$${amount.toLocaleString('en-US', {maximumFractionDigits: 2})}`;
}

function formatPercent(share: number): string {
  if (!Number.isFinite(share) || share <= 0) return '0%';
  const pct = share * 100;
  return pct < 0.1 ? '<0.1%' : `${pct.toFixed(1).replace(/\.0$/, '')}%`;
}

function formatRelative(iso: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  const diffMin = Math.floor((Date.now() - d.getTime()) / 60_000);
  if (diffMin < 1) return '刚刚';
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffHour = Math.floor(diffMin / 60);
  if (diffHour < 24) return `${diffHour} 小时前`;
  const diffDay = Math.floor(diffHour / 24);
  if (diffDay < 7) return `${diffDay} 天前`;
  return d.toLocaleDateString('zh-CN', {month: 'numeric', day: 'numeric'});
}

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatShortDay(isoDate: string): string {
  const [, m, d] = isoDate.split('-');
  return m && d ? `${Number(m)}/${Number(d)}` : isoDate;
}

function calcDelta(current: number, previous: number | null | undefined): {text: string; tone: 'emerald' | 'amber' | 'slate'} | null {
  if (previous == null || previous <= 0) return null;
  const pct = ((current - previous) / previous) * 100;
  if (Math.abs(pct) < 0.5) return {text: '持平', tone: 'slate'};
  const sign = pct > 0 ? '+' : '';
  return {
    text: `${sign}${Math.round(pct)}%`,
    tone: pct > 0 ? 'amber' : 'emerald',
  };
}

function localTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai';
  } catch {
    return 'Asia/Shanghai';
  }
}

/** Admin-only member AI token usage statistics dashboard. */
export function AdminUsagePage() {
  const {token} = useAuth();
  const [params, setParams] = useSearchParams();
  const daysParam = params.get('days');
  const range: RangeKey =
    daysParam === '1' || daysParam === '7' || daysParam === '30' || daysParam === '90' || daysParam === '0'
      ? daysParam
      : '30';
  const harness = params.get('harness') ?? '';
  const source = params.get('source') ?? '';
  const detailUserParam = params.get('user');
  const detailUserId = detailUserParam !== null && /^\d+$/.test(detailUserParam) ? Number(detailUserParam) : null;

  const [metric, setMetric] = useState<ChartMetric>('tokens');
  const [sort, setSort] = useState<MemberSort>('tokens');
  const [memberQuery, setMemberQuery] = useState('');
  const [hideInactive, setHideInactive] = useState(false);
  const [breakdownTab, setBreakdownTab] = useState<BreakdownTab>('harness');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const tz = useMemo(() => localTimeZone(), []);
  const apiQuery = useMemo(() => {
    const q = new URLSearchParams({days: range, tz});
    if (harness) q.set('harness', harness);
    if (source) q.set('source', source);
    return q.toString();
  }, [range, tz, harness, source]);

  const summary = useApi<UsageSummary>(`/api/admin/usage/summary?${apiQuery}`);

  const updateParam = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, {replace: true});
  };

  async function exportCsv() {
    setExporting(true);
    setExportError(null);
    try {
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const resp = await fetch(`/api/admin/usage/export.csv?${apiQuery}`, {
        headers,
        credentials: 'same-origin',
      });
      if (!resp.ok) throw new Error(`导出失败（${resp.status}）`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `team-bot-token-usage-${range === '0' ? 'all' : `${range}d`}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setExportError((e as Error).message);
    } finally {
      setExporting(false);
    }
  }

  const members = useMemo(() => {
    const list = summary.data?.members ?? [];
    const q = memberQuery.trim().toLowerCase();
    const filtered = list.filter((m) => {
      if (hideInactive && m.turns === 0 && m.total_tokens === 0) return false;
      if (!q) return true;
      return (
        m.display_name.toLowerCase().includes(q) ||
        m.email.toLowerCase().includes(q) ||
        (m.top_bot?.toLowerCase().includes(q) ?? false) ||
        (m.top_harness?.toLowerCase().includes(q) ?? false)
      );
    });
    return [...filtered].sort((a, b) => {
      if (sort === 'turns') return b.turns - a.turns || b.total_tokens - a.total_tokens;
      if (sort === 'cost') return b.cost_usd - a.cost_usd || b.total_tokens - a.total_tokens;
      if (sort === 'recent') {
        const ta = a.last_active_at ? Date.parse(a.last_active_at) : 0;
        const tb = b.last_active_at ? Date.parse(b.last_active_at) : 0;
        return tb - ta || b.total_tokens - a.total_tokens;
      }
      return b.total_tokens - a.total_tokens || b.turns - a.turns;
    });
  }, [summary.data?.members, memberQuery, hideInactive, sort]);

  const data = summary.data;
  const totals = data?.totals;
  const prev = data?.previous;
  const tokenDelta = totals ? calcDelta(totals.total_tokens, prev?.total_tokens) : null;
  const turnsDelta = totals ? calcDelta(totals.turns, prev?.turns) : null;
  const costDelta = totals && totals.cost_recorded_turns > 0 ? calcDelta(totals.cost_usd, prev?.cost_usd) : null;
  const activeUsersDelta = totals ? calcDelta(totals.active_users, prev?.active_users) : null;

  const hasFilters = Boolean(harness || source);
  const transparencyNotes: string[] = [];
  if (totals && totals.estimated_turns > 0) {
    transparencyNotes.push(`${totals.estimated_turns} 次调用未上报输入/输出明细，已按上下文长度估算`);
  }
  if (totals && totals.unreported_turns > 0) {
    transparencyNotes.push(`${totals.unreported_turns} 次调用的 CLI 未返回 Token 计数`);
  }

  return (
    <section>
      <PageHeader
        title="成员用量看板"
        subtitle="仅管理员可见 · 按成员、Bot、引擎与场景统计全团队 AI Token 消耗与调用活跃度。"
        actions={
          <>
            <Button size="sm" onClick={() => summary.reload()} aria-label="刷新数据" title="刷新">
              <Icon name="refresh" size={15} />
              <span className="hidden sm:inline">刷新</span>
            </Button>
            <Button size="sm" variant="primary" disabled={exporting || !data} onClick={() => void exportCsv()}>
              <Icon name="download" size={15} />
              {exporting ? '导出中…' : '导出 CSV'}
            </Button>
          </>
        }
      />

      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Segmented
          label="统计周期"
          options={RANGE_OPTIONS}
          value={range}
          onChange={(id) => updateParam({days: id === '30' ? null : id})}
        />
        {data && data.filters.harnesses.length > 0 && (
          <PillSelect
            aria-label="按引擎筛选"
            value={harness}
            onChange={(e) => updateParam({harness: e.target.value || null})}
          >
            <option value="">全部引擎</option>
            {data.filters.harnesses.map((h) => (
              <option key={h.value} value={h.value}>
                {h.label}
              </option>
            ))}
          </PillSelect>
        )}
        {data && data.filters.sources.length > 0 && (
          <PillSelect
            aria-label="按场景筛选"
            value={source}
            onChange={(e) => updateParam({source: e.target.value || null})}
          >
            <option value="">全部场景</option>
            {data.filters.sources.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </PillSelect>
        )}
        {hasFilters && (
          <Button size="sm" variant="ghost" onClick={() => updateParam({harness: null, source: null})}>
            清除筛选
          </Button>
        )}
      </div>

      <Notice tone="error">{exportError ?? summary.error}</Notice>

      {!data || !totals ? (
        <Loading />
      ) : (
        <div className="space-y-5">
          {/* KPI Strip */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" data-testid="usage-kpi-grid">
            <KpiCard
              label="总 Token 消耗"
              value={formatTokenCount(totals.total_tokens)}
              exact={totals.total_tokens.toLocaleString('en-US')}
              delta={tokenDelta}
              hint={
                totals.input_tokens > 0 || totals.output_tokens > 0
                  ? `输入 ${formatTokenCount(totals.input_tokens)} · 输出 ${formatTokenCount(totals.output_tokens)}`
                  : totals.turns > 0
                    ? '按上报上下文统计'
                    : '所选周期暂无记录'
              }
              subHint={
                totals.cache_read_tokens > 0
                  ? `含缓存读取 ${formatTokenCount(totals.cache_read_tokens)}`
                  : undefined
              }
            />
            <KpiCard
              label="已记录费用"
              value={totals.cost_recorded_turns > 0 ? formatUsd(totals.cost_usd) : '—'}
              delta={costDelta}
              hint={
                totals.cost_recorded_turns > 0
                  ? `${totals.cost_recorded_turns} / ${totals.turns} 次调用上报费用`
                  : '当前引擎未上报费用数据'
              }
            />
            <KpiCard
              label="AI 调用次数"
              value={totals.turns.toLocaleString('en-US')}
              delta={turnsDelta}
              hint={
                totals.turns > 0
                  ? `均耗 ${formatTokenCount(totals.avg_tokens_per_turn)} / 次${
                      totals.avg_duration_ms != null ? ` · 均时 ${formatDuration(totals.avg_duration_ms)}` : ''
                    }`
                  : '包含对话与后台任务'
              }
            />
            <KpiCard
              label="活跃成员"
              value={`${totals.active_users} / ${totals.total_users}`}
              delta={activeUsersDelta}
              hint={`活跃 Bot ${totals.active_bots} 个`}
            />
          </div>

          {transparencyNotes.length > 0 && (
            <p className="-mt-2 px-1 text-xs text-slate-500">
              说明：{transparencyNotes.join('；')}。
            </p>
          )}

          {/* Daily Trend Chart */}
          <Card className="p-4 sm:p-5">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">每日消耗趋势</h2>
                <p className="text-xs text-slate-500">悬停或选中任意日期查看当日输入、输出、费用与活跃人数</p>
              </div>
              <Segmented<ChartMetric> label="趋势维度" options={METRIC_OPTIONS} value={metric} onChange={setMetric} />
            </div>
            <UsageTrendChart points={data.daily} metric={metric} />
          </Card>

          {/* Member Leaderboard */}
          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3.5 sm:px-5">
              <div>
                <h2 className="text-base font-semibold text-slate-900">成员使用量排行</h2>
                <p className="text-xs text-slate-500">点击任意成员查看个人趋势、常用 Bot 与近期调用元数据</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <SearchField
                  label="搜索成员或常用 Bot"
                  value={memberQuery}
                  onChange={(e) => setMemberQuery(e.target.value)}
                  className="w-48 sm:w-56"
                />
                <PillSelect
                  aria-label="成员排序方式"
                  value={sort}
                  onChange={(e) => setSort(e.target.value as MemberSort)}
                >
                  <option value="tokens">按总 Token</option>
                  <option value="turns">按调用次数</option>
                  <option value="cost">按费用</option>
                  <option value="recent">按最近活跃</option>
                </PillSelect>
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-slate-200 px-3 py-1.5 text-xs text-slate-600 select-none hover:bg-slate-50">
                  <input
                    type="checkbox"
                    checked={hideInactive}
                    onChange={(e) => setHideInactive(e.target.checked)}
                    className="size-3.5 accent-indigo-600"
                  />
                  隐藏 0 用量
                </label>
              </div>
            </div>

            {members.length === 0 ? (
              <div className="p-6">
                <EmptyState title="没有匹配的成员记录">调整搜索词、筛选条件或统计周期再试。</EmptyState>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-500">
                    <tr>
                      <th className="py-2.5 pr-2 pl-4 font-medium sm:pl-5">#</th>
                      <th className="px-3 py-2.5 font-medium">成员</th>
                      <th className="px-3 py-2.5 font-medium">总 Token · 占比</th>
                      <th className="px-3 py-2.5 text-right font-medium">输入 / 输出</th>
                      <th className="px-3 py-2.5 text-right font-medium">调用次数</th>
                      <th className="px-3 py-2.5 text-right font-medium">费用</th>
                      <th className="px-3 py-2.5 font-medium">常用 Bot / 引擎</th>
                      <th className="py-2.5 pr-4 pl-3 text-right font-medium sm:pr-5">最近活跃</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {members.map((m, idx) => (
                      <tr
                        key={m.user_id ?? 'system'}
                        onClick={() => updateParam({user: String(m.user_id ?? 0)})}
                        className="group cursor-pointer transition-colors hover:bg-slate-50"
                      >
                        <td className="py-3 pr-2 pl-4 tabular-nums sm:pl-5">
                          <span
                            className={`inline-flex size-6 items-center justify-center rounded-full text-xs font-medium ${
                              idx < 3 && m.total_tokens > 0
                                ? 'bg-slate-900 text-white'
                                : 'text-slate-500'
                            }`}
                          >
                            {idx + 1}
                          </span>
                        </td>
                        <td className="px-3 py-3">
                          <div className="flex items-center gap-2.5">
                            <InitialAvatar name={m.display_name} size={32} />
                            <div className="min-w-0">
                              <p className="flex items-center gap-1.5 font-medium text-slate-900 group-hover:underline">
                                <span className="truncate">{m.display_name}</span>
                                {m.is_admin && <Badge tone="indigo">管理员</Badge>}
                              </p>
                              {m.email && <p className="truncate text-xs text-slate-500">{m.email}</p>}
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <div className="w-40">
                            <div className="flex items-baseline justify-between gap-2 tabular-nums">
                              <span
                                className="font-semibold text-slate-900"
                                title={m.total_tokens.toLocaleString('en-US')}
                              >
                                {formatTokenCount(m.total_tokens)}
                              </span>
                              <span className="text-xs text-slate-500">{formatPercent(m.share)}</span>
                            </div>
                            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                              <div
                                className="h-full rounded-full bg-slate-900 transition-all duration-300"
                                style={{width: m.total_tokens > 0 ? `${Math.max(2, Math.min(100, m.share * 100))}%` : '0%'}}
                              />
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3 text-right font-mono text-xs whitespace-nowrap tabular-nums text-slate-600">
                          {m.input_tokens > 0 || m.output_tokens > 0 ? (
                            <>
                              <span>{formatTokenCount(m.input_tokens)}</span>
                              <span className="mx-1 text-slate-400">/</span>
                              <span className="text-emerald-700">{formatTokenCount(m.output_tokens)}</span>
                            </>
                          ) : m.estimated_turns > 0 ? (
                            <span className="text-slate-400">估算</span>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right whitespace-nowrap tabular-nums">
                          <span className="font-medium text-slate-900">{m.turns.toLocaleString('en-US')}</span>
                          {m.turns > 0 && (
                            <span className="block text-[11px] text-slate-500">
                              均 {formatTokenCount(m.avg_tokens_per_turn)}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right font-mono text-xs whitespace-nowrap tabular-nums text-slate-700">
                          {formatUsd(m.cost_usd)}
                        </td>
                        <td className="px-3 py-3 text-xs text-slate-600">
                          {m.top_bot || m.top_harness ? (
                            <div className="max-w-[160px] truncate" title={[m.top_bot, m.top_harness].filter(Boolean).join(' · ')}>
                              <span className="font-medium text-slate-800">{m.top_bot ?? '—'}</span>
                              {m.top_harness && <span className="block text-slate-500">{m.top_harness}</span>}
                            </div>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="py-3 pr-4 pl-3 text-right text-xs whitespace-nowrap text-slate-500 sm:pr-5">
                          <span className="inline-flex items-center gap-1">
                            {formatRelative(m.last_active_at)}
                            <Icon name="chevron" size={14} className="text-slate-400 transition-transform group-hover:translate-x-0.5" />
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {/* Bottom Split: Top Bots + Harness / Model / Source Breakdown */}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card className="p-4 sm:p-5">
              <div className="mb-3 flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">Bot 消耗排行</h2>
                  <p className="text-xs text-slate-500">关注平均上下文偏高的 Bot，及时引导压缩或精简提示词</p>
                </div>
                <span className="text-xs tabular-nums text-slate-500">{data.by_bot.length} 个 Bot</span>
              </div>
              {data.by_bot.length === 0 ? (
                <EmptyState title="暂无 Bot 用量记录" />
              ) : (
                <ul className="space-y-3">
                  {data.by_bot.slice(0, 8).map((b) => (
                    <BotUsageItem key={`${b.bot_id ?? 'sys'}-${b.bot_name}`} bot={b} />
                  ))}
                </ul>
              )}
            </Card>

            <Card className="p-4 sm:p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">结构分布</h2>
                  <p className="text-xs text-slate-500">了解 Token 主要花在哪些引擎、模型与协作场景</p>
                </div>
                <Segmented<BreakdownTab> label="分布维度" options={BREAKDOWN_TABS} value={breakdownTab} onChange={setBreakdownTab} />
              </div>

              {breakdownTab === 'harness' && (
                <BreakdownList
                  emptyTitle="暂无引擎用量记录"
                  rows={data.by_harness.map((h) => ({
                    key: h.key,
                    title: h.label,
                    subtitle: `${h.turns} 次调用${h.cost_usd > 0 ? ` · ${formatUsd(h.cost_usd)}` : ''}`,
                    total: h.total_tokens,
                    share: h.share,
                  }))}
                />
              )}
              {breakdownTab === 'model' && (
                <BreakdownList
                  emptyTitle="暂无模型用量记录"
                  rows={data.by_model.slice(0, 10).map((m) => ({
                    key: `${m.harness}:${m.model}`,
                    title: m.model,
                    subtitle: `${m.harness_label} · ${m.turns} 次调用${m.cost_usd > 0 ? ` · ${formatUsd(m.cost_usd)}` : ''}`,
                    total: m.total_tokens,
                    share: m.share,
                    monoTitle: true,
                  }))}
                />
              )}
              {breakdownTab === 'source' && (
                <BreakdownList
                  emptyTitle="暂无场景用量记录"
                  rows={data.by_source.map((s) => ({
                    key: s.key,
                    title: s.label,
                    subtitle: `${s.turns} 次调用${s.cost_usd > 0 ? ` · ${formatUsd(s.cost_usd)}` : ''}`,
                    total: s.total_tokens,
                    share: s.share,
                  }))}
                />
              )}
            </Card>
          </div>
        </div>
      )}

      {detailUserId !== null && (
        <MemberDetailModal
          userId={detailUserId}
          apiQuery={apiQuery}
          onClose={() => updateParam({user: null})}
        />
      )}
    </section>
  );
}

function KpiCard({
  label,
  value,
  exact,
  delta,
  hint,
  subHint,
}: {
  label: string;
  value: string;
  exact?: string;
  delta: {text: string; tone: 'emerald' | 'amber' | 'slate'} | null;
  hint: string;
  subHint?: string;
}) {
  return (
    <Card className="p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-slate-500">{label}</span>
        {delta && <Badge tone={delta.tone}>环比 {delta.text}</Badge>}
      </div>
      <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums text-slate-900" title={exact}>
        {value}
      </p>
      <p className="mt-1 truncate text-xs text-slate-500" title={subHint ? `${hint}（${subHint}）` : hint}>
        {hint}
      </p>
      {subHint && <p className="mt-0.5 truncate text-[11px] text-slate-400">{subHint}</p>}
    </Card>
  );
}

/** Responsive SVG daily bar chart with stacked Input/Output and inline hover readout. */
function UsageTrendChart({points, metric}: {points: DailyUsagePoint[]; metric: ChartMetric}) {
  const [activeIdx, setActiveIdx] = useState<number | null>(null);
  const safeIdx = activeIdx !== null && activeIdx < points.length ? activeIdx : null;
  const focused = safeIdx !== null ? points[safeIdx] : null;

  const metricValue = (p: DailyUsagePoint) =>
    metric === 'tokens' ? p.total_tokens : metric === 'turns' ? p.turns : p.cost_usd;

  const maxVal = Math.max(0, ...points.map(metricValue));
  const hasAny = maxVal > 0;

  // Layout coordinates inside fixed viewBox for crisp scaling.
  const W = 760;
  const H = 200;
  const PAD_L = 48;
  const PAD_R = 12;
  const PAD_T = 14;
  const PAD_B = 26;
  const chartW = W - PAD_L - PAD_R;
  const chartH = H - PAD_T - PAD_B;
  const count = Math.max(1, points.length);
  const slotW = chartW / count;
  const barW = Math.max(3, Math.min(28, slotW * 0.64));

  const ticks = [0, 0.5, 1].map((frac) => ({
    y: PAD_T + chartH * (1 - frac),
    val: maxVal * frac,
  }));

  const labelStep = count <= 8 ? 1 : count <= 16 ? 2 : count <= 35 ? 5 : count <= 65 ? 10 : 15;

  const formatTick = (v: number) => {
    if (metric === 'cost') return v === 0 ? '$0' : v < 1 ? `$${v.toFixed(2)}` : `$${Math.round(v)}`;
    if (metric === 'turns') return String(Math.round(v));
    return formatTokenCount(Math.round(v));
  };

  return (
    <div>
      {/* Live Readout Bar — never clips on narrow viewports */}
      <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-2 rounded-xl bg-slate-50 px-3 py-1.5 text-xs">
        {focused ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 tabular-nums text-slate-700">
            <span className="font-semibold text-slate-900">{focused.date}</span>
            <span>总计 {formatTokenCount(focused.total_tokens)}</span>
            {(focused.input_tokens > 0 || focused.output_tokens > 0) && (
              <span>
                输入 {formatTokenCount(focused.input_tokens)} · 输出 {formatTokenCount(focused.output_tokens)}
              </span>
            )}
            <span>{focused.turns} 次调用</span>
            {focused.cost_usd > 0 && <span>{formatUsd(focused.cost_usd)}</span>}
            <span>{focused.active_users} 人活跃</span>
          </div>
        ) : (
          <span className="text-slate-500">
            {hasAny ? `共 ${points.length} 天趋势 · 移动鼠标或按方向键查看单日明细` : '当前周期内暂无趋势数据'}
          </span>
        )}
        {metric === 'tokens' && (
          <div className="flex items-center gap-3 text-[11px] text-slate-500">
            <span className="inline-flex items-center gap-1">
              <span aria-hidden className="size-2 rounded-xs bg-slate-900" />
              输入
            </span>
            <span className="inline-flex items-center gap-1">
              <span aria-hidden className="size-2 rounded-xs bg-emerald-600" />
              输出
            </span>
            <span className="inline-flex items-center gap-1">
              <span aria-hidden className="size-2 rounded-xs bg-slate-400" />
              上下文估算
            </span>
          </div>
        )}
      </div>

      <div className="w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="h-48 w-full min-w-[360px] select-none"
          role="img"
          aria-label="每日 AI Token 消耗趋势图"
          onMouseLeave={() => setActiveIdx(null)}
        >
          {/* Horizontal gridlines + Y labels */}
          {ticks.map((t, i) => (
            <g key={i}>
              <line
                x1={PAD_L}
                x2={W - PAD_R}
                y1={t.y}
                y2={t.y}
                className="stroke-slate-200"
                strokeWidth={1}
                strokeDasharray={i === 0 ? undefined : '3 3'}
              />
              <text
                x={PAD_L - 8}
                y={t.y + 3.5}
                textAnchor="end"
                className="fill-slate-400 text-[10px] tabular-nums"
              >
                {hasAny ? formatTick(t.val) : i === 0 ? '0' : ''}
              </text>
            </g>
          ))}

          {/* Bars */}
          {points.map((p, i) => {
            const val = metricValue(p);
            const cx = PAD_L + slotW * (i + 0.5);
            const x = cx - barW / 2;
            const totalH = hasAny && val > 0 ? Math.max(2, (val / maxVal) * chartH) : 0;
            const yTop = PAD_T + chartH - totalH;
            const hovered = safeIdx === i;

            // Stacked breakdown in token mode
            let estH = 0;
            let outH = 0;
            let inH = totalH;
            if (metric === 'tokens' && p.total_tokens > 0 && totalH > 0) {
              const ioSum = p.input_tokens + p.output_tokens;
              const estPart = Math.max(0, p.total_tokens - ioSum);
              estH = (estPart / p.total_tokens) * totalH;
              outH = (p.output_tokens / p.total_tokens) * totalH;
              inH = Math.max(0, totalH - outH - estH);
            }

            const showXLabel = i === 0 || i === points.length - 1 || i % labelStep === 0;

            return (
              <g
                key={p.date}
                tabIndex={0}
                role="button"
                aria-label={`${p.date}：${formatTokenCount(p.total_tokens)} tokens，${p.turns} 次调用`}
                onMouseEnter={() => setActiveIdx(i)}
                onFocus={() => setActiveIdx(i)}
                className="cursor-pointer outline-none"
              >
                {/* Invisible hit column */}
                <rect
                  x={PAD_L + slotW * i}
                  y={PAD_T}
                  width={slotW}
                  height={chartH}
                  className={hovered ? 'fill-slate-100/80' : 'fill-transparent'}
                />
                {totalH > 0 && metric === 'tokens' ? (
                  <>
                    {inH > 0 && (
                      <rect
                        x={x}
                        y={PAD_T + chartH - inH}
                        width={barW}
                        height={inH}
                        rx={outH === 0 && estH === 0 ? 3 : 0}
                        className="fill-slate-900 transition-opacity"
                        opacity={safeIdx === null || hovered ? 1 : 0.45}
                      />
                    )}
                    {outH > 0 && (
                      <rect
                        x={x}
                        y={PAD_T + chartH - inH - outH}
                        width={barW}
                        height={outH}
                        rx={estH === 0 ? 3 : 0}
                        className="fill-emerald-600 transition-opacity"
                        opacity={safeIdx === null || hovered ? 1 : 0.45}
                      />
                    )}
                    {estH > 0 && (
                      <rect
                        x={x}
                        y={yTop}
                        width={barW}
                        height={estH}
                        rx={3}
                        className="fill-slate-400 transition-opacity"
                        opacity={safeIdx === null || hovered ? 1 : 0.45}
                      />
                    )}
                  </>
                ) : totalH > 0 ? (
                  <rect
                    x={x}
                    y={yTop}
                    width={barW}
                    height={totalH}
                    rx={3}
                    className="fill-slate-900 transition-opacity"
                    opacity={safeIdx === null || hovered ? 1 : 0.45}
                  />
                ) : null}
                {showXLabel && (
                  <text
                    x={cx}
                    y={H - 6}
                    textAnchor="middle"
                    className={`text-[10px] tabular-nums ${hovered ? 'fill-slate-900 font-medium' : 'fill-slate-400'}`}
                  >
                    {formatShortDay(p.date)}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

function BotUsageItem({bot}: {bot: BotUsageRow}) {
  return (
    <li>
      <div className="flex items-center gap-2.5">
        {bot.avatar_url ? (
          <BotAvatar bot={{avatar_url: bot.avatar_url, name: bot.bot_name}} size={30} />
        ) : (
          <InitialAvatar name={bot.bot_name} size={30} />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-2">
            <span className="truncate text-sm font-medium text-slate-900">{bot.bot_name}</span>
            <span className="shrink-0 text-sm font-semibold tabular-nums text-slate-900">
              {formatTokenCount(bot.total_tokens)}
            </span>
          </div>
          <div className="mt-0.5 flex items-center justify-between gap-2 text-xs text-slate-500">
            <span className="min-w-0 truncate" title={`${bot.harness_label} · ${bot.turns} 次${bot.avg_context_tokens ? ` · 均上下文 ${formatTokenCount(bot.avg_context_tokens)}` : ''}`}>
              {bot.harness_label} · {bot.turns} 次
              {bot.avg_context_tokens ? ` · 上下文 ${formatTokenCount(bot.avg_context_tokens)}` : ''}
            </span>
            <span className="shrink-0 whitespace-nowrap tabular-nums">
              {bot.cost_usd > 0 ? `${formatUsd(bot.cost_usd)} · ` : ''}
              {formatPercent(bot.share)}
            </span>
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-slate-900 transition-all duration-300"
              style={{width: bot.total_tokens > 0 ? `${Math.max(2, Math.min(100, bot.share * 100))}%` : '0%'}}
            />
          </div>
        </div>
      </div>
    </li>
  );
}

function BreakdownList({
  rows,
  emptyTitle,
}: {
  rows: {key: string; title: string; subtitle: string; total: number; share: number; monoTitle?: boolean}[];
  emptyTitle: string;
}) {
  if (rows.length === 0) return <EmptyState title={emptyTitle} />;
  return (
    <ul className="space-y-3">
      {rows.map((r) => (
        <li key={r.key}>
          <div className="flex items-baseline justify-between gap-2">
            <span className={`truncate text-sm font-medium text-slate-900 ${r.monoTitle ? 'font-mono text-xs' : ''}`} title={r.title}>
              {r.title}
            </span>
            <span className="shrink-0 text-sm font-semibold tabular-nums text-slate-900">
              {formatTokenCount(r.total)}
            </span>
          </div>
          <div className="mt-0.5 flex items-center justify-between gap-2 text-xs text-slate-500">
            <span className="truncate">{r.subtitle}</span>
            <span className="shrink-0 tabular-nums">{formatPercent(r.share)}</span>
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
            <div
              className="h-full rounded-full bg-slate-900 transition-all duration-300"
              style={{width: r.total > 0 ? `${Math.max(2, Math.min(100, r.share * 100))}%` : '0%'}}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Drill-down dialog showing a single member's trend, breakdowns and call metadata. */
function MemberDetailModal({
  userId,
  apiQuery,
  onClose,
}: {
  userId: number;
  apiQuery: string;
  onClose(): void;
}) {
  const detail = useApi<MemberUsageDetail>(`/api/admin/usage/members/${userId}?${apiQuery}`);
  const m = detail.data?.member;

  return (
    <Modal open wide maximizable title={m ? `${m.display_name} 的 AI 用量明细` : '成员用量明细'} onClose={onClose}>
      <Notice tone="error">{detail.error}</Notice>
      {!detail.data || !m ? (
        <Loading />
      ) : (
        <div className="space-y-5">
          {/* Header summary strip */}
          <div className="flex flex-wrap items-center gap-3">
            <InitialAvatar name={m.display_name} size={40} />
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-2 font-semibold text-slate-900">
                <span>{m.display_name}</span>
                {m.is_admin && <Badge tone="indigo">管理员</Badge>}
              </p>
              {m.email && <p className="text-xs text-slate-500">{m.email}</p>}
            </div>
            <div className="flex flex-wrap gap-4 text-right tabular-nums">
              <div>
                <span className="block text-[11px] text-slate-500">总 Token</span>
                <span className="text-base font-semibold text-slate-900">{formatTokenCount(m.total_tokens)}</span>
              </div>
              <div>
                <span className="block text-[11px] text-slate-500">输入 / 输出</span>
                <span className="font-mono text-sm text-slate-700">
                  {formatTokenCount(m.input_tokens)} / {formatTokenCount(m.output_tokens)}
                </span>
              </div>
              <div>
                <span className="block text-[11px] text-slate-500">调用次数</span>
                <span className="text-base font-semibold text-slate-900">{m.turns}</span>
              </div>
              <div>
                <span className="block text-[11px] text-slate-500">已记录费用</span>
                <span className="text-base font-semibold text-slate-900">{formatUsd(m.cost_usd)}</span>
              </div>
            </div>
          </div>

          {/* Personal daily chart */}
          <div className="rounded-xl border border-slate-200 p-3 sm:p-4">
            <h3 className="mb-2 text-sm font-medium text-slate-800">每日趋势</h3>
            <UsageTrendChart points={detail.data.daily} metric="tokens" />
          </div>

          {/* Bot + Model side by side */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="rounded-xl border border-slate-200 p-3.5">
              <h3 className="mb-2.5 text-sm font-medium text-slate-800">常用 Bot</h3>
              <ul className="space-y-2.5">
                {detail.data.by_bot.length === 0 ? (
                  <li className="text-xs text-slate-500">暂无记录</li>
                ) : (
                  detail.data.by_bot.slice(0, 5).map((b) => (
                    <BotUsageItem key={`${b.bot_id ?? 'sys'}-${b.bot_name}`} bot={b} />
                  ))
                )}
              </ul>
            </div>
            <div className="rounded-xl border border-slate-200 p-3.5">
              <h3 className="mb-2.5 text-sm font-medium text-slate-800">引擎与模型</h3>
              <BreakdownList
                emptyTitle="暂无记录"
                rows={detail.data.by_model.slice(0, 5).map((x) => ({
                  key: `${x.harness}:${x.model}`,
                  title: x.model,
                  subtitle: `${x.harness_label} · ${x.turns} 次`,
                  total: x.total_tokens,
                  share: x.share,
                  monoTitle: true,
                }))}
              />
            </div>
          </div>

          {/* Recent metadata table */}
          <div>
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-medium text-slate-800">近期调用记录（仅展示统计元数据，不含私聊正文）</h3>
              <span className="text-xs text-slate-500">最近 {detail.data.recent.length} 条</span>
            </div>
            {detail.data.recent.length === 0 ? (
              <EmptyState title="所选周期内暂无调用记录" />
            ) : (
              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="w-full min-w-[600px] text-left text-xs">
                  <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                    <tr>
                      <th className="px-3 py-2 font-medium">时间</th>
                      <th className="px-3 py-2 font-medium">场景</th>
                      <th className="px-3 py-2 font-medium">Bot / 模型</th>
                      <th className="px-3 py-2 text-right font-medium">总 Token</th>
                      <th className="px-3 py-2 text-right font-medium">输入 / 输出</th>
                      <th className="px-3 py-2 text-right font-medium">费用</th>
                      <th className="px-3 py-2 text-right font-medium">耗时</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {detail.data.recent.map((r) => (
                      <tr key={r.id}>
                        <td className="px-3 py-2 whitespace-nowrap tabular-nums text-slate-600">
                          {formatDateTime(r.created_at)}
                        </td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          <Badge>{r.source_label}</Badge>
                          {r.project_name && (
                            <span className="ml-1.5 text-slate-500">{r.project_name}</span>
                          )}
                        </td>
                        <td className="px-3 py-2">
                          <span className="font-medium text-slate-900">{r.bot_name}</span>
                          <span className="block font-mono text-[11px] text-slate-500">
                            {r.harness_label} · {r.model}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right font-semibold whitespace-nowrap tabular-nums text-slate-900">
                          {formatTokenCount(r.total_tokens)}
                          {r.estimated && <span className="ml-1 font-normal text-slate-400">估</span>}
                        </td>
                        <td className="px-3 py-2 text-right font-mono whitespace-nowrap tabular-nums text-slate-600">
                          {r.input_tokens > 0 || r.output_tokens > 0
                            ? `${formatTokenCount(r.input_tokens)} / ${formatTokenCount(r.output_tokens)}`
                            : '—'}
                        </td>
                        <td className="px-3 py-2 text-right font-mono whitespace-nowrap tabular-nums text-slate-600">
                          {formatUsd(r.cost_usd)}
                        </td>
                        <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums text-slate-500">
                          {r.duration_ms != null ? formatDuration(r.duration_ms) : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}
