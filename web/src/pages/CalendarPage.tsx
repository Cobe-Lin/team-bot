/**
 * @fileoverview A Feishu-style calendar of the meetings the user has
 * registered with their bots. The left rail picks which bot calendars show
 * (each bot gets its own color, like subscribing to a colleague's calendar);
 * the main area is a week grid, a month grid or a one-day busy timeline.
 * Clicking a meeting shows its details and the owner's actions.
 */
import {useEffect, useMemo, useRef, useState} from 'react';
import type {FormEvent} from 'react';
import {Link} from 'react-router';

import {Icon} from '../components/icons';
import {Badge, Button, Card, Loading, Modal, Notice, PageHeader} from '../components/ui';
import {useAuth} from '../auth';
import {useApi} from '../hooks';
import type {Meeting} from '../types';

/** Pixels per hour in the week grid. */
const HOUR_H = 44;
const DAY_MINUTES = 24 * 60;
const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
const WEEKDAY_INITIALS = ['一', '二', '三', '四', '五', '六', '日'];

/** One color per bot calendar, cycled by id; classes stay literal for Tailwind. */
const BOT_PALETTE = [
  {block: 'bg-indigo-100 text-indigo-900 border-indigo-300', dot: 'bg-indigo-500'},
  {block: 'bg-emerald-100 text-emerald-900 border-emerald-300', dot: 'bg-emerald-500'},
  {block: 'bg-sky-100 text-sky-900 border-sky-300', dot: 'bg-sky-500'},
  {block: 'bg-violet-100 text-violet-900 border-violet-300', dot: 'bg-violet-500'},
  {block: 'bg-amber-100 text-amber-900 border-amber-300', dot: 'bg-amber-500'},
  {block: 'bg-rose-100 text-rose-900 border-rose-300', dot: 'bg-rose-500'},
  {block: 'bg-teal-100 text-teal-900 border-teal-300', dot: 'bg-teal-500'},
  {block: 'bg-orange-100 text-orange-900 border-orange-300', dot: 'bg-orange-500'},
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

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
  );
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

function titleOf(m: Meeting): string {
  return m.topic || m.meeting_no || `${m.platform_label}会议`;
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

/** The calendar page: bot-calendar rail plus day/week/month views. */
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
  const dayStart = new Date(anchor);
  dayStart.setHours(0, 0, 0, 0);
  const rangeLabel =
    view === 'month'
      ? `${monthStart.getFullYear()} 年 ${monthStart.getMonth() + 1} 月`
      : view === 'day'
        ? `${dayStart.getMonth() + 1}月${dayStart.getDate()}日 ${WEEKDAYS[(dayStart.getDay() + 6) % 7]}`
        : `${weekStart.getMonth() + 1}月${weekStart.getDate()}日 – ${weekEnd.getMonth() + 1}月${weekEnd.getDate()}日`;

  if (meetings.data === undefined && !meetings.error) return <Loading />;

  return (
    <section>
      <PageHeader
        title="日历"
        subtitle="在聊天里发给 bot 一个会议链接即可登记；每个 bot 一个日历颜色，勾选控制显示。"
      />
      <Notice tone="error">{meetings.error}</Notice>
      <div className="grid items-start gap-4 lg:grid-cols-[15rem_1fr]">
        <div className="space-y-4">
          <MiniMonth anchor={anchor} onPick={(day) => setAnchor(day)} />
          <Card className="p-3">
            <BotCalendars
              bots={bots}
              hidden={hiddenBots}
              query={query}
              onQuery={setQuery}
              onToggle={toggleBot}
            />
          </Card>
        </div>
        <Card className="p-4">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={() => shift(-1)} aria-label={prevLabel}>
              <Icon name="back" size={14} />
            </Button>
            <Button size="sm" onClick={() => setAnchor(new Date())}>
              今天
            </Button>
            <Button size="sm" onClick={() => shift(1)} aria-label={nextLabel}>
              <Icon name="chevron" size={14} />
            </Button>
            <span className="ml-1 font-medium">{rangeLabel}</span>
            <div className="ml-auto flex rounded-full border border-slate-200 p-0.5 text-sm" role="group" aria-label="视图">
              {(['day', 'week', 'month'] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  aria-pressed={view === mode}
                  onClick={() => setView(mode)}
                  className={`cursor-pointer rounded-full px-3 py-1 transition-colors ${
                    view === mode ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  {mode === 'day' ? '日' : mode === 'week' ? '周' : '月'}
                </button>
              ))}
            </div>
          </div>
          {view === 'week' ? (
            <TimeGrid
              meetings={shown}
              days={Array.from({length: 7}, (_, i) => new Date(weekStart.getTime() + i * 86_400_000))}
              onSelect={setSelected}
            />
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

/** A small month calendar; the shown week is highlighted, days are clickable. */
function MiniMonth({anchor, onPick}: {anchor: Date; onPick(day: Date): void}) {
  const [month, setMonth] = useState(() => new Date(anchor.getFullYear(), anchor.getMonth(), 1));
  useEffect(() => {
    setMonth(new Date(anchor.getFullYear(), anchor.getMonth(), 1));
  }, [anchor]);
  const firstCell = startOfWeek(month);
  const cells = Array.from({length: 42}, (_, i) => new Date(firstCell.getTime() + i * 86_400_000));
  const weekOfAnchor = startOfWeek(anchor);
  const today = new Date();

  return (
    <Card className="p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-sm font-medium">
          {month.getFullYear()} 年 {month.getMonth() + 1} 月
        </span>
        <span className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}
            aria-label="上个月"
            className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100"
          >
            <Icon name="back" size={14} />
          </button>
          <button
            type="button"
            onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}
            aria-label="下个月"
            className="cursor-pointer rounded p-1 text-slate-500 hover:bg-slate-100"
          >
            <Icon name="chevron" size={14} />
          </button>
        </span>
      </div>
      <div className="grid grid-cols-7 text-center text-[11px] text-slate-400">
        {WEEKDAY_INITIALS.map((name) => (
          <span key={name}>{name}</span>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-y-0.5 text-center text-xs">
        {cells.map((day) => {
          const inMonth = day.getMonth() === month.getMonth();
          const inWeek = day >= weekOfAnchor && day < new Date(weekOfAnchor.getTime() + 7 * 86_400_000);
          return (
            <button
              key={day.getTime()}
              type="button"
              onClick={() => onPick(new Date(day.getFullYear(), day.getMonth(), day.getDate()))}
              aria-label={`跳到 ${day.getMonth() + 1}月${day.getDate()}日`}
              className={`mx-auto flex size-6 cursor-pointer items-center justify-center rounded-full tabular-nums transition-colors ${
                sameDay(day, today)
                  ? 'bg-indigo-600 font-semibold text-white'
                  : inWeek
                    ? 'bg-indigo-50 font-medium text-indigo-800'
                    : inMonth
                      ? 'text-slate-700 hover:bg-slate-100'
                      : 'text-slate-300 hover:bg-slate-100'
              }`}
            >
              {day.getDate()}
            </button>
          );
        })}
      </div>
    </Card>
  );
}

/** The checklist of bot calendars, colored and searchable like Feishu's. */
function BotCalendars({
  bots,
  hidden,
  query,
  onQuery,
  onToggle,
}: {
  bots: {id: number; name: string; count: number; mine: boolean}[];
  hidden: ReadonlySet<number>;
  query: string;
  onQuery(query: string): void;
  onToggle(id: number): void;
}) {
  const visible = bots.filter((b) => b.name.toLowerCase().includes(query.trim().toLowerCase()));
  const mine = visible.filter((b) => b.mine);
  const shared = visible.filter((b) => !b.mine);
  const item = (bot: {id: number; name: string; count: number}) => {
    const color = botColor(bot.id);
    const checked = !hidden.has(bot.id);
    return (
      <li key={bot.id}>
        <label className="flex cursor-pointer items-center gap-2 rounded-lg px-1.5 py-1 text-sm hover:bg-slate-50">
          <input
            type="checkbox"
            checked={checked}
            onChange={() => onToggle(bot.id)}
            aria-label={bot.name}
            className="size-3.5 cursor-pointer accent-indigo-600"
          />
          <span className={`size-2.5 shrink-0 rounded-sm ${color.dot}`} aria-hidden />
          <span className={`min-w-0 flex-1 truncate ${checked ? 'text-slate-800' : 'text-slate-400 line-through'}`}>
            {bot.name}
          </span>
          <span className="shrink-0 text-xs text-slate-400">{bot.count}</span>
        </label>
      </li>
    );
  };
  return (
    <div>
      <form
        onSubmit={(e: FormEvent) => e.preventDefault()}
        className="relative mb-2"
      >
        <Icon name="search" size={14} className="absolute top-2.5 left-2.5 text-slate-400" />
        <input
          type="search"
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder="搜索 Bot"
          aria-label="搜索 Bot"
          className="w-full rounded-lg border border-slate-200 py-1.5 pr-2 pl-8 text-sm outline-none focus:border-indigo-400"
        />
      </form>
      {bots.length === 0 ? (
        <p className="px-1 py-2 text-xs text-slate-500">还没有登记过会议的 Bot</p>
      ) : (
        <>
          {mine.length > 0 && (
            <>
              <p className="px-1.5 pt-1 pb-0.5 text-xs font-medium text-slate-500">我登记过的</p>
              <ul className="mb-2 space-y-0.5">{mine.map(item)}</ul>
            </>
          )}
          {shared.length > 0 && (
            <>
              <p className="px-1.5 pt-1 pb-0.5 text-xs font-medium text-slate-500">共享会话里的</p>
              <ul className="space-y-0.5">{shared.map(item)}</ul>
            </>
          )}
          {visible.length === 0 && <p className="px-1 py-2 text-xs text-slate-500">没有匹配的 Bot</p>}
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
    list.sort((a, b) => a.start - b.start);
    const laneEnds: number[] = [];
    for (const item of list) {
      item.lane = laneEnds.findIndex((end) => end <= item.start);
      if (item.lane === -1) {
        laneEnds.push(item.end);
        item.lane = laneEnds.length - 1;
      } else {
        laneEnds[item.lane] = item.end;
      }
    }
    for (const item of list) item.lanes = Math.max(laneEnds.length, 1);
  }
  return placed;
}

/** Status chrome shared by every event block: done fades, ended styles dash. */
function blockTone(m: Meeting): string {
  if (m.status === 'done') return 'opacity-60';
  if (m.status === 'cancelled' || m.status === 'unsupported') return 'border-dashed opacity-70';
  return '';
}

/** The time-proportional grid: one wide column per day, one day in 日 view. */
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
  const today = new Date();
  const columns = `3rem repeat(${days.length}, minmax(0, 1fr))`;

  // Jump to the first event (or 8:00) so the grid opens on content.
  useEffect(() => {
    const first = placed.flat().reduce((min, item) => Math.min(min, item.start), DAY_MINUTES);
    const hour = Math.max(Math.floor(first / 60) - 1, 0);
    if (scroller.current) scroller.current.scrollTop = Math.min(hour, 8) * HOUR_H;
  }, [days, placed]);

  return (
    <div ref={scroller} className="max-h-[70vh] overflow-y-auto">
      <div className={days.length > 1 ? 'min-w-[700px]' : ''}>
        <div
          className="sticky top-0 z-10 grid bg-white/95 backdrop-blur"
          style={{gridTemplateColumns: columns}}
        >
          <span />
          {days.map((day) => (
            <div
              key={day.getTime()}
              className={`border-l border-slate-100 px-1 py-1.5 text-center text-sm ${
                sameDay(day, today) ? 'font-semibold text-indigo-700' : 'text-slate-500'
              }`}
            >
              <span className="hidden sm:inline">{WEEKDAYS[(day.getDay() + 6) % 7]} </span>
              {day.getMonth() + 1}/{day.getDate()}
            </div>
          ))}
        </div>
        <div className="relative grid" style={{gridTemplateColumns: columns}}>
          <div aria-hidden>
            {Array.from({length: 24}, (_, hour) => (
              <div key={hour} className="relative" style={{height: HOUR_H}}>
                <span className="absolute -top-2 right-1.5 text-[11px] text-slate-400">
                  {hour > 0 ? `${String(hour).padStart(2, '0')}:00` : ''}
                </span>
              </div>
            ))}
          </div>
          {placed.map((items, i) => (
            <div
              key={days[i].getTime()}
              className={`relative border-l border-slate-100 ${
                sameDay(days[i], today) ? 'bg-indigo-50/40' : ''
              }`}
              style={{height: 24 * HOUR_H}}
            >
              {Array.from({length: 24}, (_, hour) => (
                <div key={hour} className="border-t border-slate-100" style={{height: HOUR_H}} />
              ))}
              {items.map((item) => {
                const color = botColor(item.meeting.bot_id);
                return (
                  <button
                    key={item.meeting.id}
                    type="button"
                    onClick={() => onSelect(item.meeting)}
                    className={`absolute overflow-hidden rounded-md border px-1.5 py-0.5 text-left text-xs leading-tight transition-shadow hover:shadow-md ${color.block} ${blockTone(item.meeting)} ${
                      item.meeting.status === 'failed' ? 'ring-1 ring-red-400' : ''
                    }`}
                    style={{
                      top: (item.start / 60) * HOUR_H,
                      height: Math.max(((item.end - item.start) / 60) * HOUR_H - 2, 20),
                      width: `calc(${100 / item.lanes}% - 4px)`,
                      left: `calc(${(100 / item.lanes) * item.lane}% + 2px)`,
                    }}
                    aria-label={`${titleOf(item.meeting)} ${item.meeting.platform_label} ${fmtRange(
                      new Date(item.meeting.starts_at),
                      new Date(item.meeting.ends_at),
                    )}`}
                  >
                    <span className="block truncate font-medium">
                      {item.meeting.status === 'done' ? '✓ ' : ''}
                      {titleOf(item.meeting)}
                    </span>
                    <span className="block truncate opacity-80">
                      {fmtRange(new Date(item.meeting.starts_at), new Date(item.meeting.ends_at))}
                      {item.meeting.topic && days.length > 1 ? ` · ${item.meeting.bot_name}` : ''}
                    </span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** A month grid of day cells with event chips. */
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
  // Six weeks from the Monday before the first of the month.
  const firstCell = startOfWeek(monthStart);
  const cells = Array.from({length: 42}, (_, i) => new Date(firstCell.getTime() + i * 86_400_000));
  const today = new Date();
  /** Chips shown per cell before the overflow note. */
  const maxChips = 3;

  return (
    <div className="min-w-[700px]">
      <div className="grid grid-cols-7 border-b border-slate-200 pb-1.5">
        {WEEKDAYS.map((name) => (
          <div key={name} className="px-1 text-center text-sm text-slate-500">
            <span className="hidden sm:inline">{name}</span>
          </div>
        ))}
      </div>
      <div className="grid grid-cols-7">
        {cells.map((day) => {
          const events = eventsOnDay(meetings, day);
          const inMonth = day.getMonth() === monthStart.getMonth();
          return (
            <div
              key={day.getTime()}
              className={`min-h-24 border-b border-l border-slate-100 px-1 py-1 sm:min-h-28 ${
                inMonth ? '' : 'bg-slate-50/60'
              }`}
            >
              <button
                type="button"
                onClick={() => onPickDay(day)}
                className={`cursor-pointer rounded-full px-1.5 text-xs tabular-nums transition-colors ${
                  sameDay(day, today)
                    ? 'bg-indigo-600 font-semibold text-white'
                    : inMonth
                      ? 'text-slate-700 hover:bg-slate-100'
                      : 'text-slate-400 hover:bg-slate-100'
                }`}
                aria-label={`查看 ${day.getMonth() + 1}月${day.getDate()}日 那一天`}
              >
                {day.getDate()}
              </button>
              <ul className="mt-0.5 space-y-0.5">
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
                        className={`flex w-full cursor-pointer items-center gap-1 truncate rounded border-0 px-1 py-0.5 text-left text-[11px] leading-tight transition-shadow hover:shadow-md ${color.block} ${blockTone(meeting)}`}
                        aria-label={`${titleOf(meeting)} ${meeting.platform_label} ${fmtRange(
                          new Date(meeting.starts_at),
                          new Date(meeting.ends_at),
                        )}`}
                      >
                        <span className={`size-1.5 shrink-0 rounded-full ${color.dot}`} aria-hidden />
                        <span className="truncate">
                          {meeting.status === 'done' ? '✓ ' : ''}
                          {hm(new Date(meeting.starts_at))} {titleOf(meeting)}
                        </span>
                      </button>
                    </li>
                  );
                })}
                {events.length > maxChips && (
                  <li className="px-1 text-[11px] text-slate-500">还有 {events.length - maxChips} 个…</li>
                )}
              </ul>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Details and owner actions for one meeting. */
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
  const label = meeting.topic || meeting.invite_url;

  const act = async (fn: () => Promise<Meeting | null>) => {
    setError(null);
    try {
      onChanged(await fn());
    } catch (e) {
      setError((e as Error).message);
    }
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
    <Modal open title={meeting.topic || `${meeting.platform_label}会议`} onClose={onClose}>
      <Notice tone="error">{error}</Notice>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Badge>{meeting.platform_label}</Badge>
        {statusBadge(meeting)}
      </div>
      {meeting.last_error && <p className="mb-2 text-sm text-red-600">{meeting.last_error}</p>}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm [&>dt]:whitespace-nowrap">
        <dt className="text-slate-500">时间</dt>
        <dd>
          预计 {fmtDay(meeting.starts_at)} ~ {fmtDay(meeting.ends_at)}
          {meeting.ended_at ? ` · 实际 ${fmtDay(meeting.started_at)} ~ ${fmtDay(meeting.ended_at)}` : ''}
        </dd>
        <dt className="text-slate-500">Bot</dt>
        <dd>{meeting.bot_name}</dd>
        <dt className="text-slate-500">登记人</dt>
        <dd>{meeting.owner_name}</dd>
        <dt className="text-slate-500">纪要发到</dt>
        <dd>
          <Link
            to={`/chats/${meeting.chat_id}`}
            className="text-slate-800 underline underline-offset-2 hover:text-slate-900"
          >
            {meeting.chat_kind === 'group' ? `群聊「${meeting.chat_title}」` : `与 ${meeting.bot_name} 的私聊`}
          </Link>
        </dd>
        {meeting.meeting_no && (
          <>
            <dt className="text-slate-500">会议号</dt>
            <dd className="font-mono text-xs">{meeting.meeting_no}</dd>
          </>
        )}
        {meeting.note && (
          <>
            <dt className="text-slate-500">关注</dt>
            <dd>{meeting.note}</dd>
          </>
        )}
        <dt className="text-slate-500">链接</dt>
        <dd className="min-w-0">
          <a
            href={meeting.invite_url}
            target="_blank"
            rel="noreferrer"
            className="break-all text-indigo-700 underline underline-offset-2"
          >
            {meeting.invite_url}
          </a>
        </dd>
      </dl>
      {meeting.can_manage && meeting.platform === 'feishu' && meeting.status !== 'done' && (
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          {meeting.status === 'pending' && (
            <>
              <Button
                onClick={() => act(() => authed(`/api/meetings/${meeting.id}/check`, {method: 'POST'}))}
              >
                立即检查
              </Button>
              <Button
                onClick={() =>
                  act(() =>
                    authed(`/api/meetings/${meeting.id}`, {method: 'PATCH', body: {cancelled: true}}),
                  )
                }
              >
                取消登记
              </Button>
            </>
          )}
          {(meeting.status === 'failed' || meeting.status === 'cancelled') && (
            <Button
              onClick={() =>
                act(() => authed(`/api/meetings/${meeting.id}`, {method: 'PATCH', body: {retry: true}}))
              }
            >
              重试拉取
            </Button>
          )}
          <Button variant="danger" onClick={remove}>
            删除
          </Button>
        </div>
      )}
    </Modal>
  );
}
