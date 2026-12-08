import type {
  AnalysisTurn,
  DatasetDetail,
  DatasetSummary,
  ReportDetail,
  ReportSummary,
  SessionDetail,
  SessionSummary,
  User,
} from '../types';
import type { JoinRule, ModelingConfig, ModelingPreview, ModelingTable, TableSelection } from '../types/modeling';

const TOKEN_KEY = 'datamind_token';

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const resp = await fetch(path, { ...options, headers });
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`;
    try {
      const errData = await resp.json();
      msg = Array.isArray(errData.detail)
        ? errData.detail.map((item: { msg: string }) => item.msg).join('；')
        : errData.detail || errData.message || msg;
    } catch {
      // ignore
    }
    if (resp.status === 401) {
      setToken(null);
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const authApi = {
  login: (username: string, password: string) =>
    request<{ access_token: string; user: User }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  register: (payload: {
    username: string;
    email: string;
    password: string;
    full_name?: string;
    department?: string;
  }) =>
    request<{ access_token: string; user: User }>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  me: () => request<User>('/api/auth/me'),
  updateProfile: (payload: Partial<User> & { llm_api_key?: string; clear_llm_api_key?: boolean }) =>
    request<User>('/api/auth/profile', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  changePassword: (old_password: string, new_password: string) =>
    request<{ message: string }>('/api/auth/password', {
      method: 'PUT',
      body: JSON.stringify({ old_password, new_password }),
    }),
};

export const datasetApi = {
  list: () => request<DatasetSummary[]>('/api/datasets'),
  detail: (id: number) => request<DatasetDetail>(`/api/datasets/${id}`),
  preview: (id: number, tableName: string, limit = 15) =>
    request<{ columns: string[]; rows: Record<string, unknown>[]; preview_count: number }>(
      `/api/datasets/${id}/preview?table_name=${encodeURIComponent(tableName)}&limit=${limit}`
    ),
  uploadCsv: (formData: FormData) =>
    request<DatasetDetail>('/api/datasets/upload', {
      method: 'POST',
      body: formData,
    }),
  remove: (id: number) =>
    request<{ message: string }>(`/api/datasets/${id}`, { method: 'DELETE' }),
  async downloadDwd(id: number, name: string) {
    const token = getToken();
    const resp = await fetch(`/api/datasets/${id}/export`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!resp.ok) throw new Error('导出 DWD 宽表失败');
    const url = URL.createObjectURL(await resp.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = `${name}.csv`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};

export const modelingApi = {
  tables: () => request<ModelingTable[]>('/api/modeling/tables'),
  suggest: (config: TableSelection) =>
    request<{ joins: JoinRule[] }>('/api/modeling/suggest', { method: 'POST', body: JSON.stringify(config) }),
  preview: (config: ModelingConfig) =>
    request<ModelingPreview>('/api/modeling/preview', { method: 'POST', body: JSON.stringify(config) }),
  build: (config: ModelingConfig & { name: string; confirmed: boolean }) =>
    request<DatasetDetail>('/api/modeling/build', { method: 'POST', body: JSON.stringify(config) }),
};

export const sessionApi = {
  list: (archived = false) =>
    request<SessionSummary[]>(`/api/sessions?archived=${archived}`),
  create: (dataset_id: number, title?: string) =>
    request<SessionSummary>('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({ dataset_id, title }),
    }),
  detail: (id: number) => request<SessionDetail>(`/api/sessions/${id}`),
  update: (id: number, payload: { title?: string; is_archived?: boolean }) =>
    request<SessionSummary>(`/api/sessions/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  remove: (id: number) =>
    request<{ message: string }>(`/api/sessions/${id}`, { method: 'DELETE' }),
};

export const analysisApi = {
  runSync: (payload: {
    dataset_id: number;
    session_id?: number | null;
    query: string;
    simulate_sql_error?: boolean;
  }) =>
    request<AnalysisTurn>('/api/analysis/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  async runStream(
    payload: {
      dataset_id: number;
      session_id?: number | null;
      query: string;
      simulate_sql_error?: boolean;
    },
    onEvent: (event: string, data: any) => void,
    signal?: AbortSignal
  ): Promise<AnalysisTurn> {
    const token = getToken();
    const resp = await fetch('/api/analysis/stream', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
      signal,
    });

    if (!resp.ok || !resp.body) {
      let msg = `分析请求失败 (${resp.status})`;
      try {
        const err = await resp.json();
        msg = err.detail || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let finalTurn: AnalysisTurn | null = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split('\n\n');
      buffer = chunks.pop() || '';

      for (const chunk of chunks) {
        if (!chunk.trim()) continue;
        let eventName = 'message';
        const dataLines: string[] = [];
        for (const line of chunk.split('\n')) {
          if (line.startsWith('event:')) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            dataLines.push(line.slice(5).trim());
          }
        }
        if (dataLines.length === 0) continue;
        const parsed = JSON.parse(dataLines.join('\n'));
        onEvent(eventName, parsed);
        if (eventName === 'done' && parsed.turn) {
          finalTurn = parsed.turn as AnalysisTurn;
        }
        if (eventName === 'error') {
          throw new Error(parsed.message || 'Agent 执行出错');
        }
      }
    }

    if (!finalTurn) {
      throw new Error('分析流未返回最终结果');
    }
    return finalTurn;
  },
};

export const reportApi = {
  list: () => request<ReportSummary[]>('/api/reports'),
  generate: (session_id: number, title?: string) =>
    request<ReportDetail>('/api/reports/generate', {
      method: 'POST',
      body: JSON.stringify({ session_id, title }),
    }),
  detail: (id: number) => request<ReportDetail>(`/api/reports/${id}`),
  remove: (id: number) =>
    request<{ message: string }>(`/api/reports/${id}`, { method: 'DELETE' }),
  async downloadMarkdown(id: number, title: string) {
    const token = getToken();
    const resp = await fetch(`/api/reports/${id}/export`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!resp.ok) throw new Error('导出失败');
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${title}.md`;
    a.click();
    URL.revokeObjectURL(url);
  },
};
