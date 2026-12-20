import { useEffect, useState } from 'react'
import {
  ArrowRight,
  ChartNoAxesCombined,
  CheckCircle2,
  CircleHelp,
  Download,
  FileSpreadsheet,
  History,
  ListFilter,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Upload,
  WandSparkles,
} from 'lucide-react'
import { api, bj, Dashboard, Equity, num, pct, shortCode, signed, strategies, Strategy, tone } from './types'
import { Dialog, ErrorNote, Loading } from './shared'
import { EquityChart } from './charts'
import { Memory, Pair, PairSummary, ReviewPanel } from './review'

type Values = Record<string, number>
type Field = { label: string; min: number; max: number; unit: string; default: number; step: number }
type Fields = Record<string, Field>
type Ticks = {
  count: number
  days: number
  start: string
  end: string
  last_date: string
  stop_loss: number
  take_profit: number
  notes: string[]
}
type Proposed = { params: Values; recognized: string[]; unmatched: string[]; ticks: Ticks | null }
type Result = {
  return_pct: number
  drawdown_pct: number
  sharpe: number | null
  trades: number
  exits: number
  start: string
  end: string
}
type Side = {
  full: Result
  recent: Result
  reason: string
  condition: string
  signal: 'bullish' | 'neutral' | 'bearish'
}
type Run = {
  two_day?: Pair
  id: string
  base_id: string | null
  created: string
  symbol: string
  fee: number
  original: Values
  params: Values
  before: Side
  after: Side
  equity: Equity[]
  recent_days: number
  later_days: number | null
  tick_summary: Ticks | null
  recognized: string[]
  market_data: {
    date: string
    fetched: string
    source: string
    verification: string
    count: number
    url: string
  }
}
type Rules = { base_id: string | null; fields: Fields; params: Values; history: Run[]; library: Memory[] }
type Props = {
  data: Dashboard
  symbol: string
  select: (s: string) => void
  strategy: Strategy
  change: (s: Strategy) => void
  refresh: () => Promise<void>
}
const example = {
  trend: '短均线10日，长均线60日，年化波动率上限35%',
  breakout: '突破30日新高，跌破15日低点退出',
  reversion: '布林带周期15日，标准差倍数2.5',
}
const risk = '止损5%，止盈12%，最多持有20天'
const tabs = [
  ['experience', '交易经验'],
  ['ticks', 'Tick 数据'],
  ['manual', '手动设置'],
] as const
type Mode = (typeof tabs)[number][0]
const labels = { bullish: '偏多', neutral: '观望', bearish: '偏弱' }
const isSame = (a: Values, b: Values) => Object.entries(a).every(([k, v]) => b[k] === v)
const title = (r: Run) =>
  bj(r.created) + ' · ' + (r.tick_summary ? 'Tick 数据' : r.recognized.length ? '交易经验' : '手动设置')
const diff = (r: Run, fields: Fields) =>
  Object.keys(r.params)
    .filter((k) => r.params[k] !== r.original[k])
    .map((k) => fields[k].label + ' ' + r.original[k] + ' → ' + r.params[k] + fields[k].unit)

function Comparison({ r, fields }: { r: Run; fields: Fields }) {
  const [window, setWindow] = useState<'recent' | 'full'>('recent')
  const a = r.before[window],
    b = r.after[window]
  const delta = b.return_pct - a.return_pct,
    draw = b.drawdown_pct - a.drawdown_pct
  const message =
    !a.trades && !b.trades
      ? '两套规则均未成交'
      : delta === 0 && draw === 0
        ? '收益和回撤未变化'
        : (delta > 0 ? '收益提高' : delta < 0 ? '收益下降' : '收益持平') +
          '，' +
          (draw > 0 ? '回撤收窄' : draw < 0 ? '回撤扩大' : '回撤持平')
  const rows = [
    ['累计收益', pct(a.return_pct), pct(b.return_pct), signed(delta) + ' 个百分点', tone(delta)],
    ['最大回撤', pct(a.drawdown_pct), pct(b.drawdown_pct), signed(draw) + ' 个百分点', tone(draw)],
    [
      '年化夏普',
      num(a.sharpe),
      num(b.sharpe),
      a.sharpe != null && b.sharpe != null ? signed(b.sharpe - a.sharpe) : '—',
      '',
    ],
    ['成交次数', a.trades, b.trades, signed(b.trades - a.trades, 0), ''],
    ['风控触发', a.exits, b.exits, signed(b.exits - a.exits, 0), ''],
  ] as const
  return (
    <div className="comparison">
      <div className="auditSource">
        <ShieldCheck size={16} className="mint" />
        <span>
          {r.market_data.date} 收盘 · {r.market_data.source} · {r.market_data.verification}
        </span>
      </div>
      <div className="diffTags">
        {diff(r, fields).map((t) => (
          <span key={t}>{t}</span>
        ))}
      </div>
      {r.tick_summary && (
        <p className="note">
          Tick 样本截至 {r.tick_summary.last_date}，共 {r.tick_summary.days} 日 {r.tick_summary.count} 笔。
          {r.tick_summary.notes.slice(1).join('')}
        </p>
      )}
      {r.later_days === 0 ? (
        <ErrorNote>Tick 采样后尚无已收盘日线。当前仅为历史回放，待新行情公布后可复验。</ErrorNote>
      ) : (
        r.later_days !== null && (
          <p className="note">近期窗口仅统计 Tick 采样日之后的收益。全期结果可能包含采样期。</p>
        )
      )}
      {r.two_day && <PairSummary pair={r.two_day} tail={r.tick_summary?.last_date} />}
      <div className="sectionTitle windowBar">
        <div className="ranges">
          <button className={window === 'recent' ? 'active' : ''} onClick={() => setWindow('recent')}>
            近 {r.recent_days} 日
          </button>
          <button className={window === 'full' ? 'active' : ''} onClick={() => setWindow('full')}>
            全期
          </button>
        </div>
        <span>
          {b.start} — {b.end} · 单边 {r.fee} bp
        </span>
      </div>
      <h3>{message}</h3>
      {(!a.trades || !b.trades) && (
        <p className="note warn">该区间存在零成交的规则，空仓收益和回撤不能反映实际交易表现。</p>
      )}
      <table className="auditTable">
        <thead>
          <tr>
            <th>指标</th>
            <th>原规则</th>
            <th>微调后</th>
            <th>变化</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, left, right, change, c]) => (
            <tr key={name}>
              <td>{name}</td>
              <td>{left}</td>
              <td>{right}</td>
              <td className={c}>{change}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {window === 'recent' && (
        <>
          <div className="legend">
            <span className="mint">●　微调后</span>
            <span style={{ color: '#779aff' }}>●　原规则</span>
          </div>
          <EquityChart data={r.equity} tuning />
        </>
      )}
      <div className="signalComment">
        <b>
          收盘信号　{labels[r.before.signal]} → {labels[r.after.signal]}
        </b>
        <p>
          {r.after.reason}
          {r.after.condition}
        </p>
      </div>
      <p className="note">
        北京时间 {bj(r.market_data.fetched)} 联网获取 {r.market_data.count} 条日线。
        {r.recent_days < 20 ? '近期不足 20 日，短期样本有限。' : ''}这是历史对照，无法据此判断未来表现。
      </p>
    </div>
  )
}

function TickInfo({ ticks }: { ticks: Ticks }) {
  return (
    <div className="tickInfo">
      <b>
        {ticks.count} 笔 · {ticks.days} 个交易日 · 截至 {ticks.last_date}
      </b>
      <p>
        建议收盘止损 {ticks.stop_loss}% · 止盈 {ticks.take_profit}%
      </p>
      {ticks.notes.map((n) => (
        <p key={n} className="note">
          {n}
        </p>
      ))}
    </div>
  )
}

export function Tuning({ data, symbol, select, strategy, change, refresh }: Props) {
  const [correction, setCorrection] = useState<string>()
  const [rules, setRules] = useState<Rules>(),
    [mode, setMode] = useState<Mode>('experience')
  const [text, edit] = useState(''),
    [fee, cost] = useState('10'),
    [overrides, adjust] = useState<Record<string, string>>({})
  const [proposal, propose] = useState<Proposed>(),
    [run, display] = useState<Run>(),
    [busy, wait] = useState(''),
    [error, fail] = useState('')
  const [confirm, ask] = useState<'apply' | 'reset' | null>(null),
    [status, notify] = useState('')
  const path = 'tuning/' + encodeURIComponent(symbol) + '/' + strategy
  const list = [...data.watch, ...data.indices]
  const asset = list.find((a) => a.symbol === symbol)!
  useEffect(() => {
    let active = true
    api<Rules>(path)
      .then((v) => {
        if (active) {
          setRules(v)
          display(v.history[0])
        }
      })
      .catch((e) => {
        if (active) fail(e.message)
      })
    return () => {
      active = false
    }
  }, [path])
  if (!rules) return error ? <ErrorNote>{error}</ErrorNote> : <Loading text="正在读取策略版本" />
  const { fields, base_id, params, history } = rules
  const reset = (m: Mode, t = '') => {
    setCorrection(undefined)
    setMode(m)
    edit(t)
    adjust({})
    propose(undefined)
    fail('')
    notify('')
  }
  const correct = (source: Memory | Run) => {
    reset('manual')
    setCorrection(source.id)
    adjust(Object.fromEntries(Object.entries(source.params).map(([k, v]) => [k, String(v)])))
    cost(String(source.fee))
    notify('已载入版本 ' + source.id.slice(0, 6) + '。可修改参数后提交，原版本仍会保留。')
    document.querySelector('.proposal')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const draft = {
    symbol,
    strategy,
    ticks: mode === 'ticks' ? text : '',
    experience: mode === 'experience' ? text : '',
  }
  const preview = async () => {
    const proposal = await api<Proposed>('tuning/preview', 'POST', draft)
    propose(proposal)
    if (proposal.unmatched.length)
      throw Error('以下内容未识别或互相冲突，请修改后再提交。' + proposal.unmatched.join('、'))
    if (!Object.keys(proposal.params).length) throw Error('请填写可量化的经验或直接调整下方参数。')
    return proposal
  }
  const execute = async (task: string, action: () => Promise<void>) => {
    wait(task)
    fail('')
    notify('')
    try {
      await action()
    } catch (e) {
      fail((e as Error).message)
    } finally {
      wait('')
    }
  }
  const validate = (replay?: Run) =>
    execute('正在联网验证', async () => {
      let payload
      if (replay) payload = { symbol, strategy, base_id, fee: replay.fee, prior_id: replay.id }
      else {
        if (mode !== 'manual' && text.trim() && (!proposal || proposal.unmatched.length)) await preview()
        const params = Object.fromEntries(Object.entries(overrides).map(([k, v]) => [k, Number(v)]))
        payload = { ...draft, base_id, fee: Number(fee), params, correction_id: correction }
      }
      try {
        const record = await api<Run>('tuning/validate', 'POST', payload)
        setRules({ ...rules, history: [record, ...history].slice(0, 25) })
        display(record)
        notify('已完成联网回归，当前规则未更改。')
        if (window.innerWidth < 941) document.getElementById('result')?.scrollIntoView({ behavior: 'smooth' })
      } finally {
        void refresh()
      }
    })
  const adopt = () =>
    execute('更新规则', async () => {
      const revert = confirm === 'reset'
      ask(null)
      const next = await api<Rules>(path + '/apply', 'POST', { base_id, id: revert ? null : run!.id })
      setRules(next)
      reset(mode)
      notify(next.base_id ? '已启用个人规则。看板、回测和后续简报将使用此版本。' : '已恢复内置规则。')
      await refresh()
    })
  const editText = (v: string) => {
    edit(v)
    propose(undefined)
    fail('')
    notify('')
  }
  const fileInput = (f: File) =>
    execute('读取 CSV', async () => {
      editText('')
      if (f.size > 5 * 1024 * 1024) throw Error('文件不能超过 5 MiB。')
      let raw: string
      try {
        raw = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer())
      } catch {
        throw Error('文件解码失败，请保存为 UTF-8 编码的 CSV。')
      }
      if (!raw.trim()) throw Error('文件为空，请重新选择。')
      editText(raw)
    })
  const already = run && isSame(run.params, params)
  const stale = run && (run.market_data.date !== asset.expected || run.base_id !== base_id || !!asset.issue)
  return (
    <div className="page tuning">
      <div className="pageHeading">
        <h1>策略微调</h1>
        <p>导入交易经验或 Tick，提交后联网对比新旧规则。仅在你选择应用后生效。</p>
      </div>
      <div className="panel tuningBar">
        <label>
          标的
          <select disabled={!!busy} value={symbol} onChange={(e) => select(e.target.value)}>
            {list.map((a) => (
              <option key={a.symbol} value={a.symbol}>
                {a.name} · {shortCode(a)}
              </option>
            ))}
          </select>
        </label>
        <label>
          策略
          <select disabled={!!busy} value={strategy} onChange={(e) => change(e.target.value as Strategy)}>
            {strategies.map((s) => (
              <option key={s} value={s}>
                {data.strategies[s].name}
              </option>
            ))}
          </select>
        </label>
        <div className="activeVersion">
          <span className="mint">
            <CheckCircle2 size={15} />
            {base_id ? '个人规则已启用' : '使用内置规则'}
          </span>
          {base_id && (
            <button disabled={!!busy} onClick={() => ask('reset')} className="textbtn">
              <RotateCcw size={14} />
              恢复默认
            </button>
          )}
        </div>
      </div>
      <ReviewPanel
        key={base_id || 'default'}
        path={'review/' + encodeURIComponent(symbol) + '/' + strategy}
        version={base_id}
        library={rules.library}
        edit={correct}
        disabled={!!busy}
      />
      {status && (
        <div role="status" className="activeRule">
          {status}
        </div>
      )}
      <div className="tuneGrid">
        <form
          className="panel box proposal"
          onSubmit={(e) => {
            e.preventDefault()
            void validate()
          }}
        >
          <div className="sectionTitle">
            <h2>
              <SlidersHorizontal size={18} className="mint" />
              微调规则
            </h2>
            <button type="button" className="textbtn" disabled={!!busy} onClick={() => reset(mode)}>
              <RotateCcw size={13} />
              重置草稿
            </button>
          </div>
          <fieldset disabled={!!busy}>
            <div className="modeTabs">
              {tabs.map(([m, label]) => (
                <button
                  key={m}
                  type="button"
                  disabled={m === 'ticks' && asset.kind === 'fund'}
                  title={m === 'ticks' && asset.kind === 'fund' ? '场外基金无逐笔行情' : undefined}
                  className={m === mode ? 'on' : ''}
                  onClick={() => {
                    if (m !== mode) reset(m)
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            {mode !== 'manual' && (
              <>
                {mode === 'ticks' ? (
                  <>
                    <div className="csvActions">
                      <label className="btn">
                        <Upload size={15} />
                        选择 CSV
                        <input
                          type="file"
                          accept=".csv,.txt,.tsv"
                          hidden
                          onChange={(e) => {
                            const file = e.target.files?.[0]
                            if (file) void fileInput(file)
                            e.target.value = ''
                          }}
                        />
                      </label>
                      <a className="textbtn" href="/ticks.csv" download>
                        <Download size={14} />
                        下载模板
                      </a>
                    </div>
                    <p className="note">
                      使用交易所当地时间，按升序提供每日至少两笔成交。UTF-8 编码，最多 5 MiB、10 万笔。
                    </p>
                  </>
                ) : (
                  <p className="note">填写带数字的规则，用逗号或换行分隔。没有量化的条件会提示你修改。</p>
                )}
                <textarea
                  aria-label={mode === 'ticks' ? 'Tick 数据' : '交易经验'}
                  key={mode}
                  value={text}
                  onChange={(e) => editText(e.target.value)}
                  maxLength={mode === 'ticks' ? undefined : 1500}
                  placeholder={
                    mode === 'ticks'
                      ? 'timestamp,price,volume,symbol\n2026-06-15 09:30:01,100,200,' + symbol
                      : '例如，' + example[strategy] + '，' + risk
                  }
                />
                <div className="parseRow">
                  {mode === 'experience' ? (
                    <button
                      className="example"
                      type="button"
                      onClick={() => reset(mode, example[strategy] + '，' + risk)}
                    >
                      填入示例
                    </button>
                  ) : (
                    <small>原始 Tick 仅在本地解析，不保存</small>
                  )}
                  <button
                    type="button"
                    className="btn"
                    disabled={!text.trim()}
                    onClick={() =>
                      void execute('解析输入', async () => {
                        await preview()
                      })
                    }
                  >
                    <WandSparkles size={14} />
                    {mode === 'ticks' ? '计算阈值' : '解析经验'}
                  </button>
                </div>
                {proposal?.ticks && <TickInfo ticks={proposal.ticks} />}
                {!!proposal?.recognized.length && (
                  <p className="activeRule">已识别 {proposal.recognized.join(' · ')}</p>
                )}
              </>
            )}
            <div className="paramTitle">
              <h3>{correction ? '修正 ' + correction.slice(0, 6) : '候选参数'}</h3>
              <span>手动输入优先</span>
            </div>
            <div className="paramGrid">
              {Object.entries(fields).map(([k, f]) => {
                const current = overrides[k] ?? proposal?.params[k] ?? params[k]
                return (
                  <label key={k} className={Number(current) !== params[k] ? 'changed' : ''}>
                    {f.label}
                    <span>
                      <input
                        type="number"
                        name={k}
                        min={f.min}
                        max={f.max}
                        step={f.step}
                        required
                        value={current}
                        onChange={(e) => {
                          adjust({ ...overrides, [k]: e.target.value })
                          fail('')
                          notify('')
                        }}
                      />
                      <small>{f.unit}</small>
                    </span>
                  </label>
                )
              })}
            </div>
            <p className="note">
              止损、止盈及持仓天数设为 0 表示关闭。按日收盘检查，触发后次日开盘退出，等待基础信号重新转多。
            </p>
            <label className="feeControl">
              单边成本（基点）
              <input
                name="fee"
                type="number"
                min="0"
                max="500"
                step="0.1"
                value={fee}
                required
                onChange={(e) => cost(e.target.value)}
              />
            </label>
            {error && <ErrorNote>{error}</ErrorNote>}
            <button className="btn primary submitTune" disabled={!!busy}>
              {busy ? <RefreshCw className="spin" size={16} /> : <RefreshCw size={16} />}
              {busy || '提交并联网回归'}
            </button>
          </fieldset>
        </form>
        <div className="panel box tuningResult" id="result">
          <div className="sectionTitle">
            <h2>
              <ChartNoAxesCombined size={19} className="mint" />
              回归验证
            </h2>
            {run && (
              <select
                aria-label="验证历史"
                value={run.id}
                disabled={!!busy}
                onChange={(e) => {
                  display(history.find((r) => r.id === e.target.value))
                  fail('')
                  notify('')
                }}
              >
                {history.map((r) => (
                  <option key={r.id} value={r.id}>
                    {title(r)} · {r.id.slice(0, 4)}
                  </option>
                ))}
              </select>
            )}
          </div>
          {busy === '正在联网验证' ? (
            <Loading text="正在获取最新收盘行情，按相同成本重算两套规则…" />
          ) : run ? (
            <>
              <Comparison key={run.id} r={run} fields={fields} />
              <div className="adoptBar">
                <button className="btn" disabled={!!busy} onClick={() => void validate(run)}>
                  <RefreshCw size={14} />
                  用最新数据复验
                </button>
                <button className="textbtn" disabled={!!busy} onClick={() => correct(run)}>
                  修正此经验
                </button>
                {already ? (
                  <span className="mint">当前已启用</span>
                ) : stale ? (
                  <span className="warn">行情或规则已变化，请复验</span>
                ) : (
                  <button className="btn primary" disabled={!!busy} onClick={() => ask('apply')}>
                    应用此版本 <ArrowRight size={14} />
                  </button>
                )}
              </div>
              {error && <p className="note warn">当前显示历史结果。{error}</p>}
            </>
          ) : (
            <div className="tuneEmpty">
              <div className="auditIcon">
                <ChartNoAxesCombined size={31} />
              </div>
              <h3>等待首次验证</h3>
              <p>提交 {asset.name} 的候选规则后，这里会显示微调前后的收益曲线、回撤与交易次数。</p>
              <div className="verifySteps">
                {(
                  [
                    [FileSpreadsheet, '联网核验', '重新获取最近已收盘的日线，过期或冲突时停止验证。'],
                    [ListFilter, '同条件回测', '按统一费用对比完整历史和最近 60 个交易日。'],
                    [History, '保留版本', '验证记录保存在本机，可复验、手动启用或恢复默认。'],
                  ] as const
                ).map(([Icon, t, p]) => {
                  return (
                    <div key={t}>
                      <Icon size={17} />
                      <div>
                        <b>{t}</b>
                        <p>{p}</p>
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      </div>
      <p className="note methodNote">
        <CircleHelp size={14} /> Tick
        仅用于估算候选止盈止损阈值。回归使用联网日线，不模拟逐笔成交。历史验证只反映所选样本，反复微调可能导致过拟合。
      </p>
      {confirm && (
        <Dialog title={confirm === 'apply' ? '应用微调版本' : '恢复内置规则'} close={() => ask(null)}>
          <p>
            {asset.name} · {data.strategies[strategy].name}
          </p>
          {confirm === 'apply' && run && (
            <>
              <div className="diffTags">
                {diff(run, fields).map((s) => (
                  <span key={s}>{s}</span>
                ))}
              </div>
              {run.later_days === 0 && <ErrorNote>还没有 Tick 采样之后的行情，仅完成历史回放。</ErrorNote>}
            </>
          )}
          <p>
            此操作会更新该标的的看板、回测与后续盘前简报，保留已归档简报及经验版本。个人规则的两日复验沿用当前验证费用。
          </p>
          <div className="buttons">
            <button className="btn" onClick={() => ask(null)}>
              取消
            </button>
            <button className="btn primary" onClick={() => void adopt()}>
              {confirm === 'apply' ? '确认应用' : '确认恢复'}
            </button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
