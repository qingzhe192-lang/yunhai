import React, { useState } from 'react';
import { BarChart3, CheckCircle2, Lock, Mail, Sparkles, User as UserIcon } from 'lucide-react';
import { authApi, setToken } from '../api/client';
import type { User } from '../types';

interface Props {
  onSuccess: (user: User) => void;
}

export const LoginPage: React.FC<Props> = ({ onSuccess }) => {
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [fullName, setFullName] = useState('');
  const [department, setDepartment] = useState('商业智能与数据分析部');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      if (mode === 'login') {
        const res = await authApi.login(username, password);
        setToken(res.access_token);
        onSuccess(res.user);
      } else {
        const res = await authApi.register({
          username,
          email,
          password,
          full_name: fullName,
          department,
        });
        setToken(res.access_token);
        onSuccess(res.user);
      }
    } catch (err: any) {
      setError(err.message || '操作失败，请重试');
    } finally {
      setLoading(false);
    }
  };

  const fillDemo = () => {
    setMode('login');
    setUsername('demo');
    setPassword('demo123456');
    setError('');
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-indigo-950 to-slate-900 flex items-center justify-center p-4">
      <div className="w-full max-w-5xl grid grid-cols-1 lg:grid-cols-2 rounded-2xl overflow-hidden bg-white shadow-2xl">
        {/* 左侧品牌与能力展示 */}
        <div className="bg-gradient-to-br from-indigo-600 to-violet-700 text-white p-8 lg:p-10 flex flex-col justify-between">
          <div>
            <div className="inline-flex items-center gap-2.5 bg-white/15 backdrop-blur px-3.5 py-1.5 rounded-full text-xs font-medium mb-6">
              <Sparkles className="w-4 h-4 text-amber-300" />
              全链路透明可控 Agent BI 平台
            </div>
            <div className="flex items-center gap-3 mb-4">
              <div className="w-11 h-11 rounded-xl bg-white/20 flex items-center justify-center">
                <BarChart3 className="w-6 h-6 text-white" />
              </div>
              <div>
                <h1 className="text-2xl font-bold tracking-tight">DataMind AI</h1>
                <p className="text-xs text-indigo-100">智能自然语言数据分析工作台</p>
              </div>
            </div>
            <p className="text-sm text-indigo-100 leading-relaxed mt-4">
              用自然语言提出分析需求，AI Agent 自动完成意图识别、多步分析规划、Text-to-SQL、AST 安全校验、失败自动纠错、结果压缩、图表推荐与深度报告生成。
            </p>
          </div>

          <div className="mt-8 space-y-2.5 text-xs text-indigo-50">
            {[
              '意图识别 & 多步骤 Agent 分析计划透明生成',
              'sqlglot AST 安全校验 + 只读沙箱 + 失败自动纠错',
              '结果摘要压缩 + 智能图表推荐与一键切换',
              '多轮会话主题归档 & 深度分析报告导出',
            ].map((item) => (
              <div key={item} className="flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-300 shrink-0" />
                <span>{item}</span>
              </div>
            ))}
          </div>
        </div>

        {/* 右侧表单 */}
        <div className="p-8 lg:p-10 flex flex-col justify-center">
          <div className="flex items-center justify-between mb-6">
            <div>
              <h2 className="text-xl font-bold text-slate-900">
                {mode === 'login' ? '欢迎回来' : '创建分析账号'}
              </h2>
              <p className="text-xs text-slate-500 mt-1">
                {mode === 'login' ? '登录以进入您的专属数据分析空间' : '注册后即可开启多轮智能数据分析与报告归档'}
              </p>
            </div>
            <div className="inline-flex rounded-lg bg-slate-100 p-1 text-xs">
              <button
                type="button"
                onClick={() => { setMode('login'); setError(''); }}
                className={`px-3 py-1.5 rounded-md font-medium transition ${
                  mode === 'login' ? 'bg-white text-indigo-600 shadow-sm' : 'text-slate-600'
                }`}
              >
                登录
              </button>
              <button
                type="button"
                onClick={() => { setMode('register'); setError(''); }}
                className={`px-3 py-1.5 rounded-md font-medium transition ${
                  mode === 'register' ? 'bg-white text-indigo-600 shadow-sm' : 'text-slate-600'
                }`}
              >
                注册
              </button>
            </div>
          </div>

          {error && (
            <div className="mb-4 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 px-3 py-2 text-xs">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">
                {mode === 'login' ? '用户名或邮箱' : '用户名'}
              </label>
              <div className="relative">
                <UserIcon className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                <input
                  type="text"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder={mode === 'login' ? '输入用户名或邮箱' : '至少 3 位字符'}
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            {mode === 'register' && (
              <>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">邮箱</label>
                  <div className="relative">
                    <Mail className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                    <input
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="name@company.com"
                      className="w-full pl-9 pr-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">姓名/昵称</label>
                    <input
                      type="text"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="例如：张明"
                      className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">所属部门</label>
                    <input
                      type="text"
                      value={department}
                      onChange={(e) => setDepartment(e.target.value)}
                      className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                </div>
              </>
            )}

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">密码</label>
              <div className="relative">
                <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                <input
                  type="password"
                  required
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="请输入密码（至少 6 位）"
                  className="w-full pl-9 pr-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-2.5 px-4 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold shadow-sm transition disabled:opacity-60"
            >
              {loading ? '处理中...' : mode === 'login' ? '立即登录' : '注册并进入平台'}
            </button>
          </form>

          {mode === 'login' && (
            <div className="mt-5 pt-4 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
              <span>内置体验账号：<code className="text-indigo-600 font-mono">demo / demo123456</code></span>
              <button
                type="button"
                onClick={fillDemo}
                className="text-indigo-600 hover:text-indigo-800 font-medium underline"
              >
                一键填入
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
