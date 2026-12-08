import { useEffect, useState } from 'react';
import { ArrowRight, GitMerge, Plus, Upload, X } from 'lucide-react';
import { authApi, datasetApi, modelingApi } from '../api/client';
import { ModelingAudit } from '../components/ModelingAudit';
import type { DatasetDetail, User } from '../types';
import type {
  CleaningRules, DerivedColumn, JoinRule, ModelingConfig, ModelingPreview, ModelingTable, OutputColumn,
} from '../types/modeling';

const panel = 'rounded-xl border border-slate-200 bg-white p-5 space-y-4';
const input = 'w-full min-w-0 rounded-md border border-slate-300 bg-white px-2.5 py-2 text-sm';
const button = 'inline-flex items-center justify-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold hover:bg-slate-50 disabled:opacity-50';
const action = 'inline-flex items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50';
const tableKey = (table: ModelingTable) => JSON.stringify([table.dataset_id, table.table_name]);
const emptyCleaning: CleaningRules = {
  trim: false, deduplicate: false, drop_empty_keys: false, fill_text: false, fill_numeric: false,
};
const automaticCleaning = { ...emptyCleaning, trim: true };
const cleaningOptions: Array<[keyof CleaningRules, string]> = [
  ['trim', '清除文本前后空白'],
  ['deduplicate', '删除完全重复行'],
  ['drop_empty_keys', '删除关联键为空的行'],
  ['fill_text', '将缺失文本填为「未知」'],
  ['fill_numeric', '将缺失数值填为 0'],
];

interface Props {
  user: User;
  onUserUpdated: (user: User) => void;
  onDatasetCreated: (dataset: DatasetDetail) => void;
  onSelectForAnalysis: (id: number) => void;
  onViewDataset: (id: number) => void;
}

export function ModelingPage({ user, onUserUpdated, onDatasetCreated, onSelectForAnalysis, onViewDataset }: Props) {
  const [catalog, setCatalog] = useState<ModelingTable[]>([]);
  const [selected, setSelected] = useState<ModelingTable[]>([]);
  const [search, setSearch] = useState('');
  const [primary, setPrimary] = useState(0);
  const [joins, setJoins] = useState<JoinRule[]>([]);
  const [mode, setMode] = useState<ModelingConfig['mode']>('dwd');
  const [cleaning, setCleaning] = useState<CleaningRules>(user.auto_clean_dwd ? automaticCleaning : emptyCleaning);
  const [columnEdits, setColumnEdits] = useState<Record<string, { included?: boolean; description?: string }>>({});
  const [derived, setDerived] = useState<DerivedColumn[]>([]);
  const [grain, setGrain] = useState('');
  const [name, setName] = useState('');
  const [preview, setPreview] = useState<ModelingPreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [result, setResult] = useState<DatasetDetail | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    modelingApi.tables()
      .then((tables) => { if (!cancelled) setCatalog(tables); })
      .catch((err: Error) => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, []);

  function invalidate() {
    setPreview(null);
    setConfirmed(false);
    setResult(null);
  }

  function selectTables(next: ModelingTable[], nextPrimary = 0) {
    setSelected(next);
    setPrimary(nextPrimary);
    setJoins([]);
    invalidate();
  }

  function addJoin() {
    const attached = [primary, ...joins.map((rule) => rule.right)];
    const right = selected.findIndex((_, i) => !attached.includes(i));
    if (right < 0) return;
    setJoins([...joins, {
      left: primary, right, left_key: '', right_key: '', kind: 'left', strategy: 'auto',
      order_by: '', aggregate_columns: [],
    }]);
    invalidate();
  }

  function updateJoin(index: number, change: Partial<JoinRule>) {
    setJoins(joins.map((join, i) => i === index ? { ...join, ...change } : join));
    invalidate();
  }

  const selection = {
    tables: selected.map(({ dataset_id, table_name }) => ({ dataset_id, table_name })),
    primary,
  };
  const fields = selected.flatMap((table, index) => table.columns.map((column) => {
    const key = JSON.stringify([tableKey(table), column.name]);
    const join = joins.find((rule) => rule.right === index);
    const aggregated = join?.strategy === 'sum' || join?.strategy === 'avg';
    const eligible = !aggregated || join.right_key === column.name || join.aggregate_columns.includes(column.name);
    const included = eligible && (columnEdits[key]?.included ?? (join?.right_key !== column.name));
    return { key, table: index, column, eligible, included, description: columnEdits[key]?.description };
  }));
  const outputColumns: OutputColumn[] = [primary, ...joins.map((rule) => rule.right)].flatMap((i) => (
    fields.filter((field) => field.table === i && field.included).map((field) => ({
      table: i, column: field.column.name, description: field.description,
    }))
  ));
  const usedOutputNames = new Set<string>();
  const outputNames = outputColumns.map(({ column }) => {
    let name = column;
    let suffix = 2;
    while (usedOutputNames.has(name.toLowerCase())) {
      name = column + '_' + suffix++;
    }
    usedOutputNames.add(name.toLowerCase());
    return name;
  });
  const config: ModelingConfig = { ...selection, mode, joins, cleaning, columns: outputColumns, derived, grain };
  const ready = selected.length > 1 && joins.length === selected.length - 1
    && joins.every((rule) => rule.left_key && rule.right_key);
  const visibleTables = catalog.filter((table) => (table.dataset_name + ' ' + table.table_name).toLowerCase().includes(search.toLowerCase()));

  async function upload(files: File[]) {
    if (!files.length) return;
    setBusy('upload');
    setError('');
    const uploaded: ModelingTable[] = [];
    const errors: string[] = [];
    try {
      for (const file of files) {
        const body = new FormData();
        body.append('file', file);
        body.append('name', file.name.replace(/\.[^.]+$/, ''));
        try {
          const ds = await datasetApi.uploadCsv(body);
          onDatasetCreated(ds);
          uploaded.push(...ds.schema_info.map((table) => ({ ...table, dataset_id: ds.id, dataset_name: ds.name })));
        } catch (err) {
          errors.push(file.name + ' · ' + (err as Error).message);
        }
      }
      if (uploaded.length) {
        setCatalog((tables) => [...tables, ...uploaded]);
        selectTables([...selected, ...uploaded], primary);
      }
    } finally {
      setError(errors.join('；'));
      setBusy('');
    }
  }

  async function run(task: 'suggest' | 'preview' | 'build' | 'preference') {
    setBusy(task);
    setError('');
    try {
      if (task === 'suggest') {
        setJoins((await modelingApi.suggest(selection)).joins);
        invalidate();
      } else if (task === 'preview') {
        setPreview(await modelingApi.preview(config));
        setConfirmed(false);
      } else if (task === 'preference') {
        const automatic = !user.auto_clean_dwd;
        onUserUpdated(await authApi.updateProfile({ auto_clean_dwd: automatic }));
        setCleaning(automatic ? automaticCleaning : emptyCleaning);
        setJoins(joins.map((rule) => ({ ...rule, strategy: 'auto' })));
        invalidate();
      } else {
        const created = await modelingApi.build({ ...config, name: name.trim(), confirmed });
        onDatasetCreated(created);
        setCatalog((tables) => [
          ...tables,
          ...created.schema_info.map((table) => ({ ...table, dataset_id: created.id, dataset_name: created.name })),
        ]);
        setResult(created);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy('');
    }
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-slate-900"><GitMerge size={21} className="text-indigo-600" /> 多表关联与 DWD 建模</h1>
          <p className="mt-1 text-sm text-slate-600">选择不同数据集中的表，检查关联质量，再生成宽表或多表联合数据集。</p>
        </div>
        {error && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">{error}</div>}
        <fieldset disabled={!!busy} className="grid min-w-0 gap-5 lg:grid-cols-[285px_minmax(0,1fr)]">
          <section className={panel + ' self-start'}>
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-semibold text-slate-900">来源表</h2>
              <span className="text-xs text-slate-500">已选 {selected.length} 张表</span>
            </div>
            <label className={button + ' w-full cursor-pointer'}>
              <Upload size={14} /> {busy === 'upload' ? '正在导入…' : '批量导入 CSV / Excel'}
              <input type="file" className="sr-only" multiple accept=".csv,.xlsx,.xls" onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = '';
                void upload(files);
              }} />
            </label>
            <input className={input} aria-label="搜索来源表" placeholder="搜索数据集或表名" value={search} onChange={(e) => setSearch(e.target.value)} />
            <div className="max-h-96 divide-y divide-slate-100 overflow-auto">
              {visibleTables.map((table) => {
                const index = selected.findIndex((item) => tableKey(item) === tableKey(table));
                return (
                  <label key={tableKey(table)} className="flex cursor-pointer items-start gap-2 py-2.5">
                    <input className="mt-1" type="checkbox" checked={index >= 0} onChange={() => {
                      if (index < 0) selectTables([...selected, table], primary);
                      else selectTables(selected.filter((_, i) => i !== index), index === primary ? 0 : primary - Number(index < primary));
                    }} />
                    <span className="min-w-0">
                      <span className="block break-all text-sm font-medium text-slate-800">{table.table_name}</span>
                      <span className="block text-xs text-slate-500">{table.dataset_name} · {table.row_count.toLocaleString()} 行</span>
                    </span>
                  </label>
                );
              })}
              {!visibleTables.length && <div className="py-3 text-sm text-slate-500">暂无匹配数据表</div>}
            </div>
          </section>
          <div className="min-w-0 space-y-5">
            <section className={panel}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-semibold text-slate-900">关联配置</h2>
                <div className="flex flex-wrap gap-2">
                  <button className={button} disabled={selected.length < 2} onClick={() => void run('suggest')}>{busy === 'suggest' ? '正在推荐…' : '推荐关联键'}</button>
                  <button className={button} disabled={selected.length < 2 || joins.length >= selected.length - 1} onClick={addJoin}><Plus size={14} /> 添加关联</button>
                </div>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1 text-xs font-medium text-slate-600">产出方式
                  <select className={input} value={mode} onChange={(e) => { setMode(e.target.value as ModelingConfig['mode']); invalidate(); }}>
                    <option value="dwd">固化为 DWD 宽表</option>
                    <option value="union">创建多表联合数据集</option>
                  </select>
                </label>
                <label className="space-y-1 text-xs font-medium text-slate-600">主表
                  <select className={input} value={primary} disabled={!selected.length} onChange={(e) => selectTables(selected, Number(e.target.value))}>
                    {!selected.length && <option value={0}>请先选择来源表</option>}
                    {selected.map((table, i) => <option key={tableKey(table)} value={i}>{table.dataset_name} / {table.table_name}</option>)}
                  </select>
                </label>
              </div>
              {joins.map((rule, index) => {
                const attached = [primary, ...joins.slice(0, index).map((join) => join.right)];
                const available = selected.map((_, i) => i).filter((i) => i === rule.right || (i !== primary && !joins.some((join) => join.right === i)));
                const aggregate = rule.strategy === 'sum' || rule.strategy === 'avg';
                return (
                  <div key={index} className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-800">{selected[rule.left].table_name} → {selected[rule.right].table_name}</span>
                      <button className="text-slate-500 hover:text-rose-600" aria-label="移除关联" title="同时移除依赖这一步的后续关联" onClick={() => {
                        const attachedTables = new Set([primary]);
                        setJoins(joins.filter((join, i) => {
                          if (i === index || !attachedTables.has(join.left)) return false;
                          attachedTables.add(join.right);
                          return true;
                        }));
                        invalidate();
                      }}><X size={16} /></button>
                    </div>
                    <div className="grid grid-cols-2 gap-2 xl:grid-cols-5">
                      <label className="space-y-1 text-xs text-slate-600">左表
                        <select className={input} value={rule.left} onChange={(e) => updateJoin(index, { left: Number(e.target.value), left_key: '' })}>
                          {attached.map((i) => <option key={i} value={i}>{selected[i].table_name}</option>)}
                        </select>
                      </label>
                      <label className="space-y-1 text-xs text-slate-600">左表关联键
                        <select className={input} value={rule.left_key} onChange={(e) => updateJoin(index, { left_key: e.target.value })}>
                          <option value="">选择字段</option>
                          {selected[rule.left].columns.map((c) => <option key={c.name}>{c.name}</option>)}
                        </select>
                      </label>
                      <label className="space-y-1 text-xs text-slate-600">右表
                        <select className={input} value={rule.right} disabled={joins.slice(index + 1).some((join) => join.left === rule.right)} onChange={(e) => updateJoin(index, { right: Number(e.target.value), right_key: '', order_by: '', aggregate_columns: [] })}>
                          {available.map((i) => <option key={i} value={i}>{selected[i].table_name}</option>)}
                        </select>
                      </label>
                      <label className="space-y-1 text-xs text-slate-600">右表关联键
                        <select className={input} value={rule.right_key} onChange={(e) => updateJoin(index, {
                          right_key: e.target.value, aggregate_columns: rule.aggregate_columns.filter((c) => c !== e.target.value),
                        })}>
                          <option value="">选择字段</option>
                          {selected[rule.right].columns.map((c) => <option key={c.name}>{c.name}</option>)}
                        </select>
                      </label>
                      <label className="space-y-1 text-xs text-slate-600">关联方式
                        <select className={input} value={rule.kind} onChange={(e) => updateJoin(index, { kind: e.target.value as JoinRule['kind'] })}>
                          <option value="left">左关联（LEFT）</option>
                          <option value="inner">内关联（INNER）</option>
                        </select>
                      </label>
                    </div>
                    {mode === 'dwd' && <div className="flex flex-wrap items-end gap-3">
                      <label className="space-y-1 text-xs text-slate-600">右表重复键处理
                        <select className={input} value={rule.strategy} onChange={(e) => updateJoin(index, { strategy: e.target.value as JoinRule['strategy'] })}>
                          <option value="auto">使用预检推荐</option>
                          <option value="first">按关联键保留首条</option>
                          <option value="latest">按关联键保留最新</option>
                          <option value="sum">按关联键预聚合求和</option>
                          <option value="avg">按关联键预聚合取均值</option>
                          <option value="detail">保留明细</option>
                        </select>
                      </label>
                      {rule.strategy === 'latest' && <label className="space-y-1 text-xs text-slate-600">时间或排序字段
                        <select className={input} value={rule.order_by} onChange={(e) => updateJoin(index, { order_by: e.target.value })}>
                          <option value="">选择字段</option>
                          {selected[rule.right].columns.map((c) => <option key={c.name}>{c.name}</option>)}
                        </select>
                      </label>}
                      {aggregate && <div className="w-full space-y-2 text-xs text-slate-600">
                        <p>选取参与预聚合的数值列。其余右表字段会从宽表中省略。</p>
                        {selected[rule.right].columns.filter((c) => /int|real|float|double|decimal|num/i.test(c.type) && c.name !== rule.right_key).map((c) => (
                          <label key={c.name} className="mr-3 inline-flex items-center gap-1">
                            <input type="checkbox" checked={rule.aggregate_columns.includes(c.name)} onChange={(e) => updateJoin(index, { aggregate_columns: e.target.checked
                              ? [...rule.aggregate_columns, c.name] : rule.aggregate_columns.filter((name) => name !== c.name) })} />
                            {c.name}
                          </label>
                        ))}
                      </div>}
                    </div>}
                  </div>
                );
              })}
            </section>
            {mode === 'dwd' && <>
              <section className={panel}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="font-semibold text-slate-900">数据清洗</h2>
                  <label className="flex items-center gap-2 text-sm text-indigo-700">
                    <input type="checkbox" checked={user.auto_clean_dwd} onChange={() => void run('preference')} />
                    默认自动处理
                  </label>
                </div>
                {user.auto_clean_dwd && <p className="text-xs text-slate-600">默认去除文本前后空白，右表有重复匹配时按关联键保留首条。也可调整本次规则。</p>}
                <div className="grid gap-2 text-sm text-slate-700 sm:grid-cols-2">
                  {cleaningOptions.map(([key, label]) => (
                    <label key={key} className="flex items-center gap-2">
                      <input type="checkbox" checked={cleaning[key]} onChange={(e) => { setCleaning({ ...cleaning, [key]: e.target.checked }); invalidate(); }} />
                      {label}
                    </label>
                  ))}
                </div>
              </section>
              <section className={panel}>
                <details>
                  <summary className="cursor-pointer font-semibold text-slate-900">输出字段与业务说明</summary>
                  <div className="mt-4 max-h-72 divide-y overflow-auto">
                    {fields.map((field) => (
                      <div key={field.key} className="grid items-center gap-2 py-1.5 sm:grid-cols-2">
                        <label className="flex items-center gap-2 break-all text-xs text-slate-700">
                          <input type="checkbox" disabled={!field.eligible} checked={field.included} onChange={(e) => {
                            setColumnEdits({ ...columnEdits, [field.key]: { ...columnEdits[field.key], included: e.target.checked } });
                            invalidate();
                          }} />
                          {selected[field.table].table_name}.{field.column.name}
                        </label>
                        <input className={input} disabled={!field.included} aria-label={field.column.name + ' 业务说明'} placeholder={field.column.description || '业务说明'} value={field.description ?? ''} onChange={(e) => {
                          setColumnEdits({ ...columnEdits, [field.key]: { ...columnEdits[field.key], description: e.target.value || undefined } });
                          invalidate();
                        }} />
                      </div>
                    ))}
                    {!fields.length && <p className="text-sm text-slate-600">选择来源表后设置输出字段。</p>}
                  </div>
                </details>
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-800">派生字段</h3>
                  <button className={button} disabled={derived.length >= 20} onClick={() => {
                    setDerived([...derived, { kind: 'month', name: '', expression: '', description: '' }]);
                    invalidate();
                  }}><Plus size={14} /> 添加派生字段</button>
                </div>
                {derived.map((item, i) => {
                  const change = (updates: Partial<DerivedColumn>) => {
                    setDerived(derived.map((column, index) => index === i ? { ...column, ...updates } : column));
                    invalidate();
                  };
                  return <div key={i} className="grid grid-cols-[1fr_1fr_auto] items-center gap-2 rounded-lg bg-slate-50 p-3 xl:grid-cols-[1fr_1fr_1fr_1fr_auto]">
                    <input className={input} aria-label="派生字段名" placeholder="新字段名" value={item.name} onChange={(e) => change({ name: e.target.value })} />
                    <select className={input} aria-label="派生方式" value={item.kind} onChange={(e) => change({ kind: e.target.value as DerivedColumn['kind'], expression: '' })}>
                      <option value="month">提取月份</option><option value="formula">计算表达式</option>
                    </select>
                    {item.kind === 'month' ? (
                      <select className={input} aria-label="来源日期列" value={item.expression} onChange={(e) => change({ expression: e.target.value })}>
                        <option value="">选择来源日期列</option>
                        {outputNames.map((column) => <option key={column}>{column}</option>)}
                      </select>
                    ) : (
                      <input className={input} aria-label="计算表达式" placeholder="例如 price + freight" value={item.expression} onChange={(e) => change({ expression: e.target.value })} />
                    )}
                    <input className={input} aria-label="派生字段说明" placeholder="业务说明" value={item.description} onChange={(e) => change({ description: e.target.value })} />
                    <button className="text-slate-500 hover:text-rose-600" aria-label="删除派生字段" onClick={() => { setDerived(derived.filter((_, index) => i !== index)); invalidate(); }}><X size={16} /></button>
                  </div>;
                })}
                <label className="block space-y-1 text-xs text-slate-600">业务粒度
                  <input className={input} maxLength={500} placeholder="例如，每行代表一条订单商品明细。留空时按关联结果生成说明" value={grain} onChange={(e) => { setGrain(e.target.value); invalidate(); }} />
                </label>
              </section>
            </>}
            <section className={panel}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-semibold text-slate-900">预检与结果预览</h2>
                <button className={action} disabled={!ready} onClick={() => void run('preview')}>{busy === 'preview' ? '正在检查…' : '运行预检并预览'}</button>
              </div>
              {preview && <>
                <ModelingAudit lineage={preview.lineage} />
                <div className="max-h-72 overflow-auto rounded-lg border border-slate-200">
                  <table className="min-w-full whitespace-nowrap text-xs">
                    <thead className="sticky top-0 bg-slate-100 text-left text-slate-700"><tr>
                      {preview.columns.map((column) => <th key={column} className="px-3 py-2">{column}</th>)}
                    </tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {preview.rows.map((row, i) => <tr key={i}>{preview.columns.map((column) => <td key={column} className="px-3 py-2">{String(row[column] ?? '—')}</td>)}</tr>)}
                    </tbody>
                  </table>
                  {!preview.rows.length && <p className="p-3 text-xs text-slate-500">当前关联结果为空。</p>}
                </div>
                {mode === 'dwd' && !user.auto_clean_dwd && (
                  <label className="flex items-center gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
                    <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
                    确认按当前清洗和重复键策略固化宽表
                  </label>
                )}
              </>}
              <div className="flex flex-wrap items-end gap-3">
                <label className="min-w-52 flex-1 space-y-1 text-xs text-slate-600">新数据集名称
                  <input className={input} maxLength={120} value={name} onChange={(e) => { setName(e.target.value); setResult(null); }} placeholder={mode === 'dwd' ? '例如，订单商品宽表' : '例如，订单与支付联合数据集'} />
                </label>
                <button className={action} disabled={!ready || !name.trim() || !!result || (mode === 'dwd' && !user.auto_clean_dwd && (!preview || !confirmed))} onClick={() => void run('build')}>
                  {busy === 'build' ? '正在创建…' : mode === 'dwd' ? '固化 DWD' : '创建联合数据集'}
                </button>
              </div>
              {result && <div className="flex flex-wrap items-center gap-3 rounded-lg bg-emerald-50 p-3 text-sm text-emerald-900" role="status">
                <span className="mr-auto">已创建 {result.name} · {result.row_count.toLocaleString()} 行</span>
                <button className={button} onClick={() => onViewDataset(result.id)}>查看血缘</button>
                <button className={action} onClick={() => onSelectForAnalysis(result.id)}>进入分析 <ArrowRight size={14} /></button>
              </div>}
            </section>
          </div>
        </fieldset>
      </div>
    </div>
  );
}
