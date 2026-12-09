import React, { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  BarChart3,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Code2,
  Compass,
  Copy,
  Cpu,
  Database,
  Download,
  Lightbulb,
  ListChecks,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Table2,
  XCircle,
} from 'lucide-react';
import type { AnalysisTurn, ExecutedStep } from '../types';
import { EChartRenderer } from './EChartRenderer';

interface Props {
  turn: AnalysisTurn;
  onSelectFollowup: (question: string, autoRun?: boolean) => void;
}

const CHART_TYPE_LABELS: Record<string, string> = {
  line: '折线图',
  area: '面积图',
  bar: '柱状图',
  horizontal_bar: '条形图',
  pie: '环形饼图',
  scatter: '散点图',
  kpi: '指标卡',
  table: '数据表',
};

const StepBlock: React.FC<{ step: ExecutedStep }> = ({ step }) => {
  const [viewMode, setViewMode] = useState<'chart' | 'table'>(
    step.chart?.recommended_type === 'table' ? 'table' : 'chart'
  );
  const [chartType, setChartType] = useState<string>(
    step.chart?.recommended_type || 'bar'
  );
  const [showSqlDetails, setShowSqlDetails] = useState<boolean>(
    step.auto_repaired || !step.execution_success
  );
  const [copiedSql, setCopiedSql] = useState(false);

  const handleCopySql = async () => {
    try {
      await navigator.clipboard.writeText(step.final_sql || '');
      setCopiedSql(true);
      setTimeout(() => setCopiedSql(false), 1800);
    } catch {
      // ignore
    }
  };

  const handleExportCsv = () => {
    if (!step.columns?.length || !step.rows?.length) return;
    const escapeCell = (val: unknown) => {
      const s = val === null || val === undefined ? '' : String(val);
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const header = step.columns.map(escapeCell).join(',');
    const body = step.rows.map((r) => step.columns.map((c) => escapeCell(r[c])).join(',')).join('\r\n');
    const csvBlob = new Blob(['\uFEFF' + header + '\r\n' + body], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(csvBlob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${step.title || `step_${step.step_id}`}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const availableCharts = Array.from(
    new Set([
      step.chart?.recommended_type || 'bar',
      ...(step.chart?.alternatives || ['bar', 'line', 'horizontal_bar', 'pie']),
    ])
  ).filter((t) => t !== 'table');

  return (
    <div className="rounded-xl border border-slate-200 bg-white overflow-hidden shadow-sm">
      {/* 步骤头 */}
      <div className="px-4 py-3 bg-slate-50/80 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex items-center justify-center w-6 h-6 rounded-full bg-indigo-600 text-white text-xs font-bold">
            {step.step_id}
          </span>
          <div>
            <h4 className="text-sm font-semibold text-slate-800">{step.title}</h4>
            {step.goal && <p className="text-xs text-slate-500">{step.goal}</p>}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* SQL 安全校验状态 */}
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium ${
              step.validation?.passed
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                : 'bg-rose-50 text-rose-700 border border-rose-200'
            }`}
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            {step.validation?.passed ? '安全校验通过' : '安全拦截'}
          </span>

          {/* 自动纠错徽章 */}
          {step.auto_repaired && (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-amber-50 text-amber-700 border border-amber-200">
              <RefreshCw className="w-3.5 h-3.5" />
              自动纠错 ({step.attempts?.length || 2} 次尝试)
            </span>
          )}

          {/* 执行状态 */}
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium ${
              step.execution_success
                ? 'bg-sky-50 text-sky-700 border border-sky-200'
                : 'bg-rose-50 text-rose-700 border border-rose-200'
            }`}
          >
            {step.execution_success ? (
              <>
                <CheckCircle2 className="w-3.5 h-3.5" />
                {step.rows?.length || 0} 行
              </>
            ) : (
              <>
                <XCircle className="w-3.5 h-3.5" />
                执行失败
              </>
            )}
          </span>

          <button
            onClick={() => setShowSqlDetails((v) => !v)}
            className="inline-flex items-center gap-1 text-xs text-slate-600 hover:text-indigo-600 px-2 py-1 rounded-lg hover:bg-slate-100 transition"
          >
            <Code2 className="w-3.5 h-3.5" />
            SQL与校验
            {showSqlDetails ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {/* SQL 生成、安全校验与自动纠错详情 */}
      {showSqlDetails && (
        <div className="p-4 bg-slate-50/50 border-b border-slate-200 space-y-3">
          <div>
            <div className="flex items-center justify-between text-xs font-medium text-slate-600 mb-1.5">
              <span>最终执行 SQL（只读沙箱）</span>
              <div className="flex items-center gap-3">
                {step.validation?.auto_limited && (
                  <span className="text-amber-600">已自动注入 LIMIT 防溢出</span>
                )}
                <button
                  type="button"
                  onClick={handleCopySql}
                  className="inline-flex items-center gap-1 text-slate-600 hover:text-indigo-600 bg-white border border-slate-200 px-2 py-0.5 rounded transition"
                >
                  {copiedSql ? (
                    <>
                      <Check className="w-3 h-3 text-emerald-600" />
                      <span className="text-emerald-600">已复制</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3 h-3" />
                      <span>复制 SQL</span>
                    </>
                  )}
                </button>
              </div>
            </div>
            <pre className="bg-slate-900 text-slate-100 p-3 rounded-lg text-xs font-mono overflow-x-auto leading-relaxed">
              {step.final_sql}
            </pre>
          </div>

          {/* 安全校验明细 */}
          {step.validation?.checks && (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
              {step.validation.checks.map((chk, idx) => (
                <div
                  key={idx}
                  className={`px-2.5 py-2 rounded-lg border text-xs ${
                    chk.passed
                      ? 'bg-white border-emerald-200/80 text-slate-700'
                      : 'bg-rose-50 border-rose-200 text-rose-800'
                  }`}
                >
                  <div className="font-semibold flex items-center gap-1">
                    {chk.passed ? (
                      <CheckCircle2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                    ) : (
                      <XCircle className="w-3.5 h-3.5 text-rose-600 shrink-0" />
                    )}
                    {chk.rule}
                  </div>
                  <div className="text-[11px] text-slate-500 mt-0.5 truncate" title={chk.detail}>
                    {chk.detail}
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* 失败自动纠错尝试记录 */}
          {step.attempts && step.attempts.length > 1 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 space-y-2">
              <div className="text-xs font-semibold text-amber-800 flex items-center gap-1.5">
                <RefreshCw className="w-3.5 h-3.5" />
                SQL 执行失败自动纠错轨迹（共 {step.attempts.length} 轮）
              </div>
              <div className="space-y-2">
                {step.attempts.map((att) => (
                  <div
                    key={att.attempt}
                    className="rounded-md bg-white border border-amber-100 p-2.5 text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-700">
                        第 {att.attempt} 次尝试
                      </span>
                      <span
                        className={
                          att.execution_success ? 'text-emerald-600 font-medium' : 'text-rose-600 font-medium'
                        }
                      >
                        {att.execution_success ? `成功 (${att.exec_ms}ms)` : '失败'}
                      </span>
                    </div>
                    {att.error && (
                      <div className="text-rose-600 bg-rose-50 px-2 py-1 rounded">
                        报错：{att.error}
                      </div>
                    )}
                    {att.repair_applied && (
                      <div className="text-amber-700 bg-amber-50 px-2 py-1 rounded">
                        自动纠错策略：{att.repair_reason}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* 查询结果摘要压缩提示条 */}
      {step.execution_success && step.result_summary && (
        <div className="px-4 py-2.5 bg-indigo-50/40 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2 text-slate-600">
            <Cpu className="w-3.5 h-3.5 text-indigo-600 shrink-0" />
            <span>
              <strong className="text-slate-800">摘要压缩：</strong>
              {step.result_summary.row_count} 行 × {step.result_summary.col_count} 列
              {step.result_summary.compression_ratio > 0 && (
                <span className="ml-1.5 text-indigo-600 font-medium">
                  (Token 体积压缩 {step.result_summary.compression_ratio}%)
                </span>
              )}
            </span>
          </div>
          {step.chart?.reason && viewMode === 'chart' && (
            <div className="text-slate-500 truncate max-w-xl" title={step.chart.reason}>
              推荐理由：{step.chart.reason}
            </div>
          )}
        </div>
      )}

      {/* 结果图表 / 数据表格切换区 */}
      <div className="p-4">
        {!step.execution_success ? (
          <div className="flex items-center gap-2 text-sm text-rose-600 bg-rose-50 border border-rose-200 rounded-lg p-3">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>查询未能成功执行：{step.error}</span>
          </div>
        ) : step.rows.length === 0 ? (
          <div className="text-center py-8 text-sm text-slate-500">当前查询条件返回 0 条记录</div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
                <button
                  onClick={() => setViewMode('chart')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition ${
                    viewMode === 'chart'
                      ? 'bg-white text-indigo-600 shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <BarChart3 className="w-3.5 h-3.5" />
                  智能图表
                </button>
                <button
                  onClick={() => setViewMode('table')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium transition ${
                    viewMode === 'table'
                      ? 'bg-white text-indigo-600 shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <Table2 className="w-3.5 h-3.5" />
                  结果表格 ({step.rows.length})
                </button>
              </div>

              <div className="flex items-center gap-2 flex-wrap">
                {viewMode === 'chart' && availableCharts.length > 0 && (
                  <div className="flex items-center gap-1 flex-wrap">
                    <span className="text-xs text-slate-400 mr-1">图表切换:</span>
                    {availableCharts.map((ct) => (
                      <button
                        key={ct}
                        onClick={() => setChartType(ct)}
                        className={`px-2 py-0.5 rounded text-xs transition ${
                          chartType === ct
                            ? 'bg-indigo-600 text-white font-medium'
                            : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                        }`}
                      >
                        {CHART_TYPE_LABELS[ct] || ct}
                      </button>
                    ))}
                  </div>
                )}
                <button
                  type="button"
                  onClick={handleExportCsv}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-slate-200 bg-white hover:bg-slate-50 text-xs text-slate-600 hover:text-indigo-600 transition"
                  title="将当前步骤查询结果导出为 CSV 文件"
                >
                  <Download className="w-3.5 h-3.5" />
                  导出 CSV
                </button>
              </div>
            </div>

            {viewMode === 'chart' ? (
              <EChartRenderer chart={step.chart} chartTypeOverride={chartType} height={300} />
            ) : (
              <div className="overflow-x-auto max-h-80 border border-slate-200 rounded-lg">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 sticky top-0">
                    <tr>
                      {step.columns.map((col) => (
                        <th
                          key={col}
                          className="px-3 py-2 text-left font-semibold text-slate-600 whitespace-nowrap"
                        >
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {step.rows.map((row, rIdx) => (
                      <tr key={rIdx} className="hover:bg-slate-50">
                        {step.columns.map((col) => (
                          <td
                            key={col}
                            className="px-3 py-2 text-slate-700 whitespace-nowrap"
                          >
                            {row[col] === null || row[col] === undefined ? '-' : String(row[col])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};

export const TurnView: React.FC<Props> = ({ turn, onSelectFollowup }) => {
  const [showTrace, setShowTrace] = useState(false);

  return (
    <div className="space-y-4">
      {/* 用户自然语言问题气泡 */}
      <div className="flex justify-end">
        <div className="max-w-3xl rounded-2xl rounded-tr-sm bg-indigo-600 text-white px-4 py-3 shadow-sm">
          <div className="flex items-center gap-2 text-[11px] text-indigo-100 mb-1">
            <span>第 {turn.turn_index} 轮分析目标</span>
            <span>•</span>
            <span className="inline-flex items-center gap-1">
              <Clock className="w-3 h-3" />
              {(turn.duration_ms / 1000).toFixed(2)}s
            </span>
          </div>
          <p className="text-sm font-medium leading-relaxed">{turn.user_query}</p>
        </div>
      </div>

      {/* Agent 响应主体 */}
      <div className="space-y-3.5">
        {/* 写操作安全拦截红卡 / 缺字段拒答橙卡 */}
        {turn.status === 'refused_write_operation' && (
          <div className="rounded-xl border border-rose-200 bg-rose-50/80 p-4 shadow-sm space-y-2">
            <div className="flex items-center gap-2 text-sm font-bold text-rose-800">
              <XCircle className="w-4 h-4 text-rose-600 shrink-0" />
              安全策略拦截 · 本平台仅支持只读数据分析
            </div>
            <p className="text-xs text-rose-700 leading-relaxed">
              {turn.intent?.refusal_reason || '已拒绝删除、修改或覆盖源数据的写操作请求，未执行任何 SQL。'}
            </p>
          </div>
        )}

        {turn.status === 'refused_missing_fields' && (
          <div className="rounded-xl border border-amber-300 bg-amber-50/80 p-4 shadow-sm space-y-2.5">
            <div className="flex items-center gap-2 text-sm font-bold text-amber-900">
              <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
              数据字段缺失 · 已拒绝直接计算（不伪造代理指标）
            </div>
            <p className="text-xs text-amber-800 leading-relaxed">
              {turn.intent?.refusal_reason}
            </p>
            {turn.intent?.missing_fields && turn.intent.missing_fields.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <span className="text-[11px] font-semibold text-amber-900">缺失字段：</span>
                {turn.intent.missing_fields.map((mf) => (
                  <span
                    key={mf}
                    className="px-2 py-0.5 rounded bg-white border border-amber-300 text-amber-800 text-[11px] font-medium"
                  >
                    {mf}
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        {turn.status === 'needs_clarification' && (
          <div role="status" className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-4">
            <div className="flex items-center gap-2 text-sm font-bold text-amber-900">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              请确认分析口径
            </div>
            <p className="text-xs leading-relaxed text-amber-800">{turn.intent?.refusal_reason}</p>
          </div>
        )}

        {/* 1. 分析意图识别 & Agent 分析计划 */}
        {!['refused_write_operation', 'refused_missing_fields', 'needs_clarification'].includes(turn.status) && (
        <div className={`grid grid-cols-1 ${turn.plan?.length ? 'lg:grid-cols-2' : ''} gap-3`}>
          {/* 意图识别卡片 */}
          <div className="rounded-xl border border-indigo-100 bg-gradient-to-br from-indigo-50/60 via-white to-white p-4 shadow-sm">
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-2 text-xs font-bold text-indigo-700 uppercase tracking-wide">
                <Compass className="w-4 h-4" />
                分析意图识别
              </div>
              <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-indigo-100 text-indigo-700">
                {turn.intent?.intent_label || '智能分析'}
              </span>
            </div>
            <p className="text-xs text-slate-700 leading-relaxed mb-3">
              {turn.intent?.rewritten_goal}
            </p>
            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {(turn.intent?.metrics || []).map((m) => (
                <span key={m} className="px-2 py-0.5 rounded bg-sky-50 text-sky-700 border border-sky-200">
                  指标: {m}
                </span>
              ))}
              {(turn.intent?.dimensions || []).map((d) => (
                <span key={d} className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                  维度: {d}
                </span>
              ))}
              {turn.intent?.time_range && (
                <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-600">
                  范围: {turn.intent.time_range}
                </span>
              )}
            </div>
          </div>

          {/* Agent 分析计划卡片 */}
          {turn.plan && turn.plan.length > 0 && (
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-center justify-between mb-2.5">
              <div className="flex items-center gap-2 text-xs font-bold text-slate-700 uppercase tracking-wide">
                <ListChecks className="w-4 h-4 text-indigo-600" />
                Agent 自动分析计划
              </div>
              <span className="text-xs text-slate-400">共 {turn.plan?.length || 0} 步</span>
            </div>
            <div className="space-y-2">
              {(turn.plan || []).map((p) => (
                <div key={p.step_id} className="flex items-start gap-2.5 text-xs">
                  <span className="w-5 h-5 rounded-full bg-slate-100 text-indigo-700 font-bold flex items-center justify-center shrink-0 mt-0.5">
                    {p.step_id}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-slate-800 flex items-center gap-2 flex-wrap">
                      <span>{p.title}</span>
                      {p.tables?.length > 0 && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-normal text-slate-500 bg-slate-100 px-1.5 py-0.5 rounded">
                          <Database className="w-2.5 h-2.5" />
                          {p.tables.join(', ')}
                        </span>
                      )}
                    </div>
                    <div className="text-slate-500 text-[11px] truncate" title={p.goal}>
                      {p.goal}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
          )}
        </div>
        )}

        {/* 2. 分步 SQL 生成、安全校验、执行、图表与结果表格 */}
        {(turn.steps || []).map((step) => (
          <StepBlock key={step.step_id} step={step} />
        ))}

        {/* 3. AI 数据解读 & 推荐追问 */}
        <div className="rounded-xl border border-emerald-200/80 bg-gradient-to-br from-emerald-50/40 via-white to-white p-4 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-bold text-slate-800">
              <Sparkles className="w-4 h-4 text-emerald-600" />
              AI 深度数据解读
            </div>
            <button
              onClick={() => setShowTrace((v) => !v)}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-600 hover:text-indigo-800 bg-indigo-50 hover:bg-indigo-100 px-2.5 py-1 rounded-lg transition"
            >
              <Activity className="w-3.5 h-3.5" />
              Agent 步骤追踪 ({turn.trace?.length || 0})
              {showTrace ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            </button>
          </div>

          <div className="text-sm font-medium text-slate-800 leading-relaxed markdown-body [&>p]:mb-0">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {turn.overall_insight?.headline || ''}
            </ReactMarkdown>
          </div>

          {turn.overall_insight?.key_findings && turn.overall_insight.key_findings.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-xs font-semibold text-slate-600">核心数据发现：</div>
              <ul className="space-y-1 text-xs text-slate-700 list-disc pl-5">
                {turn.overall_insight.key_findings.map((f, i) => (
                  <li key={i} className="leading-relaxed [&>p]:mb-0 [&>p]:text-xs [&_code]:bg-slate-100 [&_code]:text-indigo-700 [&_code]:px-1 [&_code]:rounded">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{f}</ReactMarkdown>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {turn.overall_insight?.recommendations && turn.overall_insight.recommendations.length > 0 && (
            <div className="rounded-lg bg-amber-50/60 border border-amber-200/70 p-3 space-y-1">
              <div className="text-xs font-semibold text-amber-800 flex items-center gap-1.5">
                <Lightbulb className="w-3.5 h-3.5" />
                业务行动建议
              </div>
              <ul className="space-y-1 text-xs text-amber-900 list-disc pl-4">
                {turn.overall_insight.recommendations.map((r, i) => (
                  <li key={i} className="[&>p]:mb-0 [&>p]:text-xs [&>p]:text-amber-900 [&_code]:bg-amber-100 [&_code]:text-amber-900 [&_code]:px-1 [&_code]:rounded">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{r}</ReactMarkdown>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* 推荐追问胶囊 */}
          {turn.followups && turn.followups.length > 0 && (
            <div className="pt-2 border-t border-slate-100">
              <div className="text-xs font-semibold text-slate-500 mb-2">
                推荐追问（点击填入或直接分析）：
              </div>
              <div className="flex flex-wrap gap-2">
                {turn.followups.map((fq, idx) => (
                  <div
                    key={idx}
                    className="group inline-flex items-center rounded-full border border-indigo-200 bg-white hover:border-indigo-400 hover:bg-indigo-50/60 transition overflow-hidden"
                  >
                    <button
                      onClick={() => onSelectFollowup(fq, false)}
                      className="px-3 py-1.5 text-xs text-slate-700 group-hover:text-indigo-700 text-left"
                      title="填入下方输入框进行编辑"
                    >
                      {fq}
                    </button>
                    <button
                      onClick={() => onSelectFollowup(fq, true)}
                      className="px-2 py-1.5 bg-indigo-50 text-indigo-600 hover:bg-indigo-600 hover:text-white border-l border-indigo-100 transition"
                      title="直接作为下一轮追问执行"
                    >
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* 4. Agent 执行步骤全链路追踪面板 */}
        {showTrace && turn.trace && (
          <div className="rounded-xl border border-slate-200 bg-slate-900 text-slate-100 p-4 shadow-sm">
            <div className="flex items-center justify-between mb-3">
              <div className="flex items-center gap-2 text-xs font-bold text-indigo-300 uppercase tracking-wider">
                <Activity className="w-4 h-4" />
                Agent 全链路执行步骤追踪日志
              </div>
              <span className="text-xs text-slate-400">
                引擎: {turn.intent?.engine || 'AI Agent'} · 总耗时 {turn.duration_ms} ms
              </span>
            </div>
            <div className="space-y-2">
              {turn.trace.map((item) => (
                <div
                  key={item.seq}
                  className="flex items-start justify-between gap-3 px-3 py-2 rounded-lg bg-slate-800/80 border border-slate-700/80 text-xs"
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    <span className="w-5 h-5 rounded-full bg-indigo-500/20 text-indigo-300 font-mono text-[11px] flex items-center justify-center shrink-0">
                      {item.seq}
                    </span>
                    <div className="min-w-0">
                      <div className="font-semibold text-slate-100">{item.title}</div>
                      <div className="text-slate-400 text-[11px] mt-0.5 break-all">{item.detail}</div>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                        item.status === 'success'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : 'bg-rose-500/20 text-rose-300'
                      }`}
                    >
                      {item.status}
                    </span>
                    <span className="text-slate-400 font-mono text-[11px]">{item.duration_ms}ms</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
