import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { alice, mockApi, renderAt, tokenFor } from "../test-utils";

class FakeSocket {
  static OPEN = 1;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  readyState = 1;
  send() {}
  close() {}
}

beforeEach(() => vi.stubGlobal("WebSocket", FakeSocket));
afterEach(() => vi.unstubAllGlobals());

const dm = {
  id: 3,
  kind: "dm",
  title: "Coder",
  project_id: null,
  project_name: null,
  created_by: 1,
  updated_at: "2026-11-07T00:00:00Z",
  avatar_url: null,
  last_message: null,
  unread: 0,
  members: [
    {
      id: 1,
      user_id: 1,
      bot_id: null,
      name: "Alice",
      avatar_url: null,
      added_by: null,
      repo_ids: [],
      env_var_ids: [],
    },
    {
      id: 2,
      user_id: null,
      bot_id: 7,
      name: "Coder",
      avatar_url: null,
      added_by: 1,
      repo_ids: [],
      env_var_ids: [],
    },
  ],
  busy_bot_ids: [7],
};

const draft = {
  id: 12,
  chat_id: 3,
  user_id: null,
  bot_id: 7,
  sender_name: "Bot 创建员",
  kind: "draft",
  content: "Reviewer",
  meta: {
    draft_type: "bot",
    status: "pending",
    data: {
      name: "Reviewer",
      description: "审查代码",
      harness: "claude",
      model: null,
      effort: null,
      extension_ids: [],
    },
  },
  status: "done",
  created_at: "2026-11-07T00:00:00Z",
};

test("draft cards can be edited and confirmed", async () => {
  const api = mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [draft]],
    "POST /api/chats/3/read": () => [200, {}],
    "POST /api/drafts/12/confirm": () => [200, draft],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Bot 创建员 的 Bot 草稿",
  });
  expect(within(group).getByText("引擎 claude")).toBeInTheDocument();
  const name = within(group).getByLabelText("名称");
  await userEvent.clear(name);
  await userEvent.type(name, "Critic");
  await userEvent.selectOptions(
    within(group).getByLabelText("可见范围"),
    "public",
  );
  await userEvent.click(
    within(group).getByRole("button", { name: /确认创建/ }),
  );
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === "/api/drafts/12/confirm");
    expect(JSON.parse(String(call![1]!.body))).toEqual({
      data: { name: "Critic", description: "审查代码" },
      visibility: "public",
    });
  });
});

test("drafted schedules are listed, removable and sent on confirm", async () => {
  const tasks = [
    {
      description: "每周五 18:00 提醒",
      cron: "0 18 * * 5",
      timezone: "Asia/Shanghai",
      instruction: "提醒填周报",
    },
    {
      description: "每周一 12:00 汇总",
      cron: "0 12 * * 1",
      timezone: "Asia/Shanghai",
      instruction: "汇总周报",
    },
  ];
  const withTasks = {
    ...draft,
    meta: { ...draft.meta, data: { ...draft.meta.data, schedules: tasks } },
  };
  const api = mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [withTasks]],
    "POST /api/chats/3/read": () => [200, {}],
    "POST /api/drafts/12/confirm": () => [200, withTasks],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Bot 创建员 的 Bot 草稿",
  });
  const list = within(group).getByRole("region", { name: "定时任务" });
  expect(within(list).getByText("定时任务（2）")).toBeInTheDocument();
  expect(within(list).getByText("0 18 * * 5")).toBeInTheDocument();
  await userEvent.click(
    within(list).getByRole("button", {
      name: "移除定时任务 每周一 12:00 汇总",
    }),
  );
  expect(within(list).getByText("定时任务（1）")).toBeInTheDocument();
  await userEvent.click(
    within(group).getByRole("button", { name: /确认创建/ }),
  );
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === "/api/drafts/12/confirm");
    expect(JSON.parse(String(call![1]!.body)).data.schedules).toEqual([
      tasks[0],
    ]);
  });
});

test("confirmed drafts link to the result", async () => {
  const done = {
    ...draft,
    meta: {
      ...draft.meta,
      status: "confirmed",
      result_id: 42,
      decided_by: "Alice",
    },
  };
  mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [done]],
    "POST /api/chats/3/read": () => [200, {}],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Bot 创建员 的 Bot 草稿",
  });
  expect(within(group).getByRole("link", { name: "查看 Bot" })).toHaveAttribute(
    "href",
    "/bots/42",
  );
  expect(within(group).getByText("由 Alice 处理")).toBeInTheDocument();
  expect(within(group).queryByRole("button", { name: /确认/ })).toBeNull();
});

test("update drafts name the target bot and skip visibility", async () => {
  const upd = {
    ...draft,
    meta: {
      ...draft.meta,
      data: {
        ...draft.meta.data,
        bot_id: 5,
        target_name: "Writer",
        harness: null,
      },
    },
  };
  mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [upd]],
    "POST /api/chats/3/read": () => [200, {}],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Bot 创建员 的 Bot 修改草稿",
  });
  expect(
    within(group).getByText("Bot 创建员 草拟了修改 Bot「Writer」"),
  ).toBeInTheDocument();
  expect(within(group).queryByLabelText("可见范围")).toBeNull();
  expect(
    within(group).getByRole("button", { name: /确认更新/ }),
  ).toBeInTheDocument();
});

test("discarding a draft posts to the discard endpoint", async () => {
  const api = mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [draft]],
    "POST /api/chats/3/read": () => [200, {}],
    "POST /api/drafts/12/discard": () => [
      200,
      { ...draft, meta: { ...draft.meta, status: "discarded" } },
    ],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Bot 创建员 的 Bot 草稿",
  });
  await userEvent.click(within(group).getByRole("button", { name: "放弃" }));
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === "/api/drafts/12/discard");
    expect(call?.[1]?.method).toBe("POST");
  });
});

const extDraft = {
  ...draft,
  id: 13,
  sender_name: "Skill 助手",
  content: "reviewers",
  meta: {
    draft_type: "extension",
    status: "pending",
    data: {
      mode: "install",
      source: "https://github.com/o/r/tree/abc/plugins/reviewers",
      url: "https://github.com/o/r/tree/abc/plugins/reviewers",
      kind: "plugin",
      name: "reviewers",
      description: "评审子代理",
      components: { agents: 2 },
      harnesses: ["claude", "codebuddy"],
      scripts: ["bin/run.sh"],
      notes: [],
      category: "",
    },
  },
};

test("extension drafts show compatibility and confirm with a category", async () => {
  const api = mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [extDraft]],
    "POST /api/chats/3/read": () => [200, {}],
    "GET /api/extensions/categories": () => [200, ["编程"]],
    "POST /api/drafts/13/confirm": () => [200, extDraft],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Skill 助手 的插件安装草稿",
  });
  expect(within(group).getByText("包含 2 个子代理")).toBeInTheDocument();
  expect(within(group).getByText("codebuddy")).toBeInTheDocument();
  expect(within(group).getByText(/bin\/run\.sh/)).toBeInTheDocument();
  await userEvent.selectOptions(
    within(group).getByLabelText("可见范围"),
    "private",
  );
  await userEvent.click(
    within(group).getByRole("button", { name: /确认安装/ }),
  );
  await waitFor(() => {
    const call = api.mock.calls.find(([u]) => u === "/api/drafts/13/confirm");
    expect(JSON.parse(String(call![1]!.body))).toEqual({
      data: { category: "其他" },
      visibility: "private",
    });
  });
});

test("installed extension drafts link to the skill page", async () => {
  const done = {
    ...extDraft,
    meta: { ...extDraft.meta, status: "confirmed", result_id: 8, decided_by: "Alice" },
  };
  mockApi({
    "POST /api/auth/refresh": () => [200, tokenFor(alice)],
    "GET /api/chats": () => [200, [dm]],
    "GET /api/chats/3": () => [200, dm],
    "GET /api/chats/3/messages?limit=50": () => [200, [done]],
    "POST /api/chats/3/read": () => [200, {}],
  });
  renderAt("/chats/3");
  const group = await screen.findByRole("group", {
    name: "Skill 助手 的插件安装草稿",
  });
  expect(within(group).getByText("已安装")).toBeInTheDocument();
  expect(within(group).getByRole("link", { name: "查看插件" })).toHaveAttribute(
    "href",
    "/skills/8",
  );
});
