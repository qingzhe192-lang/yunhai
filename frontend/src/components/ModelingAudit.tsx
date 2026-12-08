import type { CleaningRules, ModelingLineage, Strategy } from '../types/modeling';

const strategyNames: Record<Strategy, string> = {
  auto: '自动', first: '保留首条', latest: '保留最新', sum: '预聚合求和', avg: '预聚合均值', detail: '保留明细',
};
const cleaningNames: Record<keyof CleaningRules, string> = {
  trim: '清除前后空白', deduplicate: '删除完全重复行', drop_empty_keys: '删除空关联键行',
  fill_text: '缺失文本填「未知」', fill_numeric: '缺失数值填 0',
};

export function ModelingAudit({ lineage }: { lineage: ModelingLineage }) {
  const enabled = lineage.cleaning && (Object.keys(cleaningNames) as Array<keyof CleaningRules>)
    .filter((key) => lineage.cleaning?.[key]).map((key) => cleaningNames[key]);
  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold text-slate-900">血缘与处理审计</h3>
        <span className="font-semibold text-indigo-700">{lineage.row_count.toLocaleString()} 行</span>
      </div>
      <p>{lineage.grain}</p>
      {enabled && <p className="text-xs">清洗规则 · {enabled.length ? enabled.join('、') : '保留原始行和值'}</p>}
      <div className="overflow-auto">
        <table className="w-full whitespace-nowrap text-left text-xs">
          <thead className="text-slate-600"><tr>
            {['来源数据集 / 表', '清洗前 → 清洗后', '完全重复行', '空关联键行', '文本含首尾空格的行', '含缺失值的行'].map((name) => <th key={name} className="px-2 py-1.5">{name}</th>)}
          </tr></thead>
          <tbody className="divide-y divide-slate-200">
            {lineage.quality.map((quality) => {
              const source = lineage.sources[quality.table];
              return <tr key={quality.table}>
                <td className="px-2 py-2">{source.dataset_name} / {source.table_name}{quality.table === lineage.primary && '（主表）'}
                  {source.output_table && source.output_table !== source.table_name && ' → ' + source.output_table}
                </td>
                <td className="px-2 py-2">{quality.before.toLocaleString()} → {quality.after.toLocaleString()}</td>
                <td className="px-2 py-2">{quality.duplicate_rows.toLocaleString()}</td>
                <td className="px-2 py-2">{quality.empty_key_rows.toLocaleString()}</td>
                <td className="px-2 py-2">{quality.whitespace_rows.toLocaleString()}</td>
                <td className="px-2 py-2">{quality.missing_rows.toLocaleString()}</td>
              </tr>;
            })}
          </tbody>
        </table>
      </div>
      {lineage.joins.map((join) => (
        <div className="border-t border-slate-200 pt-2 text-xs leading-relaxed" key={join.right}>
          <p className="break-all font-semibold text-slate-800">{join.left_table || lineage.sources[join.left].table_name}.{join.left_key} {join.kind.toUpperCase()} JOIN {join.right_table || lineage.sources[join.right].table_name}.{join.right_key}</p>
          <p className={join.expansion > 1 || join.unmatched_rows ? 'text-amber-800' : 'text-slate-600'}>
            {join.relationship} · 匹配 {join.match_rate}% · 未匹配 {join.unmatched_rows.toLocaleString()} 行 · 左关联膨胀 {join.expansion}×
          </p>
          <p>处理重复键前预计：左关联 {join.left_join_rows.toLocaleString()} 行，内关联 {join.inner_join_rows.toLocaleString()} 行
            {join.output_rows !== undefined && '。采用「' + strategyNames[join.strategy] + '」后输出 ' + join.output_rows.toLocaleString() + ' 行。'}
          </p>
          {join.trimmed_match_rate !== undefined && <p className="text-amber-800">建议清除文本前后空白。本步匹配率预计可提升至 {join.trimmed_match_rate}%。</p>}
        </div>
      ))}
    </div>
  );
}
