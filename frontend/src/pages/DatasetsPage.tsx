import React, { useEffect, useState } from 'react';
import {
  ArrowRight,
  Database,
  Download,
  FileSpreadsheet,
  KeyRound,
  GitMerge,
  Layers,
  Table2,
  Trash2,
  Upload,
} from 'lucide-react';
import { datasetApi } from '../api/client';
import { ModelingAudit } from '../components/ModelingAudit';
import type { DatasetDetail, DatasetSummary } from '../types';

interface Props {
  datasets: DatasetSummary[];
  initialDatasetId?: number | null;
  onRefresh: () => Promise<void>;
  onOpenModeling: () => void;
  onSelectForAnalysis: (datasetId: number) => void;
}

export const DatasetsPage: React.FC<Props> = ({
  datasets,
  initialDatasetId,
  onRefresh,
  onOpenModeling,
  onSelectForAnalysis,
}) => {
  const [selectedId, setSelectedId] = useState<number | null>(initialDatasetId ?? datasets[0]?.id ?? null);
  const [detail, setDetail] = useState<DatasetDetail | null>(null);
  const [activeTable, setActiveTable] = useState<string>('');
  const [previewData, setPreviewData] = useState<{
    columns: string[];
    rows: Record<string, unknown>[];
  } | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState('');

  // 上传文件状态（支持 CSV / Excel，上限 50MB）
  const [showUpload, setShowUpload] = useState(false);
  const [uploadType, setUploadType] = useState<'csv' | 'excel'>('csv');
  const [uploadName, setUploadName] = useState('');
  const [uploadDesc, setUploadDesc] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadErr, setUploadErr] = useState('');
  const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;

  useEffect(() => {
    if (!selectedId && datasets.length > 0) {
      setSelectedId(datasets[0].id);
    }
  }, [datasets, selectedId]);

  useEffect(() => {
    setDetail(null);
    setActiveTable('');
    setPreviewData(null);
    setDetailError('');
    if (!selectedId) return;
    let cancelled = false;
    setLoadingDetail(true);
    datasetApi
      .detail(selectedId)
      .then((d) => {
        if (cancelled) return;
        setDetail(d);
        const firstTbl = d.schema_info[0]?.table_name || '';
        setActiveTable(firstTbl);
      })
      .catch((err: Error) => {
        if (!cancelled) setDetailError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  useEffect(() => {
    setPreviewData(null);
    if (!selectedId || detail?.id !== selectedId || !activeTable) return;
    let cancelled = false;
    datasetApi.preview(selectedId, activeTable, 12).then((res) => {
      if (!cancelled) setPreviewData({ columns: res.columns, rows: res.rows });
    }).catch((err: Error) => { if (!cancelled) setDetailError(err.message); });
    return () => {
      cancelled = true;
    };
  }, [selectedId, activeTable, detail]);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile) {
      setUploadErr(uploadType === 'excel' ? '请选择 Excel 文件（.xlsx / .xls）' : '请选择 CSV 文件（.csv）');
      return;
    }
    if (uploadFile.size > MAX_UPLOAD_BYTES) {
      setUploadErr('文件大小超过 50 MB 上限，请精简后重新上传');
      return;
    }
    setUploading(true);
    setUploadErr('');
    try {
      const fd = new FormData();
      fd.append('file', uploadFile);
      fd.append('name', uploadName.trim() || uploadFile.name.replace(/\.(csv|xlsx|xls)$/i, ''));
      fd.append(
        'description',
        uploadDesc.trim() ||
          (uploadType === 'excel' ? '用户上传的自定义 Excel 数据集' : '用户上传的自定义 CSV 数据集')
      );
      fd.append('category', '自定义数据');
      const created = await datasetApi.uploadCsv(fd);
      await onRefresh();
      setSelectedId(created.id);
      setShowUpload(false);
      setUploadName('');
      setUploadDesc('');
      setUploadFile(null);
    } catch (err: any) {
      setUploadErr(err.message || '上传失败');
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!confirm('确认删除该自定义数据集？')) return;
    await datasetApi.remove(id);
    await onRefresh();
    if (selectedId === id) {
      setSelectedId(datasets.find((d) => d.id !== id)?.id ?? null);
    }
  };

  const currentSchema = detail?.schema_info.find((t) => t.table_name === activeTable);
  const lineage = detail?.lineage?.mode ? detail.lineage : null;

  return (
    <div className="h-full overflow-y-auto p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">数据集管理与 Schema 浏览器</h1>
          <p className="text-xs text-slate-500 mt-1">
            查看内置行业数据集与自定义 CSV / Excel 表结构及样本数据，选择任意数据集一键进入 AI 分析工作台
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
        <button onClick={onOpenModeling} className="inline-flex items-center gap-2 rounded-lg border border-indigo-200 bg-white px-4 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-50">
          <GitMerge className="h-4 w-4" /> 多表关联与 DWD 建模
        </button>
        <button
          onClick={() => setShowUpload((v) => !v)}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold shadow-sm transition"
        >
          <Upload className="w-4 h-4" />
          上传 CSV / Excel 创建数据集
        </button>
        </div>
      </div>
      {detailError && <div role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-700">{detailError}</div>}

      {/* 文件上传表单（支持 CSV / Excel，单文件最大 50MB） */}
      {showUpload && (
        <form
          onSubmit={handleUpload}
          className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-5 space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-slate-800 flex items-center gap-2">
              <FileSpreadsheet className="w-4 h-4 text-indigo-600" />
              导入数据文件（自动识别字段类型并建表，上限 50 MB）
            </h3>
            <div className="flex items-center gap-3">
              <div className="inline-flex rounded-lg bg-white border border-slate-200 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => {
                    setUploadType('csv');
                    setUploadFile(null);
                    setUploadErr('');
                  }}
                  className={`px-3 py-1 rounded-md font-medium transition ${
                    uploadType === 'csv'
                      ? 'bg-indigo-600 text-white shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  CSV 文件 (.csv)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setUploadType('excel');
                    setUploadFile(null);
                    setUploadErr('');
                  }}
                  className={`px-3 py-1 rounded-md font-medium transition ${
                    uploadType === 'excel'
                      ? 'bg-indigo-600 text-white shadow-sm'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Excel 文件 (.xlsx / .xls)
                </button>
              </div>
              <button
                type="button"
                onClick={() => setShowUpload(false)}
                className="text-xs text-slate-500 hover:text-slate-700"
              >
                取消
              </button>
            </div>
          </div>
          {uploadErr && (
            <div className="text-xs text-rose-600 bg-rose-50 border border-rose-200 px-3 py-2 rounded-lg">
              {uploadErr}
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">数据集名称</label>
              <input
                type="text"
                required
                value={uploadName}
                onChange={(e) => setUploadName(e.target.value)}
                placeholder="例如：2025市场投放效果表"
                className="w-full px-3 py-2 text-sm bg-white border border-slate-200 rounded-lg"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">业务说明</label>
              <input
                type="text"
                value={uploadDesc}
                onChange={(e) => setUploadDesc(e.target.value)}
                placeholder="描述该数据集包含的关键指标与维度"
                className="w-full px-3 py-2 text-sm bg-white border border-slate-200 rounded-lg"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">
                {uploadType === 'excel'
                  ? '选择 Excel 文件 (.xlsx / .xls，支持多工作表)'
                  : '选择 CSV 文件 (.csv，上限 50 MB)'}
              </label>
              <input
                key={uploadType}
                type="file"
                accept={uploadType === 'excel' ? '.xlsx,.xls' : '.csv'}
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  setUploadFile(f);
                  if (f && f.size > MAX_UPLOAD_BYTES) {
                    setUploadErr('文件大小超过 50 MB 上限，请精简后重新上传');
                  } else {
                    setUploadErr('');
                  }
                }}
                className="w-full text-xs text-slate-600 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white file:text-xs file:font-medium hover:file:bg-indigo-700"
              />
            </div>
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={uploading}
              className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold disabled:opacity-50"
            >
              {uploading ? '正在导入建表...' : '确认导入'}
            </button>
          </div>
        </form>
      )}

      {/* 数据集卡片列表 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {datasets.map((ds) => {
          const active = ds.id === selectedId;
          return (
            <div
              key={ds.id}
              onClick={() => setSelectedId(ds.id)}
              className={`cursor-pointer rounded-xl border p-4 transition shadow-sm ${
                active
                  ? 'border-indigo-500 bg-indigo-50/40 ring-2 ring-indigo-500/20'
                  : 'border-slate-200 bg-white hover:border-indigo-300'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="w-8 h-8 rounded-lg bg-indigo-100 text-indigo-600 flex items-center justify-center shrink-0">
                    <Database className="w-4 h-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-slate-800">{ds.name}</h3>
                    <span className="text-[11px] text-indigo-600 font-medium">{ds.category}</span>
                  </div>
                </div>
                {!ds.is_builtin && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDelete(ds.id);
                    }}
                    className="p-1 text-slate-400 hover:text-rose-600 rounded"
                    title="删除自定义数据集"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
              </div>
              <p className="text-xs text-slate-600 mt-2.5 line-clamp-2 leading-relaxed">
                {ds.description}
              </p>
              <div className="mt-3 pt-3 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
                <span>{ds.table_count} 张表 · {ds.row_count.toLocaleString()} 行</span>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    onSelectForAnalysis(ds.id);
                  }}
                  className="inline-flex items-center gap-1 text-indigo-600 hover:text-indigo-800 font-semibold"
                >
                  去分析
                  <ArrowRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* 数据集详情：表结构 + 样本数据 */}
      {detail && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
          <div className="px-5 py-3.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 flex-wrap">
              <Layers className="w-4 h-4 text-indigo-600" />
              <span className="text-sm font-bold text-slate-800">{detail.name} — 数据表结构</span>
              <div className="flex items-center gap-1.5 ml-2">
                {detail.schema_info.map((tbl) => (
                  <button
                    key={tbl.table_name}
                    onClick={() => setActiveTable(tbl.table_name)}
                    className={`px-3 py-1 rounded-lg text-xs font-medium transition ${
                      activeTable === tbl.table_name
                        ? 'bg-indigo-600 text-white'
                        : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    {tbl.table_name} ({tbl.row_count})
                  </button>
                ))}
              </div>
            </div>
            <button
              onClick={() => onSelectForAnalysis(detail.id)}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold"
            >
              使用该数据集开始分析
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          {loadingDetail ? (
            <div className="p-8 text-center text-xs text-slate-400">正在加载表结构...</div>
          ) : (
            <div className="p-5 space-y-5">
              {lineage && <ModelingAudit lineage={lineage} />}
              {lineage?.mode === 'dwd' && <button
                onClick={() => { void datasetApi.downloadDwd(detail.id, detail.name).catch((err: Error) => setDetailError(err.message)); }}
                className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-50"
              ><Download className="h-4 w-4" /> 导出 CSV</button>}
              {currentSchema && (
                <div>
                  <p className="text-xs text-slate-600 mb-3">{currentSchema.description}</p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                    {currentSchema.columns.map((col) => (
                      <div
                        key={col.name}
                        className="rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono font-semibold text-slate-800 flex items-center gap-1">
                            {col.primary_key && <KeyRound className="w-3 h-3 text-amber-500" />}
                            {col.name}
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-slate-200/70 text-slate-600 text-[10px] font-mono">
                            {col.type}
                          </span>
                        </div>
                        {col.description && (
                          <div className="text-slate-600 mt-1">{col.description}</div>
                        )}
                        {col.sample_values?.length > 0 && (
                          <div className="text-[11px] text-slate-400 mt-1 truncate">
                            样例: {col.sample_values.join(', ')}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {previewData && (
                <div>
                  <div className="flex items-center gap-2 text-xs font-semibold text-slate-700 mb-2">
                    <Table2 className="w-4 h-4 text-indigo-600" />
                    数据样本预览（前 {previewData.rows.length} 行）
                  </div>
                  <div className="overflow-x-auto border border-slate-200 rounded-lg">
                    <table className="min-w-full divide-y divide-slate-200 text-xs">
                      <thead className="bg-slate-50">
                        <tr>
                          {previewData.columns.map((c) => (
                            <th key={c} className="px-3 py-2 text-left font-semibold text-slate-600 whitespace-nowrap">
                              {c}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {previewData.rows.map((r, i) => (
                          <tr key={i} className="hover:bg-slate-50">
                            {previewData.columns.map((c) => (
                              <td key={c} className="px-3 py-2 text-slate-700 whitespace-nowrap">
                                {String(r[c] ?? '-')}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
