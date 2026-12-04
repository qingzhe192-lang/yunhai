import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { ChartConfig } from '../types';

interface Props {
  chart: ChartConfig;
  chartTypeOverride?: string;
  height?: number;
}

const PALETTE = ['#4f46e5', '#0ea5e9', '#10b981', '#f59e0b', '#ec4899', '#8b5cf6'];

export const EChartRenderer: React.FC<Props> = ({
  chart,
  chartTypeOverride,
  height = 320,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const activeType = chartTypeOverride || chart.recommended_type || 'bar';

  useEffect(() => {
    if (activeType === 'kpi' || activeType === 'table') return;
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el);

    const buildOption = (): echarts.EChartsOption => {
      const categories = chart.categories || [];
      const seriesList = chart.series || [];

      if (activeType === 'pie' && seriesList.length > 0) {
        const firstSeries = seriesList[0];
        const data = categories.map((name, i) => ({
          name,
          value: Number(firstSeries.data[i] ?? 0),
        }));
        return {
          color: PALETTE,
          tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
          legend: { type: 'scroll', bottom: 0, textStyle: { fontSize: 12 } },
          series: [
            {
              name: firstSeries.name,
              type: 'pie',
              radius: ['42%', '70%'],
              center: ['50%', '45%'],
              itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
              label: { show: true, formatter: '{b}: {d}%', fontSize: 11 },
              data,
            },
          ],
        };
      }

      if (activeType === 'scatter' && seriesList.length > 0) {
        return {
          color: PALETTE,
          tooltip: { trigger: 'item' },
          grid: { left: 48, right: 24, top: 36, bottom: 36, containLabel: true },
          xAxis: { type: 'value', name: chart.x_field || 'X', splitLine: { lineStyle: { type: 'dashed' } } },
          yAxis: { type: 'value', name: chart.y_fields?.[0] || 'Y', splitLine: { lineStyle: { type: 'dashed' } } },
          series: [
            {
              type: 'scatter',
              symbolSize: 10,
              data: seriesList[0].data as any,
            },
          ],
        };
      }

      if (activeType === 'horizontal_bar') {
        const barSeries = chart.dual_axis
          ? seriesList.filter((s) => (s.yAxisIndex ?? 0) === 0)
          : seriesList;
        const displaySeries = barSeries.length > 0 ? barSeries : seriesList;
        return {
          color: PALETTE,
          tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
          legend: { top: 0, type: 'scroll' },
          grid: { left: 16, right: 28, top: 36, bottom: 20, containLabel: true },
          xAxis: { type: 'value', splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } } },
          yAxis: {
            type: 'category',
            inverse: true,
            data: categories,
            axisLabel: { width: 130, overflow: 'truncate', fontSize: 11 },
          },
          series: displaySeries.map((s) => ({
            name: s.name,
            type: 'bar',
            barMaxWidth: 22,
            itemStyle: { borderRadius: [0, 4, 4, 0] },
            data: s.data as any,
          })),
        };
      }

      const isDualAxis = Boolean(chart.dual_axis) && (activeType === 'bar' || activeType === 'line');
      const isLine = activeType === 'line' || activeType === 'area';

      return {
        color: PALETTE,
        tooltip: { trigger: 'axis' },
        legend: { top: 0, type: 'scroll' },
        grid: {
          left: 16,
          right: isDualAxis ? 24 : 20,
          top: 44,
          bottom: 28,
          containLabel: true,
        },
        xAxis: {
          type: 'category',
          data: categories,
          axisLabel: {
            fontSize: 11,
            rotate: categories.length > 8 ? 24 : 0,
            overflow: 'truncate',
            width: 96,
          },
        },
        yAxis: isDualAxis
          ? [
              {
                type: 'value',
                name: chart.y_axis_names?.[0] || '',
                nameTextStyle: { fontSize: 11, color: '#64748b' },
                splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } },
              },
              {
                type: 'value',
                name: chart.y_axis_names?.[1] || '',
                nameTextStyle: { fontSize: 11, color: '#10b981' },
                splitLine: { show: false },
              },
            ]
          : {
              type: 'value',
              splitLine: { lineStyle: { type: 'dashed', color: '#e2e8f0' } },
            },
        series: seriesList.map((s) => {
          const yIdx = isDualAxis ? s.yAxisIndex ?? 0 : 0;
          const sType = isDualAxis
            ? s.seriesType || (yIdx === 1 ? 'line' : isLine ? 'line' : 'bar')
            : isLine
              ? 'line'
              : 'bar';
          return {
            name: s.name,
            type: sType,
            yAxisIndex: isDualAxis ? yIdx : undefined,
            smooth: sType === 'line',
            symbolSize: 7,
            barMaxWidth: 32,
            itemStyle: sType === 'bar' ? { borderRadius: [4, 4, 0, 0] } : undefined,
            areaStyle: activeType === 'area' && sType === 'line' ? { opacity: 0.16 } : undefined,
            data: s.data as any,
          };
        }),
      };
    };

    instance.setOption(buildOption(), true);

    const handleResize = () => instance.resize();
    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
      instance.dispose();
    };
  }, [chart, activeType]);

  if (activeType === 'kpi' && chart.kpis) {
    return (
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3 py-2">
        {chart.kpis.map((kpi) => (
          <div
            key={kpi.label}
            className="rounded-xl border border-indigo-100 bg-gradient-to-br from-indigo-50/70 to-white p-3.5"
          >
            <div className="text-xs font-medium text-slate-500 truncate" title={kpi.label}>
              {kpi.label}
            </div>
            <div className="mt-1.5 text-xl font-bold text-indigo-700 break-all">
              {typeof kpi.value === 'number'
                ? kpi.value.toLocaleString(undefined, { maximumFractionDigits: 2 })
                : String(kpi.value ?? '-')}
            </div>
          </div>
        ))}
      </div>
    );
  }

  return <div ref={containerRef} style={{ height: `${height}px`, width: '100%' }} />;
};
