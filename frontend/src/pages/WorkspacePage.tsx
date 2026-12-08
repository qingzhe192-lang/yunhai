import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Archive,
  ArchiveRestore,
  CheckCircle2,
  Database,
  Edit3,
  FilePlus2,
  FileText,
  Loader2,
  MessageSquare,
  Plus,
  Search,
  Send,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { analysisApi, datasetApi, reportApi, sessionApi } from '../api/client';
import { TurnView } from '../components/TurnView';
import type {
  AnalysisTurn,
  DatasetDetail,
  DatasetSummary,
  SessionSummary,
} from '../types';

interface Props {
  datasets: DatasetSummary[];
  initialDatasetId?: number | null;
  onReportGenerated: (reportId: number) => void;
}

export const WorkspacePage: React.FC<Props> = ({
  datasets,
  initialDatasetId,
  onReportGenerated,
}) => {
  const [selectedDatasetId, setSelectedDatasetId] = useState<number>(
    initialDatasetId || datasets[0]?.id || 0
  );
  const [datasetDetail, setDatasetDetail] = useState<DatasetDetail | null>(null);
  const [showSchemaModal, setShowSchemaModal] = useState(false);

  // 会话列表与归档筛选
  const [showArchivedTab, setShowArchivedTab] = useState(false);
  const [sessionKeyword, setSessionKeyword] = useState('');
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<number | null>(null);
  const [turns, setTurns] = useState<AnalysisTurn[]>([]);
  const [editingSessionId, setEditingSessionId] = useState<number | null>(null);
  const [editingTitle, setEditingTitle] = useState('');

  // 输入与流式状态
  const [queryInput, setQueryInput] = useState('');
  const [simulateSqlError, setSimulateSqlError] = useState(false);
  const [running, setRunning] = useState(false);
  const [liveStage, setLiveStage] = useState('');
  const [liveTraces, setLiveTraces] = useState<Array<{ title: string; detail: string; duration_ms: number }>>([]);
  const [errorMsg, setErrorMsg] = useState('');
  const [generatingReport, setGeneratingReport] = useState(false);

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (initialDatasetId) {
      setSelectedDatasetId(initialDatasetId);
    } else if (!selectedDatasetId && datasets.length > 0) {
      setSelectedDatasetId(datasets[0].id);
    }
  }, [initialDatasetId, datasets]);

  useEffect(() => {
    if (!selectedDatasetId) return;
    datasetApi.detail(selectedDatasetId).then(setDatasetDetail).catch(() => {});
  }, [selectedDatasetId]);

  const loadSessions = async (archived = showArchivedTab) => {
    const list = await sessionApi.list(archived);
    setSessions(list);
  };

  useEffect(() => {
    loadSessions(showArchivedTab);
  }, [showArchivedTab]);

  const loadSessionTurns = async (sessionId: number) => {
    const detail = await sessionApi.detail(sessionId);
    setActiveSessionId(detail.id);
    setSelectedDatasetId(detail.dataset_id);
    setTurns(detail.turns);
  };

  const handleNewSession = () => {
    setActiveSessionId(null);
    setTurns([]);
    setErrorMsg('');
  };

  const handleRunAnalysis = async (customQuery?: string) => {
    const q = (customQuery ?? queryInput).trim();
    if (!q || !selectedDatasetId || running) return;

    setRunning(true);
    setErrorMsg('');
    setLiveStage('正在初始化 Agent 分析引擎...');
    setLiveTraces([]);
    if (!customQuery) {
      setQueryInput('');
    }

    let resolvedSessionId = activeSessionId;
    const controller = new AbortController();
    abortControllerRef.current = controller;

    try {
      const completedTurn = await analysisApi.runStream(
        {
          dataset_id: selectedDatasetId,
          session_id: activeSessionId,
          query: q,
          simulate_sql_error: simulateSqlError,
        },
        (event, data) => {
          if (event === 'session' && data.session_id) {
            resolvedSessionId = data.session_id;
            setActiveSessionId(data.session_id);
          } else if (event === 'stage' && data.title) {
            setLiveStage(data.title);
          } else if (event === 'trace') {
            setLiveTraces((prev) => [
              ...prev,
              {
                title: data.title,
                detail: data.detail,
                duration_ms: data.duration_ms || 0,
              },
            ]);
          }
        },
        controller.signal
      );

      setTurns((prev) => [...prev, completedTurn]);
      if (resolvedSessionId) {
        setActiveSessionId(resolvedSessionId);
      }
      await loadSessions(false);
      if (showArchivedTab) {
        setShowArchivedTab(false);
      }
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: 'smooth' }), 100);
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        setErrorMsg('已手动中止本次分析任务');
      } else {
        setErrorMsg(err.message || '分析执行失败');
      }
    } finally {
      abortControllerRef.current = null;
      setRunning(false);
      setLiveStage('');
    }
  };

  const handleCancelAnalysis = () => {
    abortControllerRef.current?.abort();
  };

  const handleSelectFollowup = (question: string, autoRun = false) => {
    if (autoRun) {
      handleRunAnalysis(question);
    } else {
      setQueryInput(question);
    }
  };

  const handleToggleArchive = async (sess: SessionSummary) => {
    await sessionApi.update(sess.id, { is_archived: !sess.is_archived });
    if (activeSessionId === sess.id && !sess.is_archived) {
      setActiveSessionId(null);
      setTurns([]);
    }
    await loadSessions(showArchivedTab);
  };

  const handleSaveRename = async (sessId: number) => {
    if (!editingTitle.trim()) return;
    await sessionApi.update(sessId, { title: editingTitle.trim() });
    setEditingSessionId(null);
    await loadSessions(showArchivedTab);
  };

  const handleDeleteSession = async (sessId: number) => {
    if (!confirm('确认删除该分析会话及全部轮次记录？')) return;
    await sessionApi.remove(sessId);
    if (activeSessionId === sessId) {
      setActiveSessionId(null);
      setTurns([]);
    }
    await loadSessions(showArchivedTab);
  };

  const handleGenerateReport = async () => {
    if (!activeSessionId || turns.length === 0 || generatingReport) return;
    setGeneratingReport(true);
    try {
      const rep = await reportApi.generate(activeSessionId);
      onReportGenerated(rep.id);
    } catch (err: any) {
      alert(err.message || '生成报告失败');
    } finally {
      setGeneratingReport(false);
    }
  };

  const activeDataset = datasets.find((d) => d.id === selectedDatasetId);
  const filteredSessions = sessionKeyword.trim()
    ? sessions.filter(
        (s) =>
          s.title.toLowerCase().includes(sessionKeyword.trim().toLowerCase()) ||
          s.dataset_name.toLowerCase().includes(sessionKeyword.trim().toLowerCase())
      )
    : sessions;

  return (
    <div className="h-full flex overflow-hidden">
      {/* 左侧多轮会话与归档管理栏 */}
      <aside className="w-72 border-r border-slate-200 bg-white flex flex-col shrink-0">
        <div className="p-3 border-b border-slate-200 space-y-2.5">
          <button
            onClick={handleNewSession}
            className="w-full flex items-center justify-center gap-2 py-2 px-3 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shadow-sm transition"
          >
            <Plus className="w-4 h-4" />
            新建专题分析会话
          </button>

          <div className="grid grid-cols-2 rounded-lg bg-slate-100 p-0.5 text-xs">
            <button
              onClick={() => setShowArchivedTab(false)}
              className={`py-1.5 rounded-md font-medium transition ${
                !showArchivedTab ? 'bg-white text-indigo-600 shadow-sm' : 'text-slate-600'
              }`}
            >
              进行中会话
            </button>
            <button
              onClick={() => setShowArchivedTab(true)}
              className={`py-1.5 rounded-md font-medium transition ${
                showArchivedTab ? 'bg-white text-indigo-600 shadow-sm' : 'text-slate-600'
              }`}
            >
              已归档主题
            </button>
          </div>
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2" />
            <input
              type="text"
              value={sessionKeyword}
              onChange={(e) => setSessionKeyword(e.target.value)}
              placeholder="搜索会话标题或数据集..."
              className="w-full pl-8 pr-2.5 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-2.5 space-y-1.5">
          {filteredSessions.length === 0 ? (
            <div className="text-center py-10 px-3 text-xs text-slate-400">
              {sessionKeyword.trim()
                ? '未找到匹配的会话'
                : showArchivedTab
                  ? '暂无已归档的分析会话'
                  : '暂无会话，在右侧输入问题即可自动创建'}
            </div>
          ) : (
            filteredSessions.map((s) => {
              const active = s.id === activeSessionId;
              return (
                <div
                  key={s.id}
                  onClick={() => loadSessionTurns(s.id)}
                  className={`group cursor-pointer rounded-xl border p-2.5 transition ${
                    active
                      ? 'border-indigo-500 bg-indigo-50/60'
                      : 'border-transparent hover:border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  {editingSessionId === s.id ? (
                    <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="text"
                        value={editingTitle}
                        onChange={(e) => setEditingTitle(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && handleSaveRename(s.id)}
                        className="flex-1 px-2 py-1 text-xs border border-indigo-300 rounded bg-white"
                        autoFocus
                      />
                      <button
                        onClick={() => handleSaveRename(s.id)}
                        className="px-2 py-1 text-[11px] bg-indigo-600 text-white rounded"
                      >
                        存
                      </button>
                    </div>
                  ) : (
                    <>
                      <div className="flex items-start justify-between gap-1.5">
                        <div className="flex items-start gap-1.5 min-w-0">
                          <MessageSquare className="w-3.5 h-3.5 text-indigo-500 shrink-0 mt-0.5" />
                          <span className="text-xs font-semibold text-slate-800 line-clamp-2">
                            {s.title}
                          </span>
                        </div>
                        <div
                          className="hidden group-hover:flex items-center gap-0.5 shrink-0"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            onClick={() => {
                              setEditingSessionId(s.id);
                              setEditingTitle(s.title);
                            }}
                            className="p-1 text-slate-400 hover:text-indigo-600 rounded"
                            title="重命名"
                          >
                            <Edit3 className="w-3 h-3" />
                          </button>
                          <button
                            onClick={() => handleToggleArchive(s)}
                            className="p-1 text-slate-400 hover:text-amber-600 rounded"
                            title={s.is_archived ? '取消归档' : '归档主题'}
                          >
                            {s.is_archived ? (
                              <ArchiveRestore className="w-3 h-3" />
                            ) : (
                              <Archive className="w-3 h-3" />
                            )}
                          </button>
                          <button
                            onClick={() => handleDeleteSession(s.id)}
                            className="p-1 text-slate-400 hover:text-rose-600 rounded"
                            title="删除会话"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      </div>
                      <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                        <span className="truncate max-w-[140px]">{s.dataset_name}</span>
                        <span>{s.turn_count} 轮</span>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </aside>

      {/* 右侧主分析工作区 */}
      <div className="flex-1 flex flex-col bg-slate-50 min-w-0 overflow-hidden">
        {/* 顶部工具栏：选择数据集 + 表结构速览 + 生成报告 */}
        <div className="px-5 py-3 bg-white border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-3 flex-wrap">
            <div className="flex items-center gap-2">
              <Database className="w-4 h-4 text-indigo-600" />
              <span className="text-xs font-semibold text-slate-600">当前数据集:</span>
              <select
                aria-label="当前数据集"
                value={selectedDatasetId}
                disabled={turns.length > 0}
                onChange={(e) => setSelectedDatasetId(Number(e.target.value))}
                className="text-xs font-semibold text-slate-800 bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:opacity-70"
                title={turns.length > 0 ? '已有轮次的会话锁定原数据集，如需切换请新建会话' : ''}
              >
                {datasets.map((ds) => (
                  <option key={ds.id} value={ds.id}>
                    {ds.name} ({ds.table_count}表 / {ds.row_count}行)
                  </option>
                ))}
              </select>
            </div>

            <button
              onClick={() => setShowSchemaModal(true)}
              className="text-xs text-indigo-600 hover:text-indigo-800 bg-indigo-50 hover:bg-indigo-100 px-2.5 py-1.5 rounded-lg font-medium transition"
            >
              查看字段 Schema
            </button>
          </div>

          <div className="flex items-center gap-2">
            {activeSessionId && turns.length > 0 && (
              <>
                <button
                  onClick={() => {
                    const current = sessions.find((s) => s.id === activeSessionId);
                    if (current) handleToggleArchive(current);
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700"
                >
                  <Archive className="w-3.5 h-3.5" />
                  {showArchivedTab ? '取消归档' : '归档此会话'}
                </button>
                <button
                  onClick={handleGenerateReport}
                  disabled={generatingReport}
                  className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold shadow-sm disabled:opacity-60"
                >
                  <FileText className="w-3.5 h-3.5" />
                  {generatingReport ? '正在生成报告...' : '生成分析报告'}
                </button>
              </>
            )}
          </div>
        </div>

        {/* 中央对话与结果展示区 */}
        <div className="flex-1 overflow-y-auto p-5 space-y-6">
          {turns.length === 0 && !running ? (
            <div className="max-w-3xl mx-auto py-8 space-y-6">
              <div className="rounded-2xl border border-indigo-100 bg-white p-6 shadow-sm text-center space-y-3">
                <div className="w-12 h-12 rounded-2xl bg-indigo-50 text-indigo-600 flex items-center justify-center mx-auto">
                  <Sparkles className="w-6 h-6" />
                </div>
                <h2 className="text-lg font-bold text-slate-900">
                  {activeDataset?.name || '请选择数据集'} — AI 智能分析就绪
                </h2>
                <p className="text-xs text-slate-500 max-w-xl mx-auto leading-relaxed">
                  {activeDataset?.description}
                </p>
              </div>

              {activeDataset?.sample_questions && activeDataset.sample_questions.length > 0 && (
                <div className="space-y-2.5">
                  <div className="text-xs font-semibold text-slate-600 flex items-center gap-1.5">
                    <FilePlus2 className="w-3.5 h-3.5 text-indigo-600" />
                    推荐分析切入点（点击立即执行）：
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    {activeDataset.sample_questions.map((sq, i) => (
                      <button
                        key={i}
                        onClick={() => handleRunAnalysis(sq)}
                        className="text-left p-3.5 rounded-xl border border-slate-200 bg-white hover:border-indigo-400 hover:bg-indigo-50/40 transition shadow-sm text-xs text-slate-700 font-medium leading-relaxed"
                      >
                        {sq}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="max-w-5xl mx-auto space-y-8">
              {turns.map((turn) => (
                <TurnView
                  key={turn.id}
                  turn={turn}
                  onSelectFollowup={handleSelectFollowup}
                />
              ))}

              {/* 实时 SSE Agent 执行追踪进度面板 */}
              {running && (
                <div className="rounded-xl border border-indigo-200 bg-white p-5 shadow-sm space-y-3">
                  <div className="flex items-center gap-2.5 text-sm font-bold text-indigo-700">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>{liveStage || 'Agent 正在分析处理...'}</span>
                  </div>
                  {liveTraces.length > 0 && (
                    <div className="space-y-1.5 pl-2 border-l-2 border-indigo-200">
                      {liveTraces.map((tr, i) => (
                        <div key={i} className="flex items-center justify-between text-xs text-slate-600">
                          <span className="flex items-center gap-1.5">
                            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                            <strong className="text-slate-800">{tr.title}</strong>
                            <span className="text-slate-400 hidden sm:inline">— {tr.detail}</span>
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">{tr.duration_ms}ms</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {errorMsg && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 text-rose-700 px-4 py-3 text-xs">
                  {errorMsg}
                </div>
              )}

              <div ref={bottomRef} />
            </div>
          )}
        </div>

        {/* 底部自然语言输入区 */}
        <div className="p-4 bg-white border-t border-slate-200 shrink-0">
          <div className="max-w-5xl mx-auto space-y-2">
            <div className="flex items-center justify-between text-[11px] text-slate-500">
              <div className="flex items-center gap-3">
                <span className="inline-flex items-center gap-1">
                  <Activity className="w-3.5 h-3.5 text-indigo-500" />
                  支持多轮追问记忆 · AST 安全校验 · 自动图表推荐
                </span>
              </div>
              <label className="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-600 hover:text-indigo-600">
                <input
                  type="checkbox"
                  checked={simulateSqlError}
                  onChange={(e) => setSimulateSqlError(e.target.checked)}
                  className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                <Wrench className="w-3 h-3 text-amber-500" />
                <span>演示 SQL 失败自动纠错</span>
              </label>
            </div>

            <div className="flex items-end gap-2">
              <textarea
                rows={2}
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleRunAnalysis();
                  }
                }}
                placeholder="用自然语言输入您的分析目标，例如：分析2025年各月销售额和净利润趋势，或点击上方推荐追问..."
                className="flex-1 resize-none rounded-xl border border-slate-200 bg-slate-50/70 focus:bg-white px-4 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
              {running ? (
                <button
                  onClick={handleCancelAnalysis}
                  className="h-[62px] px-5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-sm font-semibold shadow-sm inline-flex items-center gap-2 transition"
                >
                  <Square className="w-4 h-4 fill-current" />
                  中止
                </button>
              ) : (
                <button
                  onClick={() => handleRunAnalysis()}
                  disabled={!queryInput.trim()}
                  className="h-[62px] px-5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold shadow-sm inline-flex items-center gap-2 transition disabled:opacity-50"
                >
                  <Send className="w-4 h-4" />
                  分析
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Schema 速览弹窗 */}
      {showSchemaModal && datasetDetail && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-3xl w-full max-h-[80vh] flex flex-col shadow-2xl overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">
                {datasetDetail.name} — 表结构详情
              </h3>
              <button
                onClick={() => setShowSchemaModal(false)}
                className="p-1 text-slate-400 hover:text-slate-700 rounded"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-4">
              {datasetDetail.schema_info.map((tbl) => (
                <div key={tbl.table_name} className="rounded-xl border border-slate-200 p-3.5">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-xs font-bold text-indigo-700 font-mono">
                      {tbl.table_name}
                    </span>
                    <span className="text-[11px] text-slate-400">{tbl.row_count} 行</span>
                  </div>
                  <p className="text-xs text-slate-500 mb-2.5">{tbl.description}</p>
                  <div className="flex flex-wrap gap-1.5">
                    {tbl.columns.map((c) => (
                      <span
                        key={c.name}
                        className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-700"
                        title={c.description}
                      >
                        <strong className="font-mono">{c.name}</strong>
                        {c.description ? ` (${c.description})` : ''}
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
