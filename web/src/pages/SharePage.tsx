/**
 * @fileoverview Read-only page for a share link (`/s/:token`). Works signed
 * out for public links; login-only links send visitors to sign in first.
 */
import {useCallback, useEffect, useState} from 'react';
import {Link, useLocation, useParams} from 'react-router';

import {ApiError, request} from '../api';
import {useAuth} from '../auth';
import {BrandMark} from '../components/BrandMark';
import {Icon} from '../components/icons';
import {Markdown} from '../components/Markdown';
import {CopyLink, shareUrl} from '../components/ShareDialog';
import {Badge, Button, Loading, Modal} from '../components/ui';
import {AttachmentList, CopyMessageButton, InitialAvatar} from './ChatsPage';

interface SharedMessage {
  id: number;
  sender_name: string;
  sender_kind: 'user' | 'bot' | 'system';
  content: string;
  status: string;
  created_at: string;
  attachments: {id: number; filename: string; size: number; content_type: string}[];
}

interface SharedView {
  token: string;
  title: string;
  chat_title: string;
  visibility: 'login' | 'public';
  creator_name: string;
  is_creator: boolean;
  created_at: string;
  messages: SharedMessage[];
}

function fullTime(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'});
}

/** One shared message: people's text as written, bots' replies as Markdown. */
function SharedItem({msg, href}: {msg: SharedMessage; href(id: number): string}) {
  return (
    <article className="group flex gap-2.5 py-3 sm:gap-3">
      <InitialAvatar name={msg.sender_name} size={32} />
      <div className="min-w-0 flex-1">
        <p className="mb-1 flex flex-wrap items-baseline gap-x-2 text-xs text-slate-500">
          <span className="font-medium text-slate-700">{msg.sender_name}</span>
          {msg.sender_kind === 'bot' && <Badge tone="indigo">Bot</Badge>}
          <time dateTime={msg.created_at}>{fullTime(msg.created_at)}</time>
        </p>
        {msg.sender_kind === 'bot' ? (
          msg.content && <Markdown>{msg.content}</Markdown>
        ) : (
          <p className="whitespace-pre-wrap break-words text-sm text-slate-900">{msg.content}</p>
        )}
        <AttachmentList files={msg.attachments} href={href} />
        {msg.status === 'interrupted' && <p className="mt-1 text-xs text-slate-500">（回复已中断）</p>}
        {msg.content.trim() && (
          <div className="mt-1.5 flex items-center justify-end">
            <CopyMessageButton
              text={msg.content}
              sender={msg.sender_name}
              className="shrink-0 cursor-pointer rounded-full p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 focus-visible:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
            />
          </div>
        )}
      </div>
    </article>
  );
}

function Frame({children}: {children: React.ReactNode}) {
  return (
    <div className="min-h-dvh bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center gap-2 px-3 py-3 sm:px-6">
          <Link to="/" className="flex cursor-pointer items-center gap-2 text-slate-800 hover:text-indigo-700">
            <BrandMark size={22} />
            <span className="text-sm font-semibold">team-bot</span>
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-3 py-6 sm:px-6">{children}</main>
    </div>
  );
}

/** The shared page. */
export function SharePage() {
  const {token: shareToken = ''} = useParams();
  const location = useLocation();
  const {user, token, authed} = useAuth();
  const [view, setView] = useState<SharedView | null>(null);
  const [error, setError] = useState<'login' | 'missing' | string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [revoked, setRevoked] = useState(false);

  const load = useCallback(async () => {
    const path = `/api/shares/${encodeURIComponent(shareToken)}`;
    try {
      setView(user ? await authed<SharedView>(path) : await request<SharedView>(path));
      setError(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setError('login');
      else if (e instanceof ApiError && e.status === 404) setError('missing');
      else setError((e as Error).message);
    }
    // `authed` changes with every token refresh; reload only when the visitor changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shareToken, user?.id]);

  useEffect(() => {
    if (user !== undefined) load();
  }, [user, load]);

  useEffect(() => {
    if (view) document.title = `${view.title} · team-bot`;
  }, [view]);

  const stop = async () => {
    await authed(`/api/shares/${encodeURIComponent(shareToken)}`, {method: 'DELETE'});
    setConfirm(false);
    setRevoked(true);
  };

  if (revoked || error === 'missing') {
    return (
      <Frame>
        <div className="rounded-2xl border border-slate-200 bg-white px-6 py-12 text-center">
          <p className="font-medium text-slate-800">{revoked ? '已停止分享' : '链接不存在或已停止分享'}</p>
          <p className="mt-1 text-sm text-slate-500">{revoked ? '这个链接已失效，别人再打开会看到这条提示。' : '请向分享者确认链接是否正确。'}</p>
        </div>
      </Frame>
    );
  }
  if (error === 'login') {
    return (
      <Frame>
        <div className="rounded-2xl border border-slate-200 bg-white px-6 py-12 text-center">
          <p className="font-medium text-slate-800">登录后查看</p>
          <p className="mt-1 text-sm text-slate-500">这些消息只分享给 team-bot 的登录用户。</p>
          <Link
            to="/login"
            state={{from: location.pathname}}
            className="mt-4 inline-flex cursor-pointer items-center rounded-full bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
          >
            去登录
          </Link>
        </div>
      </Frame>
    );
  }
  if (error) {
    return (
      <Frame>
        <p role="alert" className="text-sm text-red-700">
          加载失败：{error}
        </p>
      </Frame>
    );
  }
  if (!view) {
    return (
      <Frame>
        <Loading />
      </Frame>
    );
  }

  const access = token ? `?access=${encodeURIComponent(token)}` : '?';
  const href = (id: number) => `/api/shares/${encodeURIComponent(shareToken)}/attachments/${id}${access}`;
  return (
    <Frame>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="break-words text-xl font-semibold text-slate-900">{view.title}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-500">
            <span>
              {view.creator_name} 分享于 {fullTime(view.created_at)}
            </span>
            {view.chat_title && <span>· 来自「{view.chat_title}」</span>}
            <span>· {view.messages.length} 条消息</span>
            <Badge tone={view.visibility === 'public' ? 'amber' : 'slate'}>
              {view.visibility === 'public' ? '任何人可见' : '登录用户可见'}
            </Badge>
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <CopyLink url={shareUrl(location.pathname)} title={view.title} />
          {view.is_creator && (
            <Button size="sm" variant="danger" onClick={() => setConfirm(true)}>
              <Icon name="close" size={14} />
              停止分享
            </Button>
          )}
        </div>
      </div>
      <section className="divide-y divide-slate-100 rounded-2xl border border-slate-200 bg-white px-3 sm:px-6">
        {view.messages.length === 0 ? (
          <p className="py-10 text-center text-sm text-slate-500">分享的消息已被删除</p>
        ) : (
          view.messages.map((m) => <SharedItem key={m.id} msg={m} href={href} />)
        )}
      </section>
      <p className="mt-4 text-center text-xs text-slate-500">只读页面 · 不包含 Bot 的处理过程</p>
      <Modal open={confirm} title="停止分享" onClose={() => setConfirm(false)}>
        <p className="text-sm text-slate-600">停止后这个链接立即失效，已经打开的人刷新后也看不到了。</p>
        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={() => setConfirm(false)}>取消</Button>
          <Button variant="danger" onClick={stop}>
            停止分享
          </Button>
        </div>
      </Modal>
    </Frame>
  );
}
