import React, { useState } from 'react';
import { Bot, CheckCircle2, Key, Lock, Save, User as UserIcon } from 'lucide-react';
import { authApi } from '../api/client';
import type { User } from '../types';

interface Props {
  user: User;
  onUserUpdated: (user: User) => void;
}

export const ProfilePage: React.FC<Props> = ({ user, onUserUpdated }) => {
  const [fullName, setFullName] = useState(user.full_name || '');
  const [email, setEmail] = useState(user.email || '');
  const [department, setDepartment] = useState(user.department || '');
  const [bio, setBio] = useState(user.bio || '');
  const [llmApiKey, setLlmApiKey] = useState('');
  const [llmBaseUrl, setLlmBaseUrl] = useState(user.llm_base_url || 'https://api.openai.com/v1');
  const [llmModel, setLlmModel] = useState(user.llm_model || 'gpt-4o-mini');

  const [profileMsg, setProfileMsg] = useState('');
  const [profileErr, setProfileErr] = useState('');
  const [savingProfile, setSavingProfile] = useState(false);

  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pwMsg, setPwMsg] = useState('');
  const [pwErr, setPwErr] = useState('');
  const [savingPw, setSavingPw] = useState(false);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingProfile(true);
    setProfileMsg('');
    setProfileErr('');
    try {
      const payload: Record<string, string> = {
        full_name: fullName,
        email,
        department,
        bio,
        llm_base_url: llmBaseUrl,
        llm_model: llmModel,
      };
      if (llmApiKey.trim()) {
        payload.llm_api_key = llmApiKey.trim();
      }
      const updated = await authApi.updateProfile(payload);
      onUserUpdated(updated);
      setLlmApiKey('');
      setProfileMsg('个人信息与 AI 模型配置已保存');
    } catch (err: any) {
      setProfileErr(err.message || '保存失败');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleClearApiKey = async () => {
    setSavingProfile(true);
    setProfileMsg('');
    setProfileErr('');
    try {
      const updated = await authApi.updateProfile({ clear_llm_api_key: true });
      onUserUpdated(updated);
      setLlmApiKey('');
      setProfileMsg('已清除个人 API Key，切回系统默认/内置智能引擎');
    } catch (err: any) {
      setProfileErr(err.message || '清除失败');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwMsg('');
    setPwErr('');
    if (newPassword !== confirmPassword) {
      setPwErr('两次输入的新密码不一致');
      return;
    }
    setSavingPw(true);
    try {
      const res = await authApi.changePassword(oldPassword, newPassword);
      setPwMsg(res.message || '密码修改成功');
      setOldPassword('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (err: any) {
      setPwErr(err.message || '修改密码失败');
    } finally {
      setSavingPw(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6">
      <div className="max-w-4xl mx-auto space-y-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">个人中心与账号安全</h1>
          <p className="text-xs text-slate-500 mt-1">
            管理个人档案、自定义外部大模型 API 接口以及登录密码
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* 个人信息 + 模型设置 */}
          <form
            onSubmit={handleSaveProfile}
            className="lg:col-span-2 rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-5"
          >
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div className="flex items-center gap-2 font-bold text-sm text-slate-800">
                <UserIcon className="w-4 h-4 text-indigo-600" />
                基本资料与 AI 引擎配置
              </div>
              <span className="text-xs text-slate-400">账号：{user.username}</span>
            </div>

            {profileMsg && (
              <div className="flex items-center gap-2 text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 px-3 py-2 rounded-lg">
                <CheckCircle2 className="w-4 h-4" />
                {profileMsg}
              </div>
            )}
            {profileErr && (
              <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 px-3 py-2 rounded-lg">
                {profileErr}
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">姓名 / 昵称</label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">邮箱</label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                />
              </div>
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

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">个人简介</label>
              <textarea
                rows={2}
                value={bio}
                onChange={(e) => setBio(e.target.value)}
                placeholder="介绍一下您的分析领域或关注指标..."
                className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div className="pt-3 border-t border-slate-100 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-xs font-bold text-slate-800">
                  <Bot className="w-4 h-4 text-indigo-600" />
                  大模型配置（可选，支持 OpenAI / DeepSeek / 通义千问等）
                </div>
                <span
                  className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                    user.has_llm_key
                      ? 'bg-emerald-50 text-emerald-700'
                      : 'bg-slate-100 text-slate-600'
                  }`}
                >
                  {user.has_llm_key ? '已配置外部 API Key' : '当前使用内置智能引擎'}
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">API Base URL</label>
                  <input
                    type="text"
                    value={llmBaseUrl}
                    onChange={(e) => setLlmBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="w-full px-3 py-2 text-xs font-mono border border-slate-200 rounded-lg"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">模型名称</label>
                  <input
                    type="text"
                    value={llmModel}
                    onChange={(e) => setLlmModel(e.target.value)}
                    placeholder="gpt-4o-mini / deepseek-chat"
                    className="w-full px-3 py-2 text-xs font-mono border border-slate-200 rounded-lg"
                  />
                </div>
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="block text-xs font-medium text-slate-600">
                    API Key（留空表示保持原有设置不变）
                  </label>
                  {user.has_llm_key && (
                    <button
                      type="button"
                      onClick={handleClearApiKey}
                      disabled={savingProfile}
                      className="text-[11px] text-rose-600 hover:text-rose-800 font-medium underline disabled:opacity-50"
                    >
                      清除个人 Key
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Key className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-2.5" />
                  <input
                    type="password"
                    value={llmApiKey}
                    onChange={(e) => setLlmApiKey(e.target.value)}
                    placeholder={user.has_llm_key ? '••••••••（已配置，输入新值可覆盖）' : 'sk-...'}
                    className="w-full pl-8 pr-3 py-2 text-xs font-mono border border-slate-200 rounded-lg"
                  />
                </div>
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={savingProfile}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shadow-sm disabled:opacity-60"
              >
                <Save className="w-4 h-4" />
                {savingProfile ? '保存中...' : '保存个人资料'}
              </button>
            </div>
          </form>

          {/* 修改密码 */}
          <form
            onSubmit={handleChangePassword}
            className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-4 h-fit"
          >
            <div className="flex items-center gap-2 font-bold text-sm text-slate-800 pb-3 border-b border-slate-100">
              <Lock className="w-4 h-4 text-indigo-600" />
              修改登录密码
            </div>

            {pwMsg && (
              <div className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 px-3 py-2 rounded-lg">
                {pwMsg}
              </div>
            )}
            {pwErr && (
              <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 px-3 py-2 rounded-lg">
                {pwErr}
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">原密码</label>
              <input
                type="password"
                required
                value={oldPassword}
                onChange={(e) => setOldPassword(e.target.value)}
                className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">新密码</label>
              <input
                type="password"
                required
                minLength={6}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="至少 6 位"
                className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">确认新密码</label>
              <input
                type="password"
                required
                minLength={6}
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className="w-full px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>

            <button
              type="submit"
              disabled={savingPw}
              className="w-full py-2 px-4 rounded-lg bg-slate-800 hover:bg-slate-900 text-white text-xs font-semibold transition disabled:opacity-60"
            >
              {savingPw ? '提交中...' : '更新密码'}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
