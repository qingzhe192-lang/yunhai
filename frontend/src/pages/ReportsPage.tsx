import React, { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  BarChart3,
  Clock,
  Database,
  Download,
  FileText,
  Trash2,
} from 'lucide-react';
import { reportApi } from '../api/client';
import { EChartRenderer } from '../components/EChartRenderer';
import type { ReportDetail, ReportSummary } from '../types';

export const ReportsPage: React.FC<{ initialReportId?: number | null }> = ({
  initialReportId,
}) => {
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(initialReportId ?? null);
  const [detail, setDetail] = useState<ReportDetail | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const loadList = async () => {
    setLoadingList(true);
    try {
      const data = await reportApi.list();
      setReports(data);
      if (initialReportId && data.some((r) => r.id === initialReportId)) {
        setSelectedId(initialReportId);
      } else if (!selectedId && data.length > 0) {
        setSelectedId(data[0].id);
      }
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    loadList();
  }, [initialReportId]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    reportApi
      .detail(selectedId)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  const handleDelete = async (id: number) => {
    if (!confirm('确认删除这份分析报告吗？')) return;
    await reportApi.remove(id);
    const next = reports.filter((r) => r.id !== id);
    setReports(next);
    if (selectedId === id) {
      setSelectedId(next[0]?.id ?? null);
    }
  };

  return (
    <div className="h-full flex overflow-hidden">
      {/* 左侧历史报告列表 */}
      <div className="w-80 border-r border-slate-200 bg-white flex flex-col shrink-0">
        <div className="px-4 py-3.5 border-b border-slate-200">
          <h2 className="text-sm font-bold text-slate-900 flex items-center gap-2">
            <FileText className="w-4 h-4 text-indigo-600" />
            历史分析报告 ({reports.length})
          </h2>
          <p className="text-[11px] text-slate-500 mt-0.5">
            支持在线图文复盘与导出 Markdown 归档
          </p>
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-2">
          {loadingList ? (
            <div className="text-center py-8 text-xs text-slate-400">正在加载报告历史...</div>
          ) : reports.length === 0 ? (
            <div className="text-center py-12 px-4 text-xs text-slate-400">
              暂无历史报告。请先在「AI 分析工作台」完成分析后点击「生成分析报告」。
            </div>
          ) : (
            reports.map((rep) => {
              const active = rep.id === selectedId;
              return (
                <div
                  key={rep.id}
                  onClick={() => setSelectedId(rep.id)}
                  className={`cursor-pointer rounded-xl border p-3 transition ${
                    active
                      ? 'border-indigo-500 bg-indigo-50/50'
                      : 'border-slate-200 hover:border-indigo-300 bg-white'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-xs font-bold text-slate-800 line-clamp-2 leading-snug">
                      {rep.title}
                    </h3>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(rep.id);
                      }}
                      className="p-1 text-slate-400 hover:text-rose-600 rounded shrink-0"
                      title="删除报告"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                    <span className="inline-flex items-center gap-1">
                      <Database className="w-3 h-3" />
                      {rep.dataset_name}
                    </span>
                    <span>•</span>
                    <span>{rep.turn_count} 轮 / {rep.chart_count} 图</span>
                  </div>
                  <div className="mt-1 flex items-center gap-1 text-[10px] text-slate-400">
                    <Clock className="w-3 h-3" />
                    {new Date(rep.created_at).toLocaleString()}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 右侧报告正文与内嵌图表 */}
      <div className="flex-1 overflow-y-auto bg-slate-50 p-6">
        {loadingDetail ? (
          <div className="text-center py-20 text-xs text-slate-400">正在加载报告内容...</div>
        ) : !detail ? (
          <div className="h-full flex flex-col items-center justify-center text-slate-400 text-sm">
            <FileText className="w-10 h-10 mb-2 text-slate-300" />
            请在左侧选择一份分析报告查看详情
          </div>
        ) : (
          <div className="max-w-4xl mx-auto space-y-6">
            {/* 操作栏 */}
            <div className="rounded-xl border border-slate-200 bg-white px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 shadow-sm">
              <div>
                <h1 className="text-base font-bold text-slate-900">{detail.title}</h1>
                <div className="text-xs text-slate-500 mt-0.5">
                  数据集：{detail.dataset_name} · 生成时间：{new Date(detail.created_at).toLocaleString()}
                </div>
              </div>
              <button
                onClick={() => reportApi.downloadMarkdown(detail.id, detail.title)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shadow-sm"
              >
                <Download className="w-4 h-4" />
                导出 Markdown
              </button>
            </div>

            {/* 嵌入式核心图表集 */}
            {detail.charts && detail.charts.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
                <div className="flex items-center gap-2 text-sm font-bold text-slate-800 pb-2 border-b border-slate-100">
                  <BarChart3 className="w-4 h-4 text-indigo-600" />
                  核心可视化图表汇总（共 {detail.charts.length} 张）
                </div>
                <div className="grid grid-cols-1 gap-5">
                  {detail.charts.map((c, idx) => (
                    <div key={idx} className="rounded-xl border border-slate-100 bg-slate-50/50 p-4">
                      <div className="text-xs font-bold text-slate-700 mb-2">{c.title}</div>
                      <EChartRenderer chart={c.chart} height={260} />
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Markdown 报告正文 */}
            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm markdown-body">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {detail.content_markdown}
              </ReactMarkdown>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
