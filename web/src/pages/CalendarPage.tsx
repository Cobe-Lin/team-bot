/**
 * @fileoverview Team meeting calendar: mini month with event indicators,
 * upcoming agenda, bot-calendar filters, and day/week/month views with a live
 * current-time line and structured meeting detail modal.
 */
import {useEffect, useMemo, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {Link} from 'react-router';

import {useAuth} from '../auth';
import {Icon} from '../components/icons';
import {Badge, Button, Card, Loading, Modal, Notice, PageHeader} from '../components/ui';
import {useApi} from '../hooks';
import type {Meeting} from '../types';

/** Pixels per hour in the day/week time grid. */
const HOUR_H = 52;
const DAY_MINUTES = 24 * 60;
const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const WEEKDAY_INITIALS = ['一', '二', '三', '四', '五', '六', '日'];

/**
 * Harmonized translucent color accents per bot calendar.
 * Using low-opacity colored surfaces with high-contrast neutral text and a
 * 3px left accent stripe keeps event blocks crisp in both light and dark modes.
 */
const BOT_PALETTE = [
  {
    block: 'bg-blue-500/10 hover:bg-blue-500/16 border-blue-500/20 border-l-blue-500 text-slate-900',
    chip: 'bg-blue-500/10 hover:bg-blue-500/18 text-slate-800',
    dot: 'bg-blue-500',
  },
  {
    block: 'bg-emerald-500/10 hover:bg-emerald-500/16 border-emerald-500/20 border-l-emerald-500 text-slate-900',
    chip: 'bg-emerald-500/10 hover:bg-emerald-500/18 text-slate-800',
    dot: 'bg-emerald-500',
  },
  {
    block: 'bg-violet-500/10 hover:bg-violet-500/16 border-violet-500/20 border-l-violet-500 text-slate-900',
    chip: 'bg-violet-500/10 hover:bg-violet-500/18 text-slate-800',
    dot: 'bg-violet-500',
  },
  {
    block: 'bg-amber-500/12 hover:bg-amber-500/20 border-amber-500/25 border-l-amber-500 text-slate-900',
    chip: 'bg-amber-500/12 hover:bg-amber-500/20 text-slate-800',
    dot: 'bg-amber-500',
  },
  {
    block: 'bg-rose-500/10 hover:bg-rose-500/16 border-rose-500/20 border-l-rose-500 text-slate-900',
    chip: 'bg-rose-500/10 hover:bg-rose-500/18 text-slate-800',
    dot: 'bg-rose-500',
  },
  {
    block: 'bg-teal-500/10 hover:bg-teal-500/16 border-teal-500/20 border-l-teal-500 text-slate-900',
    chip: 'bg-teal-500/10 hover:bg-teal-500/18 text-slate-800',
    dot: 'bg-teal-500',
  },
  {
    block: 'bg-sky-500/10 hover:bg-sky-500/16 border-sky-500/20 border-l-sky-500 text-slate-900',
    chip: 'bg-sky-500/10 hover:bg-sky-500/18 text-slate-800',
    dot: 'bg-sky-500',
  },
  {
    block: 'bg-orange-500/10 hover:bg-orange-500/16 border-orange-500/20 border-l-orange-500 text-slate-900',
    chip: 'bg-orange-500/10 hover:bg-orange-500/18 text-slate-800',
    dot: 'bg-orange-500',
  },
];

function botColor(botId: number) {
  return BOT_PALETTE[Math.abs(botId) % BOT_PALETTE.length];
}

/** Monday 00:00 of the week containing `date`. */
function startOfWeek(date: Date): Date {
  const day = new Date(date);
  day.setHours(0, 0, 0, 0);
  const shift = (day.getDay() + 6) % 7; // Monday = 0
  day.setDate(day.getDate() - shift);
  return day;
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
  );
}

function isWeekend(day: Date): boolean {
  const w = day.getDay();
  return w === 0 || w === 6;
}

function hm(date: Date): string {
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}

function fmtRange(start: Date, end: Date): string {
  return sameDay(start, end) ? `${hm(start)} – ${hm(end)}` : `${hm(start)} – 次日 ${hm(end)}`;
}

function fmtDay(iso: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function topicFromNote(note: string): string {
  const m = /(?:日程主题|会议主题|主题)\s*[：:]\s*([^\n。；;（(]+)/.exec(note);
  return m ? m[1].trim() : '';
}

function titleOf(m: Meeting): string {
  return m.topic || topicFromNote(m.note) || m.meeting_no || `${m.platform_label}会议`;
}

/** The meetings that overlap one day, sorted by start. */
function eventsOnDay(meetings: Meeting[], day: Date): Meeting[] {
  const from = day.getTime();
  const to = from + 86_400_000;
  return meetings
    .filter((m) => {
      const start = new Date(m.starts_at).getTime();
      const end = new Date(m.ends_at).getTime();
      return end > from && start < to;
    })
    .sort((a, b) => a.starts_at.localeCompare(b.starts_at));
}

function statusBadge(m: Meeting) {
  switch (m.status) {
    case 'pending':
      return <Badge tone="amber">等待会议结束</Badge>;
    case 'done':
      return <Badge tone="emerald">纪要已送达</Badge>;
    case 'failed':
      return <Badge tone="red">未拉取成功</Badge>;
    case 'unsupported':
      return <Badge>暂不支持</Badge>;
    case 'cancelled':
      return <Badge>已取消</Badge>;
  }
}

/** The calendar page: mini month, upcoming list, bot-calendar rail and day/week/month views. */
export function CalendarPage() {
  const {user} = useAuth();
  const meetings = useApi<Meeting[]>('/api/meetings');
  const [view, setView] = useState<'day' | 'week' | 'month'>('week');
  const [anchor, setAnchor] = useState(() => new Date());
  const [selected, setSelected] = useState<Meeting | null>(null);
  const [hiddenBots, setHiddenBots] = useState<ReadonlySet<number>>(new Set());
  const [query, setQuery] = useState('');
  const weekStart = useMemo(() => startOfWeek(anchor), [anchor]);
  const monthStart = useMemo(() => new Date(anchor.getFullYear(), anchor.getMonth(), 1), [anchor]);

  const bots = useMemo(() => {
    const map = new Map<number, {id: number; name: string; count: number; mine: boolean}>();
    for (const m of meetings.data ?? []) {
      const entry = map.get(m.bot_id) ?? {
        id: m.bot_id,
        name: m.bot_name,
        count: 0,
        mine: m.owner_id === user?.id,
      };
      entry.count += 1;
      map.set(m.bot_id, entry);
    }
    return [...map.values()].sort((a, b) => a.name.localeCompare(b.name, 'zh'));
  }, [meetings.data, user]);

  const shown = useMemo(
    () => (meetings.data ?? []).filter((m) => !hiddenBots.has(m.bot_id)),
    [meetings.data, hiddenBots],
  );

  /** Set of `YYYY-M-D` keys that have at least one visible meeting (for mini-month dots). */
  const busyDayKeys = useMemo(() => {
    const keys = new Set<string>();
    for (const m of shown) {
      const start = new Date(m.starts_at);
      const end = new Date(m.ends_at);
      const cur = new Date(start.getFullYear(), start.getMonth(), start.getDate());
      const limit = new Date(end.getFullYear(), end.getMonth(), end.getDate());
      // Guard against malformed multi-month spans.
      for (let guard = 0; guard < 14 && cur <= limit; guard++) {
        keys.add(dayKey(cur));
        cur.setDate(cur.getDate() + 1);
      }
    }
    return keys;
  }, [shown]);

  /** Next upcoming pending meetings from the visible calendars. */
  const upcoming = useMemo(() => {
    const nowMs = Date.now();
    return shown
      .filter((m) => m.status === 'pending' && new Date(m.ends_at).getTime() >= nowMs)
      .sort((a, b) => a.starts_at.localeCompare(b.starts_at))
      .slice(0, 3);
  }, [shown]);

  const toggleBot = (id: number) =>
    setHiddenBots((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const shift = (step: number) => {
    if (view === 'week') setAnchor(new Date(anchor.getTime() + step * 7 * 86_400_000));
    else if (view === 'month') setAnchor(new Date(anchor.getFullYear(), anchor.getMonth() + step, 1));
    else setAnchor(new Date(anchor.getTime() + step * 86_400_000));
  };

  const prevLabel = view === 'week' ? '上一周' : view === 'month' ? '上个月' : '前一天';
  const nextLabel = view === 'week' ? '下一周' : view === 'month' ? '下个月' : '后一天';
  const weekEnd = new Date(weekStart.getTime() + 6 * 86_400_000);
  const dayStart = useMemo(() => {
    const d = new Date(anchor);
    d.setHours(0, 0, 0, 0);
    return d;
  }, [anchor]);

  const weekDays = useMemo(
    () => Array.from({length: 7}, (_, i) => new Date(weekStart.getTime() + i * 86_400_000)),
    [weekStart],
  );

  const visibleRangeCount = useMemo(() => {
    const startMs =
      view === 'week'
        ? weekStart.getTime()
        : view === 'month'
          ? monthStart.getTime()
          : dayStart.getTime();
    const endMs =
      view === 'week'
        ? weekStart.getTime() + 7 * 86_400_000
        : view === 'month'
          ? new Date(monthStart.getFullYear(), monthStart.getMonth() + 1, 1).getTime()
          : dayStart.getTime() + 86_400_000;
    return shown.filter((m) => {
      const s = new Date(m.starts_at).getTime();
      const e = new Date(m.ends_at).getTime();
      return e > startMs && s < endMs;
    }).length;
  }, [shown, view, weekStart, monthStart, dayStart]);

  const rangeLabel =
    view === 'month'
      ? `${monthStart.getFullYear()} 年 ${monthStart.getMonth() + 1} 月`
      : view === 'day'
        ? `${dayStart.getFullYear()} 年 ${dayStart.getMonth() + 1} 月 ${dayStart.getDate()} 日 · ${WEEKDAYS[(dayStart.getDay() + 6) % 7]}`
        : weekStart.getMonth() === weekEnd.getMonth()
          ? `${weekStart.getFullYear()} 年 ${weekStart.getMonth() + 1} 月 ${weekStart.getDate()} – ${weekEnd.getDate()} 日`
          : `${weekStart.getMonth() + 1} 月 ${weekStart.getDate()} 日 – ${weekEnd.getMonth() + 1} 月 ${weekEnd.getDate()} 日`;

  if (meetings.data === undefined && !meetings.error) return <Loading />;

  return (
    <section>
      <PageHeader
        title="日历"
        subtitle="在聊天里发给 bot 一个会议链接即可登记；勾选左侧 Bot 日历即可按颜色筛选。"
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={meetings.reload} title="刷新会议列表" aria-label="刷新日历">
              <Icon name="refresh" size={15} />
              <span className="hidden sm:inline">刷新</span>
            </Button>
            <Link
              to="/chats"
              className="inline-flex h-8 items-center gap-1.5 rounded-full bg-slate-900 px-3.5 text-sm font-medium text-white transition hover:bg-slate-700"
            >
              <Icon name="chat" size={14} />
              去聊天登记
            </Link>
          </div>
        }
      />
      <Notice tone="error">{meetings.error}</Notice>

      <div className="grid items-start gap-4 lg:grid-cols-[16rem_1fr]">
        {/* Left rail: mini calendar, upcoming agenda & bot filter */}
        <aside className="space-y-3.5">
          <MiniMonth
            anchor={anchor}
            view={view}
            busyDays={busyDayKeys}
            onPick={(day) => setAnchor(day)}
          />
          {upcoming.length > 0 && (
            <UpcomingCard
              meetings={upcoming}
              onSelect={setSelected}
            />
          )}
          <Card className="p-3.5">
            <BotCalendars
              bots={bots}
              hidden={hiddenBots}
              query={query}
              onQuery={setQuery}
              onToggle={toggleBot}
              onShowAll={() => setHiddenBots(new Set())}
            />
          </Card>
        </aside>

        {/* Main calendar card */}
        <Card className="overflow-hidden p-3.5 sm:p-4">
          <div className="mb-3.5 flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center rounded-full border border-slate-200 bg-white p-0.5">
              <button
                type="button"
                onClick={() => shift(-1)}
                aria-label={prevLabel}
                title={prevLabel}
                className="flex size-7 cursor-pointer items-center justify-center rounded-full text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
              >
                <Icon name="chevronLeft" size={15} />
              </button>
              <button
                type="button"
                onClick={() => setAnchor(new Date())}
                className="cursor-pointer rounded-full px-2.5 py-1 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-900"
              >
                今天
              </button>
              <button
                type="button"
                onClick={() => shift(1)}
                aria-label={nextLabel}
                title={nextLabel}
                className="flex size-7 cursor-pointer items-center justify-center rounded-full text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900"
              >
                <Icon name="chevron" size={15} />
              </button>
            </div>

            <div className="ml-1 flex min-w-0 items-center gap-2">
              <h2 className="truncate text-base font-semibold tracking-tight tabular-nums text-slate-900">
                {rangeLabel}
              </h2>
              {visibleRangeCount > 0 && (
                <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium tabular-nums text-slate-600">
                  {visibleRangeCount} 场
                </span>
              )}
            </div>

            <div
              className="ml-auto inline-flex rounded-full bg-slate-100 p-0.5 text-sm"
              role="group"
              aria-label="视图"
            >
              {(['day', 'week', 'month'] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  aria-pressed={view === mode}
                  onClick={() => setView(mode)}
                  className={`cursor-pointer rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                    view === mode
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {mode === 'day' ? '日' : mode === 'week' ? '周' : '月'}
                </button>
              ))}
            </div>
          </div>

          {view === 'week' ? (
            <TimeGrid meetings={shown} days={weekDays} onSelect={setSelected} />
          ) : view === 'month' ? (
            <MonthGrid
              meetings={shown}
              monthStart={monthStart}
              onSelect={setSelected}
              onPickDay={(day) => {
                setAnchor(day);
                setView('day');
              }}
            />
          ) : (
            <TimeGrid meetings={shown} days={[dayStart]} onSelect={setSelected} />
          )}
        </Card>
      </div>

      {selected && (
        <MeetingDialog
          meeting={selected}
          onClose={() => setSelected(null)}
          onChanged={(updated) => {
            setSelected(updated);
            meetings.reload();
          }}
        />
      )}
    </section>
  );
}

/** Compact month navigator with dot indicators on days that have meetings. */
function MiniMonth({
  anchor,
  view,
  busyDays,
  onPick,
}: {
  anchor: Date;
  view: 'day' | 'week' | 'month';
  busyDays: ReadonlySet<string>;
  onPick(day: Date): void;
}) {
  const [month, setMonth] = useState(() => new Date(anchor.getFullYear(), anchor.getMonth(), 1));
  useEffect(() => {
    setMonth(new Date(anchor.getFullYear(), anchor.getMonth(), 1));
  }, [anchor]);

  const firstCell = startOfWeek(month);
  const cells = Array.from({length: 42}, (_, i) => new Date(firstCell.getTime() + i * 86_400_000));
  const weekOfAnchor = startOfWeek(anchor);
  const weekEnd = new Date(weekOfAnchor.getTime() + 7 * 86_400_000);
  const today = new Date();

  return (
    <Card className="p-3.5">
      <div className="mb-2.5 flex items-center justify-between">
        <span className="text-sm font-semibold tabular-nums text-slate-900">
          {month.getFullYear()} 年 {month.getMonth() + 1} 月
        </span>
        <span className="flex items-center gap-0.5">
          <button
            type="button"
            onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}
            aria-label="上个月"
            className="flex size-6 cursor-pointer items-center justify-center rounded-full text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
          >
            <Icon name="chevronLeft" size={14} />
          </button>
          <button
            type="button"
            onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}
            aria-label="下个月"
            className="flex size-6 cursor-pointer items-center justify-center rounded-full text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
          >
            <Icon name="chevron" size={14} />
          </button>
        </span>
      </div>
      <div className="mb-1 grid grid-cols-7 text-center text-[11px] font-medium text-slate-400">
        {WEEKDAY_INITIALS.map((name) => (
          <span key={name} className="py-0.5">
            {name}
          </span>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-y-0.5 text-center text-xs">
        {cells.map((day, idx) => {
          const inMonth = day.getMonth() === month.getMonth();
          const isToday = sameDay(day, today);
          const isSelected = sameDay(day, anchor);
          const inWeek = view === 'week' && day >= weekOfAnchor && day < weekEnd;
          const hasEvents = busyDays.has(dayKey(day));
          const col = idx % 7;
          const bandClass = inWeek
            ? `bg-slate-100 ${col === 0 ? 'rounded-l-full' : ''} ${col === 6 ? 'rounded-r-full' : ''}`
            : '';

          return (
            <div key={day.getTime()} className={`flex justify-center py-0.5 ${bandClass}`}>
              <button
                type="button"
                onClick={() => onPick(new Date(day.getFullYear(), day.getMonth(), day.getDate()))}
                aria-label={`跳到 ${day.getMonth() + 1}月${day.getDate()}日`}
                className={`relative flex size-7 cursor-pointer items-center justify-center rounded-full tabular-nums transition-colors ${
                  isToday
                    ? 'bg-slate-900 font-semibold text-white'
                    : isSelected && view === 'day'
                      ? 'bg-slate-200 font-semibold text-slate-900'
                      : inMonth
                        ? 'text-slate-700 hover:bg-slate-200/70'
                        : 'text-slate-300 hover:bg-slate-100'
                }`}
              >
                <span className="leading-none">{day.getDate()}</span>
                {hasEvents && (
                  <span
                    aria-hidden
                    className={`absolute bottom-[3px] size-1 rounded-full ${isToday ? 'bg-white/80' : 'bg-slate-500'}`}
                  />
                )}
              </button>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/** Compact upcoming meetings list in the left rail. */
function UpcomingCard({
  meetings,
  onSelect,
}: {
  meetings: Meeting[];
  onSelect(m: Meeting): void;
}) {
  const today = new Date();
  return (
    <Card className="p-3.5">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-700">即将开始</span>
        <span className="text-[11px] tabular-nums text-slate-400">{meetings.length} 场待拉取</span>
      </div>
      <ul className="space-y-1.5">
        {meetings.map((m) => {
          const color = botColor(m.bot_id);
          const start = new Date(m.starts_at);
          const timeText = sameDay(start, today)
            ? `当日 ${hm(start)}`
            : `${start.getMonth() + 1}/${start.getDate()} ${hm(start)}`;
          return (
            <li key={m.id}>
              <button
                type="button"
                onClick={() => onSelect(m)}
                className="flex w-full cursor-pointer items-start gap-2 rounded-xl px-2 py-1.5 text-left transition-colors hover:bg-slate-50"
              >
                <span className={`mt-1.5 size-2 shrink-0 rounded-full ${color.dot}`} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-slate-900">{titleOf(m)}</span>
                  <span className="block truncate text-[11px] tabular-nums text-slate-500">
                    {timeText} · {m.bot_name}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

/** Searchable checklist of bot calendars with color markers. */
function BotCalendars({
  bots,
  hidden,
  query,
  onQuery,
  onToggle,
  onShowAll,
}: {
  bots: {id: number; name: string; count: number; mine: boolean}[];
  hidden: ReadonlySet<number>;
  query: string;
  onQuery(query: string): void;
  onToggle(id: number): void;
  onShowAll(): void;
}) {
  const visible = bots.filter((b) => b.name.toLowerCase().includes(query.trim().toLowerCase()));
  const mine = visible.filter((b) => b.mine);
  const shared = visible.filter((b) => !b.mine);

  const item = (bot: {id: number; name: string; count: number}) => {
    const color = botColor(bot.id);
    const checked = !hidden.has(bot.id);
    return (
      <li key={bot.id}>
        <label className="flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm transition-colors hover:bg-slate-50">
          <input
            type="checkbox"
            checked={checked}
            onChange={() => onToggle(bot.id)}
            aria-label={bot.name}
            className="size-3.5 cursor-pointer accent-slate-900"
          />
          <span className={`size-2.5 shrink-0 rounded-full ${color.dot} ${checked ? '' : 'opacity-35'}`} aria-hidden />
          <span className={`min-w-0 flex-1 truncate text-xs font-medium ${checked ? 'text-slate-800' : 'text-slate-400 line-through'}`}>
            {bot.name}
          </span>
          <span className="shrink-0 rounded-full bg-slate-100 px-1.5 py-0.5 text-[11px] tabular-nums text-slate-500">
            {bot.count}
          </span>
        </label>
      </li>
    );
  };

  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-700">Bot 日历</span>
        {hidden.size > 0 && (
          <button
            type="button"
            onClick={onShowAll}
            className="cursor-pointer text-[11px] font-medium text-slate-500 hover:text-slate-900"
          >
            全部显示
          </button>
        )}
      </div>
      <form onSubmit={(e: FormEvent) => e.preventDefault()} className="relative mb-2.5">
        <Icon name="search" size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-slate-400" />
        <input
          type="search"
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder="搜索 Bot"
          aria-label="搜索 Bot"
          className="w-full rounded-full border border-slate-200 bg-slate-50 py-1.5 pr-3 pl-8 text-xs text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-slate-400 focus:bg-white"
        />
      </form>
      {bots.length === 0 ? (
        <div className="rounded-xl bg-slate-50 px-3 py-3 text-center">
          <p className="text-xs font-medium text-slate-600">还没有登记过会议的 Bot</p>
          <p className="mt-1 text-[11px] text-slate-400">在聊天里发送飞书会议链接后会自动出现在这里</p>
        </div>
      ) : (
        <>
          {mine.length > 0 && (
            <>
              <p className="px-2 pt-1 pb-1 text-[11px] font-medium text-slate-400">我登记过的</p>
              <ul className="mb-2 space-y-0.5">{mine.map(item)}</ul>
            </>
          )}
          {shared.length > 0 && (
            <>
              <p className="px-2 pt-1 pb-1 text-[11px] font-medium text-slate-400">共享会话里的</p>
              <ul className="space-y-0.5">{shared.map(item)}</ul>
            </>
          )}
          {visible.length === 0 && <p className="px-2 py-2 text-xs text-slate-500">没有匹配的 Bot</p>}
        </>
      )}
    </div>
  );
}

/** One meeting placed on a day column, with its overlap lane worked out. */
interface Placed {
  meeting: Meeting;
  start: number; // minutes since midnight, clamped to the day
  end: number;
  lane: number;
  lanes: number;
}

/** Buckets the meetings onto each day column and packs overlaps into lanes. */
function placeDays(meetings: Meeting[], days: Date[]): Placed[][] {
  const placed: Placed[][] = days.map(() => []);
  days.forEach((day, i) => {
    for (const meeting of eventsOnDay(meetings, day)) {
      const start = new Date(meeting.starts_at);
      const end = new Date(meeting.ends_at);
      const dayStart = day.getTime();
      placed[i].push({
        meeting,
        start: (Math.max(start.getTime(), dayStart) - dayStart) / 60_000,
        end: (Math.min(end.getTime(), dayStart + DAY_MINUTES * 60_000) - dayStart) / 60_000,
        lane: 0,
        lanes: 1,
      });
    }
  });
  for (const list of placed) {
    list.sort((a, b) => a.start - b.start || b.end - a.end);
    let cluster: Placed[] = [];
    let clusterEnd = -1;
    const flushCluster = () => {
      if (cluster.length === 0) return;
      const laneEnds: number[] = [];
      for (const item of cluster) {
        item.lane = laneEnds.findIndex((end) => end <= item.start);
        if (item.lane === -1) {
          laneEnds.push(item.end);
          item.lane = laneEnds.length - 1;
        } else {
          laneEnds[item.lane] = item.end;
        }
      }
      for (const item of cluster) item.lanes = Math.max(laneEnds.length, 1);
      cluster = [];
      clusterEnd = -1;
    };
    for (const item of list) {
      if (cluster.length > 0 && item.start >= clusterEnd) flushCluster();
      cluster.push(item);
      clusterEnd = Math.max(clusterEnd, item.end);
    }
    flushCluster();
  }
  return placed;
}

/** Status chrome shared by every event block: done softens, cancelled/unsupported dash. */
function blockTone(m: Meeting): string {
  if (m.status === 'done') return 'opacity-65';
  if (m.status === 'cancelled' || m.status === 'unsupported') return 'border-dashed opacity-70';
  return '';
}

/** Time-proportional grid for week (7 columns) and day (1 column) views. */
function TimeGrid({
  meetings,
  days,
  onSelect,
}: {
  meetings: Meeting[];
  days: Date[];
  onSelect(meeting: Meeting): void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const placed = useMemo(() => placeDays(meetings, days), [meetings, days]);
  const [now, setNow] = useState(() => new Date());
  const columns = `3.25rem repeat(${days.length}, minmax(0, 1fr))`;

  // Keep the live current-time line synced every minute.
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(id);
  }, []);

  // Scroll to the earliest event (or 08:00) with top breathing room so the hour label isn't clipped.
  useEffect(() => {
    const first = placed.flat().reduce((min, item) => Math.min(min, item.start), DAY_MINUTES);
    const hour = Math.max(Math.floor(first / 60) - 1, 0);
    if (scroller.current) scroller.current.scrollTop = Math.max(0, Math.min(hour, 8) * HOUR_H - 16);
  }, [days, placed]);

  const nowMinutes = now.getHours() * 60 + now.getMinutes();
  const tzOffsetLabel = useMemo(() => {
    const mins = -now.getTimezoneOffset();
    const sign = mins >= 0 ? '+' : '-';
    const h = Math.floor(Math.abs(mins) / 60);
    const m = Math.abs(mins) % 60;
    return `GMT${sign}${h}${m ? `:${String(m).padStart(2, '0')}` : ''}`;
  }, [now]);

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      <div ref={scroller} className="max-h-[68vh] min-h-[460px] overflow-auto">
        <div className={days.length > 1 ? 'min-w-[680px]' : ''}>
          {/* Sticky weekday + date header */}
          <div
            className="sticky top-0 z-20 grid border-b border-slate-200 bg-white/95 backdrop-blur"
            style={{gridTemplateColumns: columns}}
          >
            <div className="flex items-end justify-end pr-2 pb-2 text-[10px] font-medium tabular-nums text-slate-400">
              {tzOffsetLabel}
            </div>
            {days.map((day) => {
              const isToday = sameDay(day, now);
              const weekend = isWeekend(day);
              return (
                <div
                  key={day.getTime()}
                  className={`flex flex-col items-center justify-center border-l border-slate-100 py-2 ${
                    weekend && !isToday ? 'bg-slate-50/40' : ''
                  }`}
                >
                  <span
                    className={`text-[11px] font-medium ${
                      isToday ? 'text-slate-900' : weekend ? 'text-slate-400' : 'text-slate-500'
                    }`}
                  >
                    {WEEKDAYS[(day.getDay() + 6) % 7]}
                  </span>
                  <span
                    className={`mt-1 flex size-7 items-center justify-center rounded-full text-sm font-semibold tabular-nums ${
                      isToday ? 'bg-slate-900 text-white' : 'text-slate-800'
                    }`}
                  >
                    {day.getDate()}
                  </span>
                </div>
              );
            })}
          </div>

          {/* Hourly grid + positioned meeting blocks */}
          <div className="relative grid" style={{gridTemplateColumns: columns}}>
            <div aria-hidden className="bg-white">
              {Array.from({length: 24}, (_, hour) => (
                <div key={hour} className="relative" style={{height: HOUR_H}}>
                  <span className="absolute -top-2 right-2 text-[11px] tabular-nums text-slate-400">
                    {hour > 0 ? `${String(hour).padStart(2, '0')}:00` : ''}
                  </span>
                </div>
              ))}
            </div>

            {placed.map((items, i) => {
              const isToday = sameDay(days[i], now);
              const weekend = isWeekend(days[i]);
              return (
                <div
                  key={days[i].getTime()}
                  className={`relative border-l border-slate-100 ${
                    isToday ? 'bg-slate-50/70' : weekend ? 'bg-slate-50/35' : ''
                  }`}
                  style={{height: 24 * HOUR_H}}
                >
                  {Array.from({length: 24}, (_, hour) => (
                    <div key={hour} className="relative border-t border-slate-100" style={{height: HOUR_H}}>
                      <div className="pointer-events-none absolute inset-x-0 top-1/2 border-t border-dashed border-slate-100/75" />
                    </div>
                  ))}

                  {/* Live current-time indicator */}
                  {isToday && (
                    <div
                      aria-hidden
                      className="pointer-events-none absolute inset-x-0 z-10 flex items-center"
                      style={{top: (nowMinutes / 60) * HOUR_H}}
                    >
                      <span className="-ml-1 size-2 shrink-0 rounded-full bg-red-500" />
                      <span className="h-[1.5px] flex-1 bg-red-500/80" />
                    </div>
                  )}

                  {items.map((item) => {
                    const color = botColor(item.meeting.bot_id);
                    const durationMin = item.end - item.start;
                    const heightPx = Math.max((durationMin / 60) * HOUR_H - 3, 24);
                    const showMetaLine = heightPx >= 42;
                    const startDate = new Date(item.meeting.starts_at);
                    const endDate = new Date(item.meeting.ends_at);
                    const narrow = item.lanes > 1 && days.length > 1;
                    return (
                      <button
                        key={item.meeting.id}
                        type="button"
                        onClick={() => onSelect(item.meeting)}
                        className={`absolute z-[1] flex cursor-pointer flex-col justify-start overflow-hidden rounded-lg border border-l-[3px] px-1.5 py-1 text-left text-xs leading-tight transition hover:z-10 hover:shadow-sm ${color.block} ${blockTone(item.meeting)} ${
                          item.meeting.status === 'failed' ? 'ring-1 ring-red-400' : ''
                        }`}
                        style={{
                          top: (item.start / 60) * HOUR_H + 1,
                          height: heightPx,
                          width: `calc(${100 / item.lanes}% - 4px)`,
                          left: `calc(${(100 / item.lanes) * item.lane}% + 2px)`,
                        }}
                        title={`${titleOf(item.meeting)} · ${fmtRange(startDate, endDate)} · ${item.meeting.bot_name}`}
                        aria-label={`${titleOf(item.meeting)} ${item.meeting.platform_label} ${fmtRange(startDate, endDate)}`}
                      >
                        <span className={`w-full font-semibold ${narrow && heightPx >= 64 ? 'line-clamp-2' : 'truncate'}`}>
                          {item.meeting.status === 'done' ? '✓ ' : ''}
                          {titleOf(item.meeting)}
                        </span>
                        {showMetaLine && (
                          <span className="mt-0.5 w-full truncate text-[11px] tabular-nums text-slate-600">
                            {narrow ? hm(startDate) : fmtRange(startDate, endDate)}
                            {!narrow && item.meeting.topic && days.length > 1 ? ` · ${item.meeting.bot_name}` : ''}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}

/** Month grid of 42 day cells with event chips and click-through to day view. */
function MonthGrid({
  meetings,
  monthStart,
  onSelect,
  onPickDay,
}: {
  meetings: Meeting[];
  monthStart: Date;
  onSelect(meeting: Meeting): void;
  onPickDay(day: Date): void;
}) {
  const firstCell = startOfWeek(monthStart);
  const cells = Array.from({length: 42}, (_, i) => new Date(firstCell.getTime() + i * 86_400_000));
  const today = new Date();
  const maxChips = 3;

  return (
    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <div className="min-w-[640px]">
        <div className="grid grid-cols-7 border-b border-slate-200 bg-slate-50/70">
          {WEEKDAYS.map((name, idx) => (
            <div
              key={name}
              className={`py-2 text-center text-xs font-medium ${idx >= 5 ? 'text-slate-400' : 'text-slate-500'}`}
            >
              <span className="hidden sm:inline">{name}</span>
              <span className="sm:hidden">{WEEKDAY_INITIALS[idx]}</span>
            </div>
          ))}
        </div>
        <div className="grid grid-cols-7">
          {cells.map((day, idx) => {
            const events = eventsOnDay(meetings, day);
            const inMonth = day.getMonth() === monthStart.getMonth();
            const isToday = sameDay(day, today);
            const weekend = isWeekend(day);
            const isFirstCol = idx % 7 === 0;
            const isLastRow = idx >= 35;

            return (
              <div
                key={day.getTime()}
                className={`min-h-24 p-1.5 sm:min-h-28 ${isFirstCol ? '' : 'border-l border-slate-100'} ${
                  isLastRow ? '' : 'border-b border-slate-100'
                } ${!inMonth ? 'bg-slate-50/75' : weekend ? 'bg-slate-50/35' : ''}`}
              >
                <div className="mb-1 flex items-center justify-between">
                  <button
                    type="button"
                    onClick={() => onPickDay(day)}
                    className={`flex size-6 cursor-pointer items-center justify-center rounded-full text-xs tabular-nums transition-colors ${
                      isToday
                        ? 'bg-slate-900 font-semibold text-white'
                        : inMonth
                          ? 'font-medium text-slate-700 hover:bg-slate-200/70'
                          : 'text-slate-400 hover:bg-slate-200/60'
                    }`}
                    aria-label={`查看 ${day.getMonth() + 1}月${day.getDate()}日 那一天`}
                  >
                    {day.getDate()}
                  </button>
                  {events.length > 0 && (
                    <span className="text-[10px] tabular-nums text-slate-400">{events.length}</span>
                  )}
                </div>
                <ul className="space-y-1">
                  {events.slice(0, maxChips).map((meeting) => {
                    const color = botColor(meeting.bot_id);
                    return (
                      <li key={meeting.id}>
                        <button
                          type="button"
                          onClick={() => onSelect(meeting)}
                          title={`${meeting.bot_name} · ${fmtRange(
                            new Date(meeting.starts_at),
                            new Date(meeting.ends_at),
                          )}`}
                          className={`flex w-full cursor-pointer items-center gap-1.5 truncate rounded-md px-1.5 py-0.5 text-left text-[11px] leading-snug transition ${color.chip} ${blockTone(meeting)}`}
                          aria-label={`${titleOf(meeting)} ${meeting.platform_label} ${fmtRange(
                            new Date(meeting.starts_at),
                            new Date(meeting.ends_at),
                          )}`}
                        >
                          <span className={`size-1.5 shrink-0 rounded-full ${color.dot}`} aria-hidden />
                          <span className="truncate tabular-nums">
                            {meeting.status === 'done' ? '✓ ' : ''}
                            {hm(new Date(meeting.starts_at))} {titleOf(meeting)}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                  {events.length > maxChips && (
                    <li>
                      <button
                        type="button"
                        onClick={() => onPickDay(day)}
                        className="cursor-pointer px-1.5 text-[11px] font-medium text-slate-500 hover:text-slate-900"
                      >
                        还有 {events.length - maxChips} 个…
                      </button>
                    </li>
                  )}
                </ul>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** Structured meeting details and owner actions dialog. */
function MeetingDialog({
  meeting,
  onClose,
  onChanged,
}: {
  meeting: Meeting;
  onClose(): void;
  onChanged(meeting: Meeting | null): void;
}) {
  const {authed} = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editingTopic, setEditingTopic] = useState(false);
  const [topicDraft, setTopicDraft] = useState(meeting.topic || topicFromNote(meeting.note));
  const displayTitle = meeting.topic || topicFromNote(meeting.note);
  const label = displayTitle || meeting.invite_url;
  const color = botColor(meeting.bot_id);

  useEffect(() => {
    setEditingTopic(false);
    setTopicDraft(meeting.topic || topicFromNote(meeting.note));
  }, [meeting.id, meeting.topic, meeting.note]);

  const act = async (fn: () => Promise<Meeting | null>) => {
    setError(null);
    setBusy(true);
    try {
      onChanged(await fn());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveTopic = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      const updated = await authed<Meeting>(`/api/meetings/${meeting.id}`, {
        method: 'PATCH',
        body: {topic: topicDraft.trim()},
      });
      setEditingTopic(false);
      return updated;
    });
  };

  const remove = () => {
    if (!confirm(`删除会议「${label}」的登记记录？`)) return;
    void act(async () => {
      await authed(`/api/meetings/${meeting.id}`, {method: 'DELETE'});
      onClose();
      return null;
    });
  };

  return (
    <Modal open title={displayTitle || `${meeting.platform_label}会议`} onClose={onClose}>
      <Notice tone="error">{error}</Notice>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Badge>{meeting.platform_label}</Badge>
        {statusBadge(meeting)}
        <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
          <span className={`size-2 rounded-full ${color.dot}`} aria-hidden />
          {meeting.bot_name}
        </span>
        {meeting.can_manage && !editingTopic && (
          <button
            type="button"
            aria-label="编辑会议主题"
            onClick={() => {
              setTopicDraft(meeting.topic || topicFromNote(meeting.note));
              setEditingTopic(true);
            }}
            className="ml-auto inline-flex cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-xs text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
          >
            <Icon name="edit" size={12} />
            改主题
          </button>
        )}
      </div>

      {editingTopic && (
        <form onSubmit={saveTopic} className="mb-3 flex items-center gap-1.5">
          <input
            type="text"
            value={topicDraft}
            onChange={(e) => setTopicDraft(e.target.value)}
            placeholder="输入会议主题"
            aria-label="会议主题"
            autoFocus
            className="min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 outline-none focus:border-slate-500"
          />
          <Button size="sm" variant="primary" type="submit" disabled={busy}>
            保存
          </Button>
          <Button size="sm" type="button" disabled={busy} onClick={() => setEditingTopic(false)}>
            取消
          </Button>
        </form>
      )}

      {meeting.last_error && (
        <div className="mb-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          {meeting.last_error}
        </div>
      )}

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2.5 rounded-2xl bg-slate-50 p-4 text-sm [&>dt]:flex [&>dt]:items-center [&>dt]:gap-1.5 [&>dt]:whitespace-nowrap [&>dt]:text-xs [&>dt]:font-medium [&>dt]:text-slate-500">
        <dt>
          <Icon name="clock" size={14} className="text-slate-400" />
          时间
        </dt>
        <dd className="tabular-nums text-slate-800">
          预计 {fmtDay(meeting.starts_at)} ~ {fmtDay(meeting.ends_at)}
          {meeting.ended_at ? ` · 实际 ${fmtDay(meeting.started_at)} ~ ${fmtDay(meeting.ended_at)}` : ''}
        </dd>

        <dt>
          <Icon name="bot" size={14} className="text-slate-400" />
          Bot
        </dt>
        <dd className="text-slate-800">{meeting.bot_name}</dd>

        <dt>
          <Icon name="users" size={14} className="text-slate-400" />
          登记人
        </dt>
        <dd className="text-slate-800">{meeting.owner_name}</dd>

        <dt>
          <Icon name="chat" size={14} className="text-slate-400" />
          纪要发到
        </dt>
        <dd>
          <Link
            to={`/chats/${meeting.chat_id}`}
            className="font-medium text-slate-900 underline decoration-slate-300 underline-offset-2 hover:decoration-slate-900"
          >
            {meeting.chat_kind === 'group' ? `群聊「${meeting.chat_title}」` : `与 ${meeting.bot_name} 的私聊`}
          </Link>
        </dd>

        {meeting.meeting_no && (
          <>
            <dt>
              <Icon name="video" size={14} className="text-slate-400" />
              会议号
            </dt>
            <dd className="font-mono text-xs text-slate-700">{meeting.meeting_no}</dd>
          </>
        )}

        {meeting.note && (
          <>
            <dt>
              <Icon name="file" size={14} className="text-slate-400" />
              关注
            </dt>
            <dd className="text-slate-800">{meeting.note}</dd>
          </>
        )}

        <dt>
          <Icon name="link" size={14} className="text-slate-400" />
          链接
        </dt>
        <dd className="min-w-0">
          <a
            href={meeting.invite_url}
            target="_blank"
            rel="noreferrer"
            className="break-all text-xs text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-900 hover:decoration-slate-900"
          >
            {meeting.invite_url}
          </a>
        </dd>
      </dl>

      {meeting.can_manage && meeting.platform === 'feishu' && meeting.status !== 'done' && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3.5">
          <Button variant="danger" size="sm" disabled={busy} onClick={remove}>
            删除
          </Button>
          <div className="flex flex-wrap gap-2">
            {meeting.status === 'pending' && (
              <>
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    act(() =>
                      authed(`/api/meetings/${meeting.id}`, {method: 'PATCH', body: {cancelled: true}}),
                    )
                  }
                >
                  取消登记
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  onClick={() => act(() => authed(`/api/meetings/${meeting.id}/check`, {method: 'POST'}))}
                >
                  立即检查
                </Button>
              </>
            )}
            {(meeting.status === 'failed' || meeting.status === 'cancelled') && (
              <Button
                size="sm"
                variant="primary"
                disabled={busy}
                onClick={() =>
                  act(() => authed(`/api/meetings/${meeting.id}`, {method: 'PATCH', body: {retry: true}}))
                }
              >
                重试拉取
              </Button>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}
