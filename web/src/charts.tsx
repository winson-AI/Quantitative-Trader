import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { init, use, graphic } from 'echarts/core'
import { BarChart, CandlestickChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent, DataZoomComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { ChartCandlestick, ChartSpline, Expand, ShieldCheck, ShieldAlert, Minimize2 } from 'lucide-react'
import {
  Bar,
  Clock,
  Detail,
  Equity,
  num,
  pct,
  priceDigits,
  shortCode,
  signed,
  states,
  tone,
  marketNames,
} from './types'
import { ErrorNote } from './shared'

use([
  LineChart,
  CandlestickChart,
  BarChart,
  CanvasRenderer,
  GridComponent,
  TooltipComponent,
  MarkLineComponent,
  DataZoomComponent,
])
const gold = '#f2b94f',
  blue = '#779aff',
  axis = '#788599',
  grid = '#242e3b'
const common = {
  animation: false,
  backgroundColor: 'transparent',
  textStyle: { fontFamily: 'Inter, "PingFang SC", sans-serif', fontSize: 11 },
}
const axisLabel = { color: axis, fontSize: 11, hideOverlap: true }
const tooltip = {
  confine: true,
  trigger: 'axis',
  backgroundColor: '#151e2afa',
  textStyle: { color: '#e6ebf2', fontSize: 12 },
  borderWidth: 1,
  borderColor: '#344254',
  padding: [10, 13],
  axisPointer: { type: 'line', lineStyle: { color: '#738398', type: 'dashed' } },
}
const ranges = [
  ['1个月', 22],
  ['3个月', 65],
  ['半年', 128],
  ['1年', 252],
  ['全部', 0],
] as const
const average = (bars: Bar[], tau: number) => {
  let v = bars[0].close
  return bars.map((b) => (v += (1 - Math.exp(-1 / tau)) * (b.close - v)))
}
const quantity = (v: number) => (v >= 1e8 ? num(v / 1e8) + '亿' : v >= 1e4 ? num(v / 1e4) + '万' : num(v, 0))

export function Graph({ option, label }: { option: Record<string, unknown>; label: string }) {
  const el = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const chart = init(el.current!)
    chart.setOption(option)
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(el.current!)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [option])
  return <div role="img" aria-label={label} ref={el} className="graph" />
}

function priceChart(q: Detail, count: number, line: boolean, reverse: boolean, showMA: boolean) {
  const up = reverse ? '#fe6477' : '#28d5a6',
    down = reverse ? '#28d5a6' : '#fe6477'
  const color = (q.change ?? 0) >= 0 ? up : down,
    digits = priceDigits(q)
  const data = q.bars.slice(-count),
    dates = data.map((b) => b.date)
  const fastDays = q.rules?.trend?.params.fast_days ?? 20,
    slowDays = q.rules?.trend?.params.slow_days ?? 80
  const fast = average(q.bars, fastDays).slice(-count),
    slow = average(q.bars, slowDays).slice(-count)
  const hasVol = data.some((b) => b.volume > 0)
  const xAxis = {
    type: 'category',
    data: dates,
    axisLine: { show: false },
    axisTick: { show: false },
    boundaryGap: true,
    axisLabel: {
      ...axisLabel,
      margin: 13,
      formatter: (v: string) => v.slice(count === 0 || count > 128 ? 2 : 5).replaceAll('-', '/'),
    },
    splitLine: {
      show: true,
      interval: Math.ceil(data.length / 7) - 1,
      lineStyle: { color: '#202935', type: 'dashed' },
    },
  }
  const main = {
    name: '收盘',
    type: line ? 'line' : 'candlestick',
    showSymbol: false,
    z: 3,
    data: data.map((b) => (line ? b.close : [b.open, b.close, b.low, b.high])),
    lineStyle: { width: 2, color },
    itemStyle: { color, color0: down, borderColor: up, borderColor0: down },
    markLine: {
      silent: true,
      symbol: 'none',
      animation: false,
      label: {
        position: 'end',
        formatter: num(q.close, digits),
        color: '#071616',
        fontWeight: 650,
        fontSize: 11,
        backgroundColor: color,
        padding: [4, 6],
        borderRadius: 3,
      },
      lineStyle: { width: 1, type: 'dashed', color, opacity: 0.88 },
      data: [{ yAxis: q.close }],
    },
    ...(line
      ? {
          areaStyle: {
            color: new graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: color + '40' },
              { offset: 1, color: color + '00' },
            ]),
          },
        }
      : {
          barMaxWidth: 19,
          barWidth: '64%',
          itemStyle: { color: up, color0: down, borderColor: up, borderColor0: down },
        }),
  }
  const left = count === 0 || count > 128 ? 26 : 17,
    right = q.close! > 1000 ? 82 : 68
  const bound = [...data.flatMap((b) => [b.low, b.high]), ...(showMA ? [...fast, ...slow] : [])]
  const labelSpace = (Math.max(...bound) - Math.min(...bound)) * 0.117
  const margin = (size: number) => Math.max(size * 0.09, 0.00001)
  const option = {
    ...common,
    grid: [
      { left, right, top: 11, bottom: hasVol ? '26%' : 30, outerBoundsMode: 'none' },
      ...(hasVol ? [{ left, right, top: '78%', bottom: 30, outerBoundsMode: 'none' }] : []),
    ],
    dataZoom: [
      {
        type: 'inside',
        xAxisIndex: hasVol ? [0, 1] : [0],
        minValueSpan: 10,
        zoomOnMouseWheel: 'ctrl',
        moveOnMouseMove: true,
        preventDefaultMouseMove: false,
      },
    ],
    tooltip: {
      ...tooltip,
      formatter: (p: { dataIndex: number }[]) => {
        const i = p[0]?.dataIndex,
          b = data[i]
        if (!b) return ''
        return (
          '<b>' +
          b.date +
          '</b><br/>' +
          (q.kind === 'fund'
            ? '净值 ' + num(b.close, 4)
            : '开盘 ' +
              num(b.open, digits) +
              '　收盘 ' +
              num(b.close, digits) +
              '<br/>最高 ' +
              num(b.high, digits) +
              '　最低 ' +
              num(b.low, digits)) +
          (hasVol ? '<br/>成交量 ' + quantity(b.volume) : '') +
          (showMA
            ? '<br/>EWMA' +
              fastDays +
              '　' +
              num(fast[i], digits) +
              '<br/>EWMA' +
              slowDays +
              '　' +
              num(slow[i], digits)
            : '')
        )
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    xAxis: hasVol
      ? [
          { ...xAxis, axisLabel: { ...xAxis.axisLabel, show: false } },
          { ...xAxis, gridIndex: 1 },
        ]
      : [xAxis],
    yAxis: [
      {
        type: 'value',
        position: 'right',
        scale: true,
        splitNumber: 5,
        min: ({ min, max }: { min: number; max: number }) => min - margin(max - min),
        max: ({ min, max }: { min: number; max: number }) => max + margin(max - min),
        axisLabel: {
          ...axisLabel,
          margin: 12,
          showMinLabel: false,
          showMaxLabel: false,
          formatter: (v: number) => (Math.abs(v - q.close!) <= labelSpace ? '' : num(v, digits)),
        },
        splitLine: { lineStyle: { color: grid, type: 'dashed' } },
      },
      ...(hasVol
        ? [
            {
              gridIndex: 1,
              type: 'value',
              splitNumber: 1,
              position: 'right',
              axisLabel: { ...axisLabel, showMinLabel: false, margin: 10, formatter: quantity },
              splitLine: { show: false },
            },
          ]
        : []),
    ],
    series: [
      main,
      ...(showMA
        ? [
            {
              name: 'EWMA' + fastDays,
              type: 'line',
              data: fast,
              showSymbol: false,
              lineStyle: { color: gold, width: 1.6 },
              silent: true,
            },
            {
              name: 'EWMA' + slowDays,
              type: 'line',
              data: slow,
              showSymbol: false,
              lineStyle: { color: blue, width: 1.6 },
              silent: true,
            },
          ]
        : []),
      ...(hasVol
        ? [
            {
              name: '成交量',
              type: 'bar',
              xAxisIndex: 1,
              yAxisIndex: 1,
              barWidth: '64%',
              barMaxWidth: 19,
              data: data.map((b) => ({
                value: b.volume,
                itemStyle: { color: (b.close >= b.open ? up : down) + '85' },
              })),
            },
          ]
        : []),
    ],
  }
  return { option, fastDays, slowDays, fast: fast.at(-1)!, slow: slow.at(-1)! }
}

export function PricePanel({
  q,
  clock,
  reverse,
  source,
}: {
  q: Detail
  clock: Clock
  reverse: boolean
  source: () => void
}) {
  const [count, setCount] = useState(65),
    [line, setLine] = useState(false),
    [expanded, expand] = useState(false),
    [showMA, toggleMA] = useState(true)
  const fund = q.kind === 'fund'
  const chart = useMemo(
    () => (q.bars.length ? priceChart(q, count, line || fund, reverse, showMA) : null),
    [q, count, line, fund, reverse, showMA],
  )
  const digits = priceDigits(q)
  useLayoutEffect(() => {
    if (!expanded) return
    const listen = (e: KeyboardEvent) => {
      if (e.key === 'Escape') expand(false)
    }
    window.addEventListener('keydown', listen)
    return () => window.removeEventListener('keydown', listen)
  }, [expanded])
  return (
    <section className={'panel mainChart ' + (expanded ? 'expanded' : '')}>
      <div className="assetHeader">
        <div className="assetName">
          <h2>{q.name}</h2>
          <b>{shortCode(q)}</b>
          <span className="tag">{fund ? '场外基金' : marketNames[q.market]}</span>
          <span className="muted">{fund ? '日净值' : states[clock.state]}</span>
        </div>
        <button
          className={'verified ' + (q.issue ? 'warn' : '')}
          onClick={source}
          title="查看数据来源和校验详情"
        >
          {q.issue ? <ShieldAlert /> : <ShieldCheck />}
          {q.issue ? '数据待核验' : '数据已校验'}
          <span className="date">
            {q.date} {fund ? '净值' : '收盘'}
          </span>
        </button>
      </div>
      {chart ? (
        <>
          <div className="valueRow">
            <strong>{num(q.close, digits)}</strong>
            <span className="currency">
              {q.kind === 'index' || q.kind === 'future' ? '点' : q.market === 'US' ? 'USD' : 'CNY'}
            </span>
            <span className={tone(q.change)}>
              {signed(q.change, digits)}　{pct(q.change_pct)}
            </span>
            {!fund && (
              <div className="ohl">
                <span>
                  开 <b>{num(q.bars.at(-1)!.open, digits)}</b>
                </span>
                <span>
                  高 <b>{num(q.bars.at(-1)!.high, digits)}</b>
                </span>
                <span>
                  低 <b>{num(q.bars.at(-1)!.low, digits)}</b>
                </span>
              </div>
            )}
          </div>
          <div className="chartActions">
            <div className="ranges">
              {ranges.map(([name, n]) => (
                <button key={n} className={count === n ? 'active' : ''} onClick={() => setCount(n)}>
                  {name}
                </button>
              ))}
            </div>
            <div className="controls">
              <button
                className={'maToggle ' + (showMA ? 'enabled' : '')}
                onClick={() => toggleMA(!showMA)}
                title="显示或隐藏指数加权均线"
              >
                均线
              </button>
              {!fund && (
                <>
                  <button
                    className={'icon ' + (!line ? 'enabled' : '')}
                    title="日 K 线"
                    aria-label="日 K 线"
                    onClick={() => setLine(false)}
                  >
                    <ChartCandlestick />
                  </button>
                  <button
                    className={'icon ' + (line ? 'enabled' : '')}
                    title="收盘走势"
                    aria-label="收盘走势"
                    onClick={() => setLine(true)}
                  >
                    <ChartSpline />
                  </button>
                </>
              )}
              <button
                className="icon"
                title={expanded ? '收起图表' : '放大图表'}
                aria-label={expanded ? '收起图表' : '放大图表'}
                onClick={() => expand(!expanded)}
              >
                {expanded ? <Minimize2 /> : <Expand />}
              </button>
            </div>
          </div>
          <div className="legend">
            <span>{fund ? '日净值' : '日线'}</span>
            {showMA && (
              <>
                <span style={{ color: gold }}>
                  EWMA{chart.fastDays}　{num(chart.fast, digits)}
                </span>
                <span style={{ color: blue }}>
                  EWMA{chart.slowDays}　{num(chart.slow, digits)}
                </span>
              </>
            )}
          </div>
          <Graph option={chart.option} label={q.name + ' 价格走势'} />
        </>
      ) : (
        <ErrorNote>{q.issue}</ErrorNote>
      )}
    </section>
  )
}

export function EquityChart({ data, tuning = false }: { data: Equity[]; tuning?: boolean }) {
  const option = useMemo(
    () => ({
      ...common,
      grid: { left: 5, right: 24, top: 16, bottom: 12, containLabel: true },
      tooltip: { ...tooltip, valueFormatter: (v: number) => pct(v) },
      xAxis: {
        type: 'category',
        data: data.map((d) => d.date),
        boundaryGap: false,
        axisLabel: {
          ...axisLabel,
          formatter: (v: string) => (tuning ? v.slice(5) : v.slice(2, 7)).replace('-', '/'),
        },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value',
        axisLabel: { ...axisLabel, formatter: '{value}%' },
        splitLine: { lineStyle: { color: grid, type: 'dashed' } },
      },
      series: [
        {
          name: tuning ? '微调后' : '策略收益',
          data: data.map((d) => (d.value - 1) * 100),
          type: 'line',
          showSymbol: false,
          itemStyle: { color: '#2bd7ac' },
          lineStyle: { width: 2 },
        },
        {
          name: tuning ? '原规则' : '买入持有',
          data: data.map((d) => (d.benchmark - 1) * 100),
          type: 'line',
          showSymbol: false,
          itemStyle: { color: blue },
          lineStyle: { width: 1.5 },
        },
      ],
    }),
    [data, tuning],
  )
  return (
    <Graph option={option} label={tuning ? '原规则和微调后累计收益对比' : '策略累计收益与买入持有收益对比'} />
  )
}
