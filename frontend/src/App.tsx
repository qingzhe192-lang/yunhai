import React, { useEffect, useState } from 'react';
import {
  BarChart3,
  Database,
  FileText,
  GitMerge,
  LogOut,
  Sparkles,
  User as UserIcon,
} from 'lucide-react';
import { authApi, datasetApi, getToken, setToken } from './api/client';
import { DatasetsPage } from './pages/DatasetsPage';
import { LoginPage } from './pages/LoginPage';
import { ModelingPage } from './pages/ModelingPage';
import { ProfilePage } from './pages/ProfilePage';
import { ReportsPage } from './pages/ReportsPage';
import { WorkspacePage } from './pages/WorkspacePage';
import type { DatasetSummary, User } from './types';

type NavTab = 'workspace' | 'datasets' | 'modeling' | 'reports' | 'profile';

export function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [activeTab, setActiveTab] = useState<NavTab>('workspace');
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [targetDatasetId, setTargetDatasetId] = useState<number | null>(null);
  const [targetReportId, setTargetReportId] = useState<number | null>(null);
  const [viewDatasetId, setViewDatasetId] = useState<number | null>(null);

  const loadDatasets = async () => {
    const list = await datasetApi.list();
    setDatasets(list);
  };

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setCheckingAuth(false);
      return;
    }
    authApi
      .me()
      .then(async (u) => {
        setUser(u);
        await loadDatasets();
      })
      .catch(() => {
        setToken(null);
        setUser(null);
      })
      .finally(() => setCheckingAuth(false));
  }, []);

  const handleLoginSuccess = async (loggedUser: User) => {
    setUser(loggedUser);
    await loadDatasets();
    setActiveTab('workspace');
  };

  const handleLogout = () => {
    setToken(null);
    setUser(null);
    setDatasets([]);
    setTargetDatasetId(null);
    setViewDatasetId(null);
  };

  const selectForAnalysis = (id: number) => {
    setTargetDatasetId(id);
    setActiveTab('workspace');
  };

  if (checkingAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-sm text-slate-500">
        正在初始化 DataMind AI 平台...
      </div>
    );
  }

  if (!user) {
    return <LoginPage onSuccess={handleLoginSuccess} />;
  }

  const navItems: Array<{ id: NavTab; label: string; icon: React.ReactNode }> = [
    { id: 'workspace', label: 'AI 分析工作台', icon: <Sparkles className="w-4 h-4" /> },
    { id: 'datasets', label: '数据集中心', icon: <Database className="w-4 h-4" /> },
    { id: 'modeling', label: '多表关联与 DWD 建模', icon: <GitMerge className="w-4 h-4" /> },
    { id: 'reports', label: '分析报告历史', icon: <FileText className="w-4 h-4" /> },
    { id: 'profile', label: '个人与安全设置', icon: <UserIcon className="w-4 h-4" /> },
  ];

  return (
    <div className="h-screen flex flex-col bg-slate-50 overflow-hidden">
      {/* 顶部主导航栏 */}
      <header className="h-14 bg-slate-900 text-white px-5 flex items-center justify-between shrink-0 border-b border-slate-800">
        <div className="flex min-w-0 items-center gap-3 sm:gap-6">
          <div className="flex shrink-0 items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center">
              <BarChart3 className="w-5 h-5 text-white" />
            </div>
            <span className="hidden font-bold text-sm tracking-wide sm:inline">DataMind AI</span>
          </div>

          <nav className="flex min-w-0 items-center gap-1 overflow-x-auto whitespace-nowrap">
            {navItems.map((item) => (
              <button
                key={item.id}
                onClick={() => setActiveTab(item.id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                  activeTab === item.id
                    ? 'bg-indigo-600 text-white shadow-sm'
                    : 'text-slate-300 hover:text-white hover:bg-slate-800'
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
          </nav>
        </div>

        <div className="flex shrink-0 items-center gap-3">
          <button
            onClick={() => setActiveTab('profile')}
            className="flex items-center gap-2 px-2.5 py-1 rounded-lg hover:bg-slate-800 transition text-xs"
          >
            <div className="w-6 h-6 rounded-full bg-indigo-500 flex items-center justify-center font-bold text-[11px]">
              {(user.full_name || user.username).slice(0, 1).toUpperCase()}
            </div>
            <span className="hidden text-slate-200 sm:inline">{user.full_name || user.username}</span>
          </button>
          <button
            onClick={handleLogout}
            className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-rose-400 px-2 py-1 rounded-lg hover:bg-slate-800 transition"
            title="退出登录"
          >
            <LogOut className="w-3.5 h-3.5" />
            退出
          </button>
        </div>
      </header>

      {/* 主内容区 */}
      <main className="flex-1 min-h-0 overflow-hidden">
        {activeTab === 'workspace' && (
          <WorkspacePage
            datasets={datasets}
            initialDatasetId={targetDatasetId}
            onReportGenerated={(repId) => {
              setTargetReportId(repId);
              setActiveTab('reports');
            }}
          />
        )}
        {activeTab === 'datasets' && (
          <DatasetsPage
            datasets={datasets}
            initialDatasetId={viewDatasetId}
            onRefresh={loadDatasets}
            onOpenModeling={() => setActiveTab('modeling')}
            onSelectForAnalysis={selectForAnalysis}
          />
        )}
        {activeTab === 'modeling' && (
          <ModelingPage
            user={user}
            onUserUpdated={setUser}
            onDatasetCreated={(ds) => setDatasets((list) => [...list, ds])}
            onSelectForAnalysis={selectForAnalysis}
            onViewDataset={(id) => {
              setViewDatasetId(id);
              setActiveTab('datasets');
            }}
          />
        )}
        {activeTab === 'reports' && <ReportsPage initialReportId={targetReportId} />}
        {activeTab === 'profile' && <ProfilePage user={user} onUserUpdated={setUser} />}
      </main>
    </div>
  );
}

export default App;
