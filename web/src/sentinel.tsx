import { memo, useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity,
  Bell,
  BellOff,
  CircleHelp,
  Crosshair,
  History,
  ListChecks,
  Pause,
  Play,
  Plus,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react'
import { api, bj, Clock, num, pct, signed, states, tone } from './types'
import { Dialog, ErrorNote, Loading } from './shared'
import { Graph } from './charts'
import { LearningPanel, type Learning } from './learning'
import { RegimePanel, type Regime } from './regime'
import { MultiPanel, type Multi } from './multi'
import { RiskPanel, type Risk } from './risk'
import { SwingPanel, type Swing, alertSide } from './swing'
import { NightPanel, type Night, nightSide } from './ihNight'

type Level = { price: number; name: string; direction: 'both' | 'up' | 'down' }
type Minute = { time: string; close: number; high: number; low: number; volume: number }
type Side = 'long' | 'short' | 'flat'
type Stat = { samples: number; wins: number; net: number }
type Stats = Stat & { long: Stat; short: Stat }
type CheckDay = {
  day: string
  contract: string
  sources: string[]
  prices: Record<string, number>
  selected: string
  close: number
  volume: number
  oi: number
  minutes: number
  replaced: boolean
  raw: { price: number; volume: number; oi: number } | null
}
type SessionReport = {
  validation?: CheckDay[]
  id: string
  dates: string[]
  minutes: number
  cost: number
  revision: number
  created: string
  replay: Stats
  journal: Stats & { missed: number; pending: number; observed: number }
}
type Call = { time: string; price: number; side: Side; due: string; cost: number }
type Contract = {
  ihNight?: Night | null
  swing?: Swing | null
  risk?: Risk | null
  multi?: Multi | null
  regime?: Regime | null
  learning?: Learning | null
  audit?: { days?: CheckDay[]; checked: string; error: string }
  minute_source?: string
  live_sources?: string[]
  review: { latest: SessionReport | null; history: SessionReport[]; error: string; next_date: string }
  symbol: string
  name: string
  bars: Minute[]
  levels: Level[]
  cost: number
  mode: string
  reason: string
  side: Side | null
  issue: string
  age: number | null
  quote: {
    provider?: string
    contract?: string
    time: string
    price: number
    open: number
    high: number
    low: number
    prev_close: number
    volume: number
    oi: number
    bid: number
    ask: number
    bid_size: number
    ask_size: number
  } | null
  analysis: {
    ready: boolean
    score: number
    side: Side
    reason: string
    factors: { name: string; points: number; value: string }[]
    levels: { name: string; price: number }[]
  } | null
  replay: (Stats & { windows: number; days: number; asof: string }) | null
  book: Stats & {
    missed: number
    pending: Call | null
    recent: (Call & { exit: number; end: string; net: number })[]
  }
}
type State = {
  clock: Clock
  enabled: boolean
  interval: number
  desktop: boolean
  notify: boolean
  syncing: boolean
  last_scan: string | null
  notice_error: string
  contracts: Contract[]
  events: { time: string; symbol: string; kind: string; text: string }[]
}
type Run = (body: Record<string, unknown>) => Promise<boolean>
const sides = { long: '偏多', short: '偏空', flat: '观望' }
const directions = { up: '上穿', down: '下穿', both: '双向' }
const status: Record<string, string> = {
  off: '已暂停',
  risk: '暂停判断',
  warm: '预热中',
  observe: '仅观察',
  ending: '临近休盘',
}
const sideClass = (side: Side | null) => (side === 'long' ? 'up' : side === 'short' ? 'down' : 'muted')
const movement = (row: Contract) => (row.quote ? (row.quote.price / row.quote.prev_close - 1) * 100 : null)
const brief = (time?: string | null) => time?.slice(5) || '—'
const isMain = (symbol: string) => /^I[FHCM]0$/.test(symbol)

const MinuteChart = memo(
  function MinuteChart({ bars, levels }: { bars: Minute[]; levels: Level[] }) {
    const times: string[] = [],
      prices: (number | null)[] = [],
      volumes: (number | null)[] = [],
      vwaps: (number | null)[] = []
    let previous = 0,
      total = 0,
      volume = 0
    for (const b of bars) {
      const ts = Date.parse(b.time.replace(' ', 'T') + '+08:00')
      if (previous && ts - previous > 60000) {
        times.push(ts - previous === 91 * 60000 ? '午休' : '断点')
        prices.push(null)
        volumes.push(null)
        vwaps.push(null)
        total = 0
        volume = 0
      }
      previous = ts
      volume += b.volume
      total += ((b.high + b.low + b.close) * b.volume) / 3
      times.push(b.time.slice(11, 16))
      prices.push(b.close)
      volumes.push(b.volume)
      vwaps.push(volume ? Number((total / volume).toFixed(2)) : null)
    }
    const label = { color: '#8696ab', fontSize: 10, hideOverlap: true }
    const categories = {
      type: 'category',
      data: times,
      boundaryGap: false,
      axisTick: { show: false },
      axisLine: { show: false },
    }
    const high = Math.max(...bars.map((b) => b.high)),
      low = Math.min(...bars.map((b) => b.low)),
      pad = Math.max(2, (high - low) * 0.25)
    const option = {
      animation: false,
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        confine: true,
        backgroundColor: '#141d29',
        borderColor: '#354154',
        textStyle: { fontSize: 12, color: '#ecf2fa' },
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: [
        { left: 6, right: 54, top: 10, bottom: 84 },
        { left: 6, right: 54, bottom: 22, height: 46 },
      ],
      xAxis: [
        { ...categories, axisLabel: { show: false } },
        { ...categories, gridIndex: 1, axisLabel: { ...label, showMaxLabel: true } },
      ],
      yAxis: [
        {
          position: 'right',
          scale: true,
          splitNumber: 5,
          axisLabel: label,
          splitLine: { lineStyle: { color: '#24303e', type: 'dashed' } },
        },
        { gridIndex: 1, position: 'right', axisLabel: label, splitNumber: 1, splitLine: { show: false } },
      ],
      series: [
        {
          type: 'line',
          name: '分钟收盘',
          symbol: 'none',
          showSymbol: bars.length === 1,
          data: prices,
          lineStyle: { width: 1.8 },
          color: '#36dbb4',
          areaStyle: {
            color: {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: '#24cda13b' },
                { offset: 1, color: '#24cda100' },
              ],
            },
          },
          markLine: {
            silent: true,
            symbol: 'none',
            label: { show: false },
            lineStyle: { color: '#ad91f2', type: 'dashed' },
            data: levels
              .filter((l) => l.price <= high + pad && l.price >= low - pad)
              .map((l) => ({ yAxis: l.price })),
          },
        },
        {
          type: 'line',
          name: '分段均价',
          data: vwaps,
          symbol: 'none',
          color: '#e7b86c',
          lineStyle: { width: 1.45 },
        },
        {
          type: 'bar',
          name: '成交量',
          data: volumes,
          xAxisIndex: 1,
          yAxisIndex: 1,
          color: '#396476',
          barMaxWidth: 9,
        },
      ],
    }
    return <Graph label="期货分钟收盘、分段均价和成交量" option={option} />
  },
  (prev, next) => JSON.stringify(prev) === JSON.stringify(next),
)

function Evidence({ days }: { days: CheckDay[] }) {
  return (
    <div className="sEvidence">
      {days
        .slice()
        .reverse()
        .map((d) => (
          <section key={d.day}>
            <div className="sectionTitle">
              <h3>
                {d.day} · {d.contract}
              </h3>
              <span className="mint">
                {d.selected} · {d.minutes} 根
              </span>
            </div>
            <p>
              采用收盘 {num(d.close, 1)}，总成交 {num(d.volume, 0)} 手，末笔持仓 {num(d.oi, 0)} 手。
            </p>
            {Object.entries(d.prices).map(([k, v]) => (
              <div className="sProof" key={k}>
                <span>{k}</span>
                <b>{num(v, 1)}</b>
                <small className={v === d.close ? 'mint' : 'warn'}>
                  {v === d.close ? '收盘一致' : '收盘冲突'}
                </small>
              </div>
            ))}
            {d.replaced && (
              <p className="note warn">
                {d.raw
                  ? '新浪分钟线汇总成交 ' + num(d.raw.volume, 0) + ' 手，持仓 ' + num(d.raw.oi, 0) + ' 手。'
                  : '新浪分钟线不完整。'}
                本日已整段切换至{d.selected}。
              </p>
            )}
          </section>
        ))}
    </div>
  )
}

function Sources({ row }: { row: Contract }) {
  const [open, show] = useState(false)
  const audit = row.audit
  const day = audit?.days?.at(-1)
  const ok = !!day && !audit?.error
  return (
    <div className="sSource">
      <button className={'textbtn ' + (ok ? 'mint' : 'warn')} onClick={() => show(true)}>
        {ok ? <ShieldCheck size={15} /> : <ShieldAlert size={15} />}
        {ok ? '收盘交叉核验通过' : audit?.error ? '收盘待复核' : '核验中'} · 查看依据
      </button>
      <span>
        快照 {row.quote?.provider || '—'} · 分钟线 {row.minute_source || '—'}
      </span>
      {open && (
        <Dialog title={row.symbol + ' · 跨源核验'} close={() => show(false)}>
          {audit?.error && <ErrorNote>{audit.error}。已保留上次成功报告，后台将重试。</ErrorNote>}
          <p>
            按交易日匹配实际月份合约。至少两个独立提供方确认，并逐日比对开高低收、总成交量和收盘持仓。表中价格为收盘价，新浪日线和分钟线只算一个提供方。
          </p>
          {audit?.days && <Evidence days={audit.days} />}
          <p className="note">
            最近检查 {audit?.checked || '等待扫描'}
            。核验覆盖日汇总，不代表每笔交易或每根分钟线都已获独立确认。
          </p>
        </Dialog>
      )}
    </div>
  )
}

function ChartPanel({ row, remove }: { row: Contract; remove: () => void }) {
  const q = row.quote
  return (
    <div className="panel box sChart">
      <div className="sectionTitle">
        <h2>
          {row.name} {row.symbol}
          <small>{row.symbol.length === 3 ? '主连 · 研究序列' : '月份合约'}</small>
        </h2>
        {row.symbol.length === 6 && (
          <button className="textbtn" onClick={remove}>
            <Trash2 size={14} />
            移除
          </button>
        )}
        <small>快照 {brief(q?.time)}</small>
      </div>
      <Sources row={row} key={row.symbol} />
      {q && (
        <div className="sQuotes">
          {[
            ['开盘', num(q.open, 1)],
            ['最高', num(q.high, 1)],
            ['最低', num(q.low, 1)],
            ['成交量', num(q.volume, 0)],
            ['持仓量', num(q.oi, 0)],
            ['买一 / 卖一', (q.bid ? num(q.bid, 1) : '—') + ' / ' + (q.ask ? num(q.ask, 1) : '—')],
          ].map(([key, value]) => (
            <span key={key}>
              {key}
              <b>{value}</b>
            </span>
          ))}
        </div>
      )}
      {row.issue && (
        <div className="sWarning">
          <ShieldAlert size={15} />
          {row.issue}
        </div>
      )}
      {row.bars.length ? (
        <MinuteChart bars={row.bars} levels={row.levels} />
      ) : (
        <Loading text="等待分钟线，可点击联网刷新" />
      )}
      <div className="sLegend">
        <span>分钟收盘</span>
        <span>分段均价</span>
        {row.levels.length > 0 && <span>附近自设价位</span>}
        <small>截至 {brief(row.bars.at(-1)?.time)}</small>
      </div>
    </div>
  )
}

function Factors({ row }: { row: Contract }) {
  const a = row.analysis,
    active = row.mode === 'live' || row.mode === 'observe'
  return (
    <div className="panel box sFactors">
      <div className="sectionTitle">
        <h2>
          <Activity className="mint" size={18} />
          原始因子观察
        </h2>
        <small>5 分钟 · 仅对照</small>
      </div>
      <div className="sVerdict">
        <strong className="muted">
          {active ? '观察样本' : row.mode === 'idle' ? '收盘回放' : status[row.mode] || '仅观察'}
        </strong>
        <span>
          {active ? '因子得分' : '历史得分'} <b>{a?.ready ? signed(a.score, 0) : '—'}</b>
        </span>
      </div>
      <div className="sScale">
        <i style={{ left: 50 + (a?.score || 0) / 2 + '%' }} />
      </div>
      <div className="sScaleLabels">
        <span>偏空 −50</span>
        <span>观望</span>
        <span>+50 偏多</span>
      </div>
      <p className="sReason">
        固定权重仅用于对照，不触发方向提醒。{!active && '展示末根已完成分钟线的历史得分。'}
      </p>
      {a?.ready ? (
        <div className="sFactorList">
          {a.factors.map((f) => (
            <div key={f.name}>
              <span>{f.name}</span>
              <span>{f.value}</span>
              <b className={tone(f.points)}>{signed(f.points, 0)}</b>
            </div>
          ))}
        </div>
      ) : (
        <p className="note">{a?.reason || '等待有效数据'}</p>
      )}
      <p className="note">得分采用固定权重，不能解读为上涨概率。</p>
    </div>
  )
}

function Pins({ row, run, busy }: { row: Contract; run: Run; busy: boolean }) {
  const [price, setPrice] = useState(''),
    [direction, setDirection] = useState('both')
  return (
    <div className="panel box sPins">
      <div className="sectionTitle">
        <h2>
          <Crosshair size={18} className="mint" />
          价位哨兵
        </h2>
        <small>自设 {row.levels.length} / 12</small>
      </div>
      <div className="sLevels">
        {row.analysis?.levels.map((l) => (
          <div key={l.name}>
            <small>{l.name}</small>
            <b>{num(l.price, 2)}</b>
          </div>
        ))}
      </div>
      <form
        className="sForm"
        onSubmit={async (e) => {
          e.preventDefault()
          if (await run({ op: 'pin', symbol: row.symbol, price: Number(price), direction })) setPrice('')
        }}
      >
        <input
          aria-label="提醒价格"
          required
          min="0.0001"
          max="1000000"
          step="any"
          type="number"
          placeholder="提醒价格"
          value={price}
          onChange={(e) => setPrice(e.target.value)}
        />
        <select aria-label="穿越方向" value={direction} onChange={(e) => setDirection(e.target.value)}>
          {Object.entries(directions).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <button className="btn primary" disabled={busy || row.levels.length >= 12}>
          <Plus size={15} />
          设桩
        </button>
      </form>
      <div className="sTags">
        {row.levels.map((l) => (
          <button
            key={l.name + l.direction}
            title="移除价位"
            onClick={() => run({ op: 'unpin', symbol: row.symbol, price: l.price, direction: l.direction })}
            disabled={busy}
          >
            {directions[l.direction]} {l.price}
            <X size={14} />
          </button>
        ))}
      </div>
      <p className="note">
        自动跟踪区间高低点与分段均价。自设价位在连续快照触及或穿越时提醒，同价同向冷却 90 秒。
      </p>
    </div>
  )
}

function ResultLine({ label, stats }: { label: string; stats: Stat }) {
  return (
    <div className="sResult">
      <span>{label}</span>
      <span>{stats.samples}</span>
      <span>{stats.samples ? num((100 * stats.wins) / stats.samples, 1) + '%' : '—'}</span>
      <b className={stats.samples ? tone(stats.net) : 'muted'}>
        {stats.samples ? signed(stats.net, 2) : '—'}
      </b>
    </div>
  )
}

function SessionReview({ row }: { row: Contract }) {
  const [id, choose] = useState('')
  const { latest, history, error, next_date } = row.review
  const record = history.find((h) => h.id === id) || latest
  return (
    <div className="panel box sPair">
      <div className="sectionTitle">
        <h2>
          <ListChecks size={18} className="mint" />
          原始信号两日回归 <small>{row.symbol} · 仅对照</small>
        </h2>
        {history.length > 0 && (
          <select aria-label="期货两日回归历史" value={id} onChange={(e) => choose(e.target.value)}>
            <option value="">最近一期</option>
            {history.map((h) => (
              <option value={h.id} key={h.id}>
                {h.dates.join(' 至 ')} · 版本 {h.revision}
              </option>
            ))}
          </select>
        )}
        <small>{error ? '等待重试' : next_date ? '下次收盘后更新 ' + next_date : '待获取完整数据'}</small>
      </div>
      {error && (
        <p className="note warn">
          {error}。{latest ? '保留上次成功结果。' : '本轮未生成报告。'}
        </p>
      )}
      {record ? (
        <>
          <div className="sResultsGrid">
            <div>
              <h3>
                在线观察{' '}
                <small>
                  漏评 {record.journal.missed} · 待评 {record.journal.pending}
                </small>
              </h3>
              <div className="sResult">
                <small>方向</small>
                <small>已评</small>
                <small>净胜率</small>
                <small>净点数</small>
              </div>
              <ResultLine stats={record.journal.long} label="偏多" />
              <ResultLine stats={record.journal.short} label="偏空" />
              <ResultLine stats={record.journal} label="合计" />
            </div>
            <div>
              <h3>
                两日回放{' '}
                <small>
                  完整 {record.minutes} 根分钟线 · 往返 {record.cost} 点
                </small>
              </h3>
              <div className="sResult">
                <small>方向</small>
                <small>样本</small>
                <small>净胜率</small>
                <small>净点数</small>
              </div>
              <ResultLine stats={record.replay.long} label="偏多" />
              <ResultLine stats={record.replay.short} label="偏空" />
              <ResultLine stats={record.replay} label="合计" />
            </div>
          </div>
          <p className="note">
            {record.dates.join(' 至 ')} · 版本 {record.revision} · {bj(record.created)}{' '}
            生成。在线观察按每笔登记成本计算，两日回放单独统计。两项均不用于方向提醒。
          </p>
        </>
      ) : (
        !error && <p className="note">等待最近两个已收盘交易日的完整分钟线。点击「联网刷新」可重新核验。</p>
      )}
      {record &&
        (record.validation?.length ? (
          <details className="sArchivedProof">
            <summary>
              本版来源 · {record.validation.map((d) => d.contract + ' ' + d.selected).join(' / ')}
            </summary>
            <Evidence days={record.validation} />
          </details>
        ) : (
          <p className="note warn">早期版本未记录跨源核验依据。</p>
        ))}
    </div>
  )
}

function Results({ row, edit }: { row: Contract; edit: () => void }) {
  const { replay: r, book: b } = row
  return (
    <div className="panel box sResults">
      <div className="sectionTitle">
        <h2>
          <ListChecks className="mint" size={18} />
          原始预测观察
        </h2>
        <button className="textbtn" onClick={edit}>
          对照成本 {num(row.cost)} 点 · 修改
        </button>
      </div>
      <div className="sResultsGrid">
        <div>
          <h3>
            在线观察 <small>漏评 {b.missed} 笔</small>
            <a className="sExport" href={'/api/sentinel/journal/' + row.symbol} download>
              导出 CSV
            </a>
          </h3>
          <div className="sResult">
            <small>方向</small>
            <small>已评</small>
            <small>净胜率</small>
            <small>净点数</small>
          </div>
          <ResultLine stats={b.long} label="偏多" />
          <ResultLine stats={b.short} label="偏空" />
          <ResultLine stats={b} label="合计" />
          <p className="note">
            {b.pending
              ? '观察中 · ' + sides[b.pending.side] + ' ' + b.pending.price + ' → ' + b.pending.due.slice(11)
              : b.samples
                ? '当前没有待复核的观察样本'
                : '等待盘中首笔观察，历史回放单独统计。'}
          </p>
        </div>
        <div>
          <h3>
            分钟回放 <small>{r ? r.days + ' 个交易日 · ' + r.windows + ' 个窗口' : '尚无数据'}</small>
          </h3>
          {r && (
            <>
              <div className="sResult">
                <small>方向</small>
                <small>样本</small>
                <small>净胜率</small>
                <small>净点数</small>
              </div>
              <ResultLine stats={r.long} label="偏多" />
              <ResultLine stats={r.short} label="偏空" />
              <ResultLine stats={r} label="合计" />
              <p className={'note ' + (r.net <= 0 ? 'warn' : '')}>
                {r.net <= 0 ? '回放扣费后未盈利。' : ''}截至 {brief(r.asof)}
              </p>
            </>
          )}
        </div>
      </div>
      <p className="note">
        每笔跟踪 5 分钟，扣成本后为正计胜。回放按下一分钟开盘模拟进入。仅用于对照研究，不触发方向提醒。
      </p>
      {b.recent.length > 0 && (
        <details>
          <summary>查看最近 {b.recent.length} 笔在线观察</summary>
          {b.recent.map((t) => (
            <p key={t.time}>
              {brief(t.time)} {sides[t.side]} {t.price} → {t.end.slice(11)} {t.exit} · 成本 {t.cost} · 净{' '}
              {signed(t.net)} 点
            </p>
          ))}
        </details>
      )}
    </div>
  )
}

export function Sentinel() {
  const [data, set] = useState<State>(),
    [selected, select] = useState(localStorage.getItem('sentinel') || 'IF0'),
    [error, fail] = useState(''),
    [disconnected, lost] = useState(false),
    [busy, work] = useState(false),
    [modal, show] = useState<'' | 'help' | 'cost' | 'add' | 'remove'>(''),
    [value, input] = useState('')
  const sequence = useRef(0)
  const load = useCallback(async () => {
    const request = ++sequence.current
    try {
      const response = await fetch('/api/sentinel', { signal: AbortSignal.timeout(6000) })
      if (!response.ok) throw new Error()
      const next: State = await response.json()
      if (request === sequence.current) {
        set(next)
        lost(false)
      }
    } catch {
      if (request === sequence.current) lost(true)
    }
  }, [])
  useEffect(() => {
    if (busy) return
    if (!data && !disconnected) void load()
    const t = setInterval(
      () => void load(),
      disconnected
        ? 3000
        : data?.syncing || !data?.last_scan
          ? 1500
          : data.clock.state === 'open'
            ? 6500
            : 15000,
    )
    const wake = () => {
      if (!document.hidden) void load()
    }
    document.addEventListener('visibilitychange', wake)
    return () => {
      clearInterval(t)
      document.removeEventListener('visibilitychange', wake)
    }
  }, [busy, data, load, disconnected])
  const choose = (symbol: string) => {
    select(symbol)
    localStorage.setItem('sentinel', symbol)
    fail('')
  }
  const close = () => {
    show('')
    fail('')
  }
  const run: Run = async (body) => {
    ++sequence.current
    work(true)
    fail('')
    try {
      const next = await api<State>('sentinel', 'POST', body)
      set(next)
      lost(false)
      close()
      if (body.op === 'add') choose(String(body.symbol))
      if (body.op === 'remove') choose('IF0')
      return true
    } catch (e) {
      fail((e as Error).message)
      return false
    } finally {
      work(false)
    }
  }
  if (disconnected) return <ErrorNote>哨兵连接中断，已隐藏方向提示。正在重试…</ErrorNote>
  if (!data) return <Loading text="连接本机哨兵" />
  const row = data.contracts.find((i) => i.symbol === selected) || data.contracts[0]
  const clock = data.clock
  const live = clock.state === 'open'
  const paused = !data.enabled ? '监控暂停' : !live ? states[clock.state] : row.issue ? '行情待核验' : ''
  const phase = !data.enabled
    ? '已暂停'
    : live
      ? '盘中扫描'
      : clock.state === 'preopen'
        ? '盘前准备'
        : states[clock.state] + '待命'
  return (
    <section className="page sentinel">
      <div className="sToolbar">
        <div className="sTitle">
          <h1>期货哨兵</h1>
          <span className={data.enabled ? 'sState' : 'sState sOff'}>
            <Radio size={15} />
            {phase}
          </span>
          <button className="icon" aria-label="哨兵说明" onClick={() => show('help')}>
            <CircleHelp size={17} />
          </button>
        </div>
        <div className="sActions">
          <button
            className="btn"
            disabled={busy}
            onClick={() => {
              input('')
              show('add')
            }}
          >
            <Plus size={16} />
            添加合约
          </button>
          {data.desktop && (
            <button
              className={'btn ' + (data.notify ? 'chosen' : '')}
              disabled={busy}
              aria-pressed={data.notify}
              title={data.notify ? '关闭系统通知' : '开启 macOS 本机通知'}
              onClick={() => run({ op: 'notifications', notify: !data.notify })}
            >
              {data.notify ? <Bell size={15} /> : <BellOff size={15} />}
              {data.notify ? '通知已开' : '开启通知'}
            </button>
          )}
          <button
            className="btn"
            disabled={busy}
            onClick={() => run({ op: data.enabled ? 'disable' : 'enable' })}
          >
            {data.enabled ? <Pause size={14} /> : <Play size={14} />}
            {data.enabled ? '暂停监控' : '恢复监控'}
          </button>
          <button
            className="btn primary"
            disabled={busy || data.syncing}
            onClick={() => run({ op: 'refresh' })}
          >
            <RefreshCw size={14} className={busy || data.syncing ? 'spin' : ''} />
            联网刷新
          </button>
        </div>
      </div>
      <div className="sTiming">
        <span>中金所 · 盘中每 {data.interval} 秒扫描 · 1 分钟线</span>
        <span>最近扫描 {brief(data.last_scan)}</span>
        <span>
          {!data.enabled
            ? '自动任务已暂停'
            : live
              ? '当前快照距今约 ' + (row.age ?? '—') + ' 秒'
              : clock.state === 'break'
                ? '下午 13:00 恢复'
                : clock.next_open
                  ? '下次开盘 ' + bj(clock.next_open)
                  : clock.calendar_note}
        </span>
      </div>
      {error && !modal && <ErrorNote>{error}</ErrorNote>}
      {data.notice_error && <ErrorNote>{data.notice_error}</ErrorNote>}
      <div className="sContracts">
        {data.contracts.map((r) => {
          const change = movement(r)
          const signal =
            isMain(r.symbol) && data.enabled && live && !r.issue
              ? r.symbol === 'IH0'
                ? nightSide(r.ihNight)
                : alertSide(r.swing)
              : null
          const label = r.issue
            ? '需核验'
            : !data.enabled
              ? '已暂停'
              : !live
                ? states[clock.state]
                : signal
                  ? sides[signal]
                  : '仅观察'
          return (
            <button
              type="button"
              key={r.symbol}
              className={'panel sCard ' + (r.symbol === row.symbol ? 'sSelected' : '')}
              onClick={() => choose(r.symbol)}
              aria-pressed={r.symbol === row.symbol}
            >
              <div>
                <b>{r.symbol}</b>
                <span>{r.name}</span>
                <small className={r.issue ? 'warn' : sideClass(signal)}>{label}</small>
              </div>
              <div>
                <strong>{num(r.quote?.price ?? null, 1)}</strong>
                <span className={tone(change)}>{pct(change)}</span>
              </div>
            </button>
          )
        })}
      </div>
      {row.symbol === 'IH0' ? (
        <NightPanel night={row.ihNight} paused={paused} />
      ) : (
        isMain(row.symbol) && (
          <SwingPanel key={'swing-' + row.symbol} symbol={row.symbol} swing={row.swing} paused={paused} />
        )
      )}
      <div className="sGrid">
        <ChartPanel row={row} remove={() => show('remove')} />
        <Factors row={row} />
        <Results
          row={row}
          edit={() => {
            input(String(row.cost))
            show('cost')
          }}
        />
        <Pins key={row.symbol} row={row} run={run} busy={busy} />
      </div>
      {isMain(row.symbol) && (
        <>
          {row.symbol === 'IH0' && <SwingPanel symbol={row.symbol} swing={row.swing} paused={paused} />}
          <RiskPanel key={'risk-' + row.symbol} symbol={row.symbol} risk={row.risk} />
          <MultiPanel key={'multi-' + row.symbol} symbol={row.symbol} multi={row.multi} />
          <RegimePanel key={'regime-' + row.symbol} symbol={row.symbol} regime={row.regime} />
          <LearningPanel
            key={'learning-' + row.symbol}
            symbol={row.symbol}
            learning={row.learning}
            cost={row.cost}
            due={!!row.review.next_date && clock.last_close_date >= row.review.next_date}
          />
        </>
      )}
      <SessionReview key={row.symbol} row={row} />
      <div className="panel box sLog">
        <div className="sectionTitle">
          <h2>
            <History size={18} className="mint" />
            哨兵动态
          </h2>
          <small>全部合约 · 最近 150 条历史记录，当前方向提醒以合约主面板为准</small>
        </div>
        {!data.events.length ? (
          <p className="note">暂无动态。触发价位、量价异动、方向变化和行情异常时会自动记录。</p>
        ) : (
          <div className="sEvents">
            {data.events.map((e, i) => (
              <div
                key={i}
                className={
                  e.kind === 'risk' || e.kind === 'anomaly'
                    ? 'warn'
                    : e.kind === 'long' || e.kind === 'up'
                      ? 'up'
                      : e.kind === 'short' || e.kind === 'down'
                        ? 'down'
                        : ''
                }
              >
                <small>{brief(e.time)}</small>
                <b>{e.symbol}</b>
                <span>{e.text}</span>
              </div>
            ))}
          </div>
        )}
      </div>
      <p className="note">
        行情来自中金所、天勤、新浪、东方财富等公开渠道，可能延迟。主连可能换月。关掉网页后本机服务仍会监控，休眠、断网或退出登录会中断。仅作研究，不自动下单。
      </p>
      {modal && (
        <Dialog
          title={
            modal === 'help'
              ? '哨兵如何判断'
              : modal === 'add'
                ? '添加月份合约'
                : modal === 'remove'
                  ? '移除 ' + row.symbol
                  : row.symbol + ' · 调整原始信号对照成本'
          }
          close={close}
        >
          {modal === 'help' ? (
            <>
              <h3>扫描与设桩</h3>
              <p>
                中金所交易日北京时间 09:30–11:30、13:00–15:00
                扫描。指定月份需手动添加，仅供观察和价位提醒。自动价位取前 15
                分钟高低点和本段成交量加权均价估算值。相邻快照间隔超过 35
                秒时不推断穿越。轮询可能漏掉两次扫描之间的触价。
              </p>
              <h3>方向提醒</h3>
              <p>
                IH0 仅由五年隔夜模型判断，IF0、IC0、IM0
                由波段与隔夜模型判断。多头和空头分别检验，历史和在线模拟都达标，才可在交易时段提醒。
                原日内风控、多周期共振和 5 分钟趋势与反转保留为历史对照。全程不自动下单。
              </p>
              <h3>行情异常</h3>
              <p>
                临近休盘、快照超过 25 秒、分钟线超过 90 秒、同刻价格冲突、盘口缺边或价差超过 2
                点时暂停判断。单分钟量或价格变动达到前 15 分钟均量或平均真实波幅的 3 倍，或 5 分钟持仓变化达到
                1% 时，记录异动并冷却 5 分钟。
              </p>
              <h3>原始信号复盘</h3>
              <p>
                原始规则仅作对照，不参与方向提醒。连续满 20
                根分钟线后，均线差、分段均价、突破、量比和增仓分别贡献最多 30、20、25、15 和 10 分。总分 ≥ 50
                记为偏多样本，≤ −50 记为偏空样本。 5 分钟到期后取 30
                秒内首个有效快照，超时计漏评。每两个交易日自动复盘。
              </p>
              <p className="note">
                日线微调规则与分钟策略独立。分钟线回放忽略盘口和成交约束。监控随本机服务运行，通知需允许 macOS
                显示。所有判断均可能失误。
              </p>
            </>
          ) : modal === 'remove' ? (
            <>
              <p>停止监控该合约。再次添加时会恢复价位和观察记录。</p>
              <button
                className="btn danger"
                disabled={busy}
                onClick={() => run({ op: 'remove', symbol: row.symbol })}
              >
                确认移除
              </button>
            </>
          ) : (
            <>
              <p>
                {modal === 'add'
                  ? '输入 IF、IH、IC 或 IM 和四位合约年月，例如 IF2701。最多额外监控 4 个合约。'
                  : '仅调整原始信号对照成本，不影响方向提醒或其他模型。已有观察记录保留原成本。'}
              </p>
              <form
                className="sForm"
                onSubmit={(e) => {
                  e.preventDefault()
                  void run(
                    modal === 'add'
                      ? { op: 'add', symbol: value.trim().toUpperCase() }
                      : { op: 'cost', symbol: row.symbol, cost: Number(value) },
                  )
                }}
              >
                {modal === 'add' ? (
                  <input
                    required
                    aria-label="月份合约代码"
                    placeholder="IF2701"
                    maxLength={6}
                    value={value}
                    onChange={(e) => input(e.target.value)}
                  />
                ) : (
                  <input
                    required
                    aria-label="往返成本"
                    type="number"
                    step="0.01"
                    min={0}
                    max={100}
                    value={value}
                    onChange={(e) => input(e.target.value)}
                  />
                )}
                <button className="btn primary" disabled={busy}>
                  {busy ? '正在校验…' : modal === 'add' ? '联网添加' : '联网重算'}
                </button>
              </form>
            </>
          )}
          {error && <ErrorNote>{error}</ErrorNote>}
        </Dialog>
      )}
    </section>
  )
}
