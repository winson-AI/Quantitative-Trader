import { History, ChevronDown, type LucideIcon } from 'lucide-react'
import { num, signed, tone } from './types'

export type Direction = 'long' | 'short'
type Charges = { open: number; close: number; tick: number; slip: number }
type Pnl = { gross: number; fees: number; slippage: number; net: number; stress: number }
type Trade = Pnl & {
  time: string
  kind: string
  entry: number
  exit: number
  exitTime?: string
  exitReason?: string
  stop?: number
  target?: number
  initialStop?: number
  initialTarget?: number
}
export type Stats = Pnl & {
  samples: number
  wins: number
  correct: number
  mean: number
  drawdown: number
  types: Record<string, number>
}
type Fold = {
  start: string
  end: string
  label: string
  stats: Stats
  baseline: Stats
  error: string
}
type Result = {
  horizon?: 15 | 30 | 60
  label: string
  passed: boolean
  reasons: string[]
  folds: Fold[]
  roll: Stats
  rollBaseline: Stats
  train: Stats
  trainBaseline: Stats
  test: Stats
  baseline: Stats
  days: Stats[]
  trades: Trade[]
  positive: number
}
export type Trial = {
  start: string
  through: string
  trainDays: number
  foldDays: number
  testDates: string[]
  fees: Charges
  long: Result
  short: Result
}
type Live = {
  stats: Stats
  missed: number
  days: number
  good?: number
  recentStress?: number
}
export type Regime = {
  busy: boolean
  current: boolean
  error: string
  fees: Charges
  latest: Trial | null
  forward: Record<Direction, Live>
}

export const names = { long: '多头', short: '空头' }

const rate = (s: Stats, n = s.wins) => (s.samples ? num((100 * n) / s.samples, 1) + '%' : '—')
export const points = (n: number | null) => <b className={tone(n)}>{signed(n)}</b>
export const mean = (s?: Pick<Stats, 'samples' | 'mean'>) => points(s?.samples ? s.mean : null)

function StatsRow({ name, data, baseline }: { name: string; data: Stats; baseline?: Stats }) {
  return (
    <tr className={name === '独立两日' ? 'sRegimeTest' : undefined}>
      <th scope="row">{name}</th>
      <td data-title="笔数">{data.samples}</td>
      <td data-title="净胜率">{rate(data)}</td>
      <td data-title="单笔净">{mean(data)}</td>
      <td data-title="对照均值">{mean(baseline)}</td>
      <td data-title="净点数">{points(data.samples ? data.net : null)}</td>
      <td data-title="压力净">{points(data.samples ? data.stress : null)}</td>
    </tr>
  )
}

function Breakdown({ stats, name }: { stats: Stats; name: string }) {
  if (!stats.samples) return null
  const scene = Object.entries(stats.types).map(([kind, count]) => kind + ' ' + count + ' 笔')
  return (
    <p>
      <strong>{name}</strong> · 方向准确率 {rate(stats, stats.correct)} · 回撤 {num(stats.drawdown)} 点
      <br />
      毛点数 {signed(stats.gross)} · 手续费 {num(stats.fees)} · 滑点 {num(stats.slippage)}
      {scene.length > 0 && <small>{scene.join(' · ')}</small>}
    </p>
  )
}

function WalkForward({ trial, side }: { trial: Trial; side: Direction }) {
  const model = trial[side]
  return (
    <details>
      <summary>
        {names[side]}滚动验证 · 净正 {model.positive} / {model.folds.length} 段
      </summary>
      <div className="sRegimeFolds">
        {model.folds.map((f, i) => (
          <div key={f.start}>
            <div className="sRegimeRow">
              <b>
                第 {i + 1} 段 · {f.start} 至 {f.end}
              </b>
              <span className={f.error ? 'warn' : 'mint'}>{f.error || '通过'}</span>
            </div>
            <small>{f.label}</small>
            <p>
              {f.stats.samples} 笔 · 单笔净 {mean(f.stats)} · 对照 {mean(f.baseline)} · 净{' '}
              {points(f.stats.samples ? f.stats.net : null)} · 压力净{' '}
              {points(f.stats.samples ? f.stats.stress : null)}
            </p>
          </div>
        ))}
      </div>
    </details>
  )
}

function Ledger({ side, model, live }: { side: Direction; model: Result; live: Live }) {
  return (
    <details>
      <summary>
        {names[side]}费用与逐笔回放 · 独立检验 {model.test.samples} 笔
      </summary>
      <Breakdown stats={model.roll} name="滚动合计" />
      <Breakdown stats={model.test} name="独立检验" />
      <Breakdown stats={live.stats} name="在线对照" />
      {!!model.trades.length && (
        <div className="sRegimeLedger" tabIndex={0} aria-label={names[side] + '独立检验逐笔回放'}>
          {model.trades.map((trade) => (
            <div key={trade.time}>
              <div className="sRegimeRow">
                <strong>
                  {trade.time.slice(5, 16)} · {trade.kind}
                </strong>
                <span>
                  净 {points(trade.net)} · 压力净 {points(trade.stress)}
                </span>
              </div>
              <small>
                模拟 {num(trade.entry, 1)} → {num(trade.exit, 1)} · 毛 {signed(trade.gross)} · 手续费{' '}
                {num(trade.fees)} · 滑点 {num(trade.slippage)}
              </small>
              {trade.exitTime && (
                <small>
                  {trade.exitTime.slice(11, 16)} · {trade.exitReason} · 止损 {num(trade.initialStop ?? null)}{' '}
                  → {num(trade.stop ?? null)} · 目标 {num(trade.initialTarget ?? null)} →{' '}
                  {num(trade.target ?? null)}
                </small>
              )}
            </div>
          ))}
        </div>
      )}
    </details>
  )
}

type ModelProps = { trial: Trial; regime: Regime; side: Direction }
export function DirectionPanel({ trial, regime, side }: ModelProps) {
  const model = trial[side]
  const live = regime.forward[side]
  return (
    <section className="sRegimeSide">
      <div className="sRegimeRow">
        <h3>
          {names[side]}
          {model.horizon ? '验证' : '对照'}
        </h3>
        <b className={model.passed ? 'muted' : 'warn'}>{model.passed ? '对照通过' : '对照未通过'}</b>
      </div>
      <small>{model.label}</small>
      <table aria-label={names[side] + '模型验证结果，点数单位为指数点'}>
        <thead>
          <tr>
            <th scope="col">区间</th>
            <th scope="col">笔数</th>
            <th scope="col">净胜率</th>
            <th scope="col">单笔净</th>
            <th scope="col">对照均值</th>
            <th scope="col">净点数</th>
            <th scope="col">压力净</th>
          </tr>
        </thead>
        <tbody>
          <StatsRow name="最终训练" data={model.train} baseline={model.trainBaseline} />
          <StatsRow name="滚动合计" data={model.roll} baseline={model.rollBaseline} />
          <StatsRow name="独立两日" data={model.test} baseline={model.baseline} />
          <StatsRow name="在线对照" data={live.stats} />
        </tbody>
      </table>
      <p className="sRegimeDaily">
        {model.days.map((day, i) => (
          <span key={trial.testDates[i]}>
            {trial.testDates[i].slice(5)} · {day.samples} 笔 · 净 {points(day.samples ? day.net : null)}
          </span>
        ))}
      </p>
      {!!model.reasons.length && <p className="warn">{model.reasons.join('。')}</p>}
      {live.days > 0 && live.good != null && (
        <small>
          压力盈利 {live.good} / {live.days} 日
          {live.recentStress != null && (
            <>
              {' '}
              · 近 {Math.min(live.stats.samples, 10)} 笔压力净 {points(live.recentStress)} 点
            </>
          )}
        </small>
      )}
      <WalkForward trial={trial} side={side} />
      <Ledger side={side} model={model} live={live} />
    </section>
  )
}

function Rules({ trial, fees }: { trial: Trial | null; fees: Charges }) {
  return (
    <details className="sRegimeRules">
      <summary>5 分钟检验方法与费用假设</summary>
      <p>
        按方向独立选择参数。每次用前 {trial?.trainDays ?? 60} 个交易日训练，再验证随后 {trial?.foldDays ?? 12}{' '}
        日，滚动验证 5 次。最终参数锁定后，才检验最近两个交易日。回放按下一分钟开盘模拟进入，第 5
        分钟收盘退出。
      </p>
      <p>
        最终训练与滚动合计各至少 60 笔，每段滚动至少 12 笔，两日独立检验至少 6 笔。
        各项均须压力成本后盈利，且单笔净点数优于同期同费率的原始信号。独立检验两日还须逐日盈利。
      </p>
      <Pricing fees={fees} />
    </details>
  )
}

export function Pricing({ fees, multiplier }: { fees: Charges; multiplier?: number }) {
  const standard = fees.open === 0.92 && fees.close === 2.99
  return (
    <p>
      {multiplier ? '盈亏以元计，每手每点 ' + multiplier + ' 元。' : '所有盈亏均为指数点。'}按
      {standard ? (
        <a
          className="mint"
          href="https://www.bocifco.com/newsinfo.aspx?cid=7&id=49925"
          target="_blank"
          rel="noreferrer"
        >
          中银国际期货公示示例
        </a>
      ) : (
        '本地配置'
      )}
      估算手续费，开仓万分之 {fees.open}，平今万分之 {fees.close}。滑点每边 {fees.slip} 跳，每跳{' '}
      {num(fees.tick, 1)} 点，压力测试每边再加 1 跳。实际交易成本可能不同。
    </p>
  )
}

type ArchiveProps = {
  symbol: string
  title: string
  period: string
  icon: LucideIcon
  unit?: string
  trial?: (Pick<Trial, 'through'> & Record<Direction, { test: Pick<Stats, 'samples' | 'net'> }>) | null
}

export function ArchiveHeader({ symbol, title, period, icon: Icon, trial, unit = '净点' }: ArchiveProps) {
  return (
    <summary>
      <h2>
        <Icon className="mint" size={18} />
        {title}
        <small>
          {symbol} · {period}历史对照
        </small>
        {trial && (
          <small>
            {trial.through} · 两日{unit}　多头 {points(trial.long.test.samples ? trial.long.test.net : null)}
            　空头 {points(trial.short.test.samples ? trial.short.test.net : null)}
          </small>
        )}
        <ChevronDown className="mint" size={17} />
      </h2>
    </summary>
  )
}

export function RegimePanel({ symbol, regime }: { symbol: string; regime?: Regime | null }) {
  const trial = regime?.latest
  return (
    <details className="panel box sRegime sRegimeArchive">
      <ArchiveHeader symbol={symbol} title="趋势与反转" period="5 分钟" icon={History} trial={trial} />
      <p>固定持有 5 分钟的历史对照研究，仅供复盘，不参与方向提醒。</p>
      {regime?.error && <p className="warn">{regime.error}</p>}
      {regime?.busy && <p>正在更新历史对照…</p>}
      {regime && trial ? (
        <>
          <small>
            {regime.current && !regime.error ? '研究区间' : '上期记录'} {trial.start} 至 {trial.through}
          </small>
          <div className="sRegimeGrid">
            <DirectionPanel regime={regime} trial={trial} side="long" />
            <DirectionPanel regime={regime} trial={trial} side="short" />
          </div>
        </>
      ) : (
        !regime?.busy && !regime?.error && <p>尚无历史对照记录。</p>
      )}
      {regime && <Rules fees={trial?.fees ?? regime.fees} trial={trial ?? null} />}
    </details>
  )
}
