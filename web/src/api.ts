/**
 * @fileoverview Thin client for the team-bot HTTP API.
 */

/** Response body of `GET /api/health`. */
export interface Health {
  status: string;
  version: string;
}

/** Public view of a user account. */
export interface User {
  id: number;
  email: string;
  display_name: string;
  is_admin: boolean;
  is_verified: boolean;
  created_at: string;
}

/** Response of login and refresh. The refresh token lives in a cookie. */
export interface TokenResponse {
  access_token: string;
  expires_in: number;
  user: User;
}

/** Response of registration. */
export interface RegisterResponse {
  user: User;
  verification_required: boolean;
}

/** Human-readable messages for the server's error codes. */
const ERROR_MESSAGES: Record<string, string> = {
  recall_expired: '超过 24 小时的消息不能撤回',
  not_recallable: '这条消息已撤回或不能撤回',
  invalid_credentials: '邮箱或密码错误',
  email_not_verified: '邮箱尚未验证，请先查收验证邮件',
  too_many_attempts: '登录失败次数过多，请 15 分钟后再试',
  email_taken: '该邮箱已注册',
  invalid_token: '验证链接无效或已过期',
  not_authenticated: '登录已失效，请重新登录',
  admin_required: '需要管理员权限',
  user_not_found: '用户不存在',
  cannot_delete_self: '不能删除自己的账号',
  last_admin: '不能删除最后一位管理员',
  not_owner: '只有所有者可以修改',
  bot_not_found: 'Bot 不存在或不可见',
  extension_not_found: 'Skill 或插件不存在或不可用',
  extension_not_public: '系统 Bot 只能挂载公开的 Skill 或插件',
  preset_files_readonly: '内置插件的文件不能修改，可以 Fork 一份再改',
  manifest_required: 'SKILL.md 或 plugin.json 不能删除',
  kind_mismatch: '类型不符：这里需要 Skill，而内容是插件（或相反）',
  local_not_found: '本机没有找到这个 skill 或插件，可能已被移除',
  no_skill_or_plugin: '没有找到 SKILL.md 或 .claude-plugin/plugin.json（有些 npm 包要在安装时才生成 skill 文件，这类包无法直接导入）',
  skill_missing_name_or_description: 'SKILL.md 的 frontmatter 需要 name 和 description',
  invalid_frontmatter: 'SKILL.md 的 frontmatter 格式不正确',
  invalid_plugin_json: 'plugin.json 格式不正确或缺少 name',
  invalid_archive: '压缩包格式不正确，请上传 .zip 或 .skill 文件',
  archive_too_large: '内容过大：上传的压缩包上限 20 MB，下载的仓库或 npm 包上限 512 MB，导入的目录上限 50 MB / 500 个文件',
  unsafe_path: '包含不安全的路径',
  invalid_github_url: 'GitHub 地址格式不正确',
  invalid_skill_source: '无法识别：请粘贴 GitHub 地址、owner/repo@skill、skills.sh 链接、npx skills add 命令，或 npm 包（npm:包名、npm i 包名、npmjs.com 链接）',
  npm_fetch_failed: '无法从 npm 下载这个包，请稍后重试',
  npm_package_not_found: 'npm 上没有找到这个包或版本',
  github_many_skills: '这个仓库里有多个 skill，请先预览并选择一个',
  github_skill_not_found: '仓库里没有找到这个名字的 skill',
  github_fetch_failed: '无法从 GitHub 下载，请检查地址和分支',
  github_path_not_found: '仓库中没有这个目录',
  file_not_found: '文件不存在',
  job_not_found: '创建任务不存在',
  draft_not_ready: '草稿还没有生成完成',
  job_not_done: '任务尚未完成，不能保存',
  env_var_not_found: '环境变量不存在',
  unknown_harness: '未知的运行时',
  invalid_export: '导入文件格式不正确',
  invalid_image: '图片格式不支持或超过 2 MB',
  image_api_not_configured: '管理员尚未配置图像生成接口',
  image_generation_failed: '图像生成失败，请稍后再试',
  chat_not_found: '会话不存在',
  empty_message: '消息不能为空',
  file_too_large: '文件超过大小限制',
  attachment_not_found: '附件不存在',
  project_not_found: '项目不存在或无权访问',
  project_exists: '同名项目已存在',
  repo_exists: '该 repo 已在项目中',
  dir_required: '项目名称不能直接作为目录名，请填写目录名',
  dir_exists: '项目根目录下已有同名目录，请换一个目录名',
  invalid_project_name: '项目名称不能为空或包含换行',
  repo_dir_exists: '项目目录下已有同名文件夹，请换一个仓库目录名',
  repo_name_required: '请填写仓库目录名',
  duplicate_repo: '有两个仓库会放进同一个目录',
  invalid_repo_url: '仓库地址格式不正确，支持 https:// 或 git@host:org/repo.git',
  repo_url_has_secret: '地址里带了密码或 token，不会保存；私有仓库请在服务器上配置 git 凭据（SSH key 或 credential helper）',
  not_retryable: '只有 clone 失败的仓库可以重试',
  worktree_needs_repo: '独立工作区需要至少选择一个 repo',
  worktree_dirty: '独立工作区里还有未提交的改动，先让 bot 提交或丢弃后再关闭或移除',
  worktree_failed: '创建独立工作区失败，请检查仓库状态',
  repo_not_ready: 'repo 还在 clone 或 clone 失败，暂时不能创建独立工作区',
  repo_not_git: '所选 repo 不是 git 仓库，不能创建独立工作区',
  repo_no_commits: '所选 repo 还没有任何提交，先提交一次再开启独立工作区',
  repo_not_found: 'repo 不存在',
  invalid_name: '名称只能包含字母、数字、点、下划线和连字符',
  path_not_found: '目录不存在',
  path_not_allowed: '只能使用项目目录内的路径',
  project_required: '群聊必须绑定项目',
  not_a_group: '只有群聊支持该操作',
  not_a_bot: '只能为 bot 配置',
  member_not_found: '成员不存在',
  member_required: '请选择 bot 或填写邮箱',
  already_member: '已经是群成员',
  bot_busy: 'bot 正在回复，先停止或等它说完',
  nothing_to_compact: '这个话题里 bot 还没回复过，没有可压缩的内容',
  approval_not_found: '审批不存在',
  approval_closed: '该审批已被处理',
  grant_not_found: '授权不存在或已撤销',
  schedule_not_found: '定时任务不存在',
  meeting_not_found: '会议不存在',
  meeting_not_pending: '该会议不在等待纪要的状态',
  meeting_unsupported_platform: '该平台暂不支持自动拉取纪要',
  invalid_cron: 'cron 表达式或时区无效',
  bot_not_in_chat: '该 Bot 不在目标群聊中',
  draft_not_found: '草稿不存在',
  draft_not_pending: '这份草稿已经处理过了',
  invalid_draft: '草稿内容不完整，请检查后再确认',
  schedule_parse_failed: '没能理解这段描述，请换个说法或直接填写 cron',
  memory_not_found: '记忆不存在或无权访问',
  memory_limit_reached: '该记忆空间已达条数上限，请先编辑或清理旧记忆',
  memory_extract_failed: '从对话提炼记忆失败，请检查后台助手配置后重试',
  memory_unavailable: '当前会话不支持记忆，或后台助手引擎不可用',
  title_required: '请填写记忆标题',
  content_required: '请填写记忆内容',
  invalid_time_range: '时间范围无效，请检查开始和结束日期',
};

/** Error raised for non-2xx API responses. */
export class ApiError extends Error {
  /**
   * @param status HTTP status code.
   * @param code Machine-readable error code from the `detail` field.
   */
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(ERROR_MESSAGES[code] ?? (status === 422 ? '输入格式不正确' : `请求失败（${status}）`));
    this.name = 'ApiError';
  }
}

/**
 * Sends a JSON request to the API.
 * @param path Path beginning with `/api/`.
 * @param options Method, JSON body and optional bearer token.
 * @return The parsed response body, or `undefined` for empty responses.
 * @throws ApiError when the server responds with a non-2xx status.
 */
export async function request<T>(
  path: string,
  options: {method?: string; body?: unknown; token?: string | null} = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  const form = options.body instanceof FormData;
  if (options.body !== undefined && !form) headers['Content-Type'] = 'application/json';
  if (options.token) headers['Authorization'] = `Bearer ${options.token}`;
  const resp = await fetch(path, {
    method: options.method ?? (options.body === undefined ? 'GET' : 'POST'),
    headers,
    body: options.body === undefined ? undefined : form ? (options.body as FormData) : JSON.stringify(options.body),
    credentials: 'same-origin',
  });
  const text = await resp.text();
  const data: unknown = text ? JSON.parse(text) : undefined;
  if (!resp.ok) {
    const detail = (data as {detail?: unknown} | undefined)?.detail;
    throw new ApiError(resp.status, typeof detail === 'string' ? detail : '');
  }
  return data as T;
}

/**
 * Fetches server liveness and version.
 * @return The parsed health payload.
 */
export function fetchHealth(): Promise<Health> {
  return request<Health>('/api/health');
}
