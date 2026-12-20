import { ShieldCheck } from 'lucide-react'
import { num, pct, signed, tone } from './types'
import { ArchiveHeader, names, Pricing, type Direction, type Regime, type Stats } from './regime'

type Performance = Omit<Stats, 'types'> & {
  ddPct: number
  returnPct: number
  maxLossStreak: number
  breakers: number
  filtered: number
  avgLots: number
  maxLots: number
  exBest3: number
  skipped: number
}
type Position = { side: Direction; lots: number; entry: number; stop: number; target: number; due: string }
type Trade = Omit<Position, 'side' | 'due'> & {
  time: string
  exitTime: string
  exitReason: string
  exit: number
  initialStop: number
  initialTarget: number
  net: number
  fees: number
  slippage: number
}
type Fold = {
  trainStart: string
  trainEnd: string
  start: string
  end: string
  label: string
  stats: Performance
  error: string
}
type Model = {
  label: string
  horizon: number
  train: Performance
  roll: Performance
  test: Performance
  days: Performance[]
  folds: Fold[]
  passed: boolean
  reasons: string[]
  positive: number
  stressPositive: number
  carry: Performance
  closingBook: { equity: number; peak: number; halted: boolean }
  oneLot: Performance
  unfiltered: Performance
  trades: Trade[]
}
type Trial = Record<Direction, Model> & {
  start: string
  through: string
  trainDays: number
  foldDays: number
  testDates: string[]
  capital: number
  fees?: Regime['fees']
  multiplier: number
  limitPct: number
}
type Forward = {
  stats: Performance
  days: number
  good: number
  missed: number
  recentStress: number
  streak: number
  equity: number
  peak: number
}
export type Risk = Omit<Regime, 'latest' | 'forward'> & {
  latest: Trial | null
  forward: Record<Direction, Forward>
}

type SideProps = { risk: Risk; trial: Trial; side: Direction }

function status({ risk, trial, side }: SideProps) {
  if (!risk.current || risk.error) return '上期记录'
  return trial[side].passed ? '对照通过' : '对照未通过'
}

const amount = (value: number | null) => <b className={tone(value)}>{signed(value)}</b>
// Do not round a drawdown below the halt threshold up to 2%.
const percent = (value: number) => (value < 2 && value >= 1.9995 ? '<2.000%' : num(value, 3) + '%')
const net = (s: Performance) => amount(s.samples ? s.net : null)

function PeriodStrip({ model }: { model: Model }) {
  const max = Math.max(1, ...model.folds.map((f) => Math.abs(f.stats.stress)))
  return (
    <div className="sRiskWindows">
      <span>
        压力达标 {model.stressPositive} / {model.folds.length} 轮
      </span>
      <div className="sRiskBars" aria-label="各轮压力净收益，按时间先后排列" role="img">
        {model.folds.map((f) => (
          <span
            key={f.start}
            title={
              f.start +
              ' 至 ' +
              f.end +
              (f.stats.samples ? ' · 压力净 ' + signed(f.stats.stress) + ' 元' : ' · 无模拟成交')
            }
          >
            <i
              className={tone(f.stats.stress)}
              style={{
                height: (Math.abs(f.stats.stress) / max) * 50 + '%',
                [f.stats.stress >= 0 ? 'bottom' : 'top']: '50%',
              }}
            />
          </span>
        ))}
      </div>
      <span>压力净 {amount(model.roll.samples ? model.roll.stress : null)} 元</span>
    </div>
  )
}

function Summary(props: SideProps) {
  const { risk, trial, side } = props
  const model = trial[side]
  const { roll, test } = model
  const live = risk.forward[side]
  const remaining = Math.max(
    0,
    model.closingBook.equity - model.closingBook.peak * (1 - trial.limitPct / 100),
  )
  const empty = model.folds.filter((fold) => !fold.stats.samples).length
  return (
    <section className="sRegimeSummary">
      <div className="sRegimeRow">
        <h3>
          {names[side]}{' '}
          <small>
            滚动 {roll.samples} 笔 · 最长 {model.horizon} 分钟
          </small>
        </h3>
        <b className={model.passed ? 'muted' : 'warn'}>{status(props)}</b>
      </div>
      <div className="sRegimeFigures">
        <span>
          滚动收益率<b className={tone(roll.returnPct)}>{roll.samples ? pct(roll.returnPct) : '—'}</b>
        </span>
        <span>净收益（元）{net(roll)}</span>
        <span>
          最大回撤<b className={roll.ddPct >= trial.limitPct ? 'warn' : ''}>{percent(roll.ddPct)}</b>
        </span>
        <span>
          平均 / 最大手数
          <b>
            {num(roll.avgLots, 1)} / {roll.maxLots} 手
          </b>
        </span>
      </div>
      <PeriodStrip model={model} />
      <p>
        最多连亏 {roll.maxLossStreak} 笔 · 熔断 {roll.breakers} 次 · 行情过滤 {roll.filtered} 次
      </p>
      <p className={empty || model.closingBook.halted ? 'warn' : ''}>
        滚动期末剩余回撤额度 {num(remaining)} 元 · 风控跳过 {roll.skipped} 次
        {empty > 0 && <> · {empty} 轮无成交</>}
      </p>
      <p>
        独立两日{' '}
        <span className={test.samples < 6 ? 'warn' : ''}>
          {test.samples} 笔{test.samples < 6 && '（不足 6 笔）'}
        </span>
        {!!test.samples && (
          <>
            {' '}
            · 净收益 {net(test)} 元 · 回撤 {percent(test.ddPct)}
          </>
        )}
      </p>
      <p>
        在线对照 {live.days} 日 · 已评 {live.stats.samples} 笔 · 漏评 {live.missed} 笔 · 连亏 {live.streak} 笔
      </p>
    </section>
  )
}

function MetricHead({ first }: { first: string }) {
  return (
    <thead>
      <tr>
        {[first, '笔数', '净收益', '收益率', '最大回撤', '压力净', '手数'].map((name) => (
          <th scope="col" key={name}>
            {name}
          </th>
        ))}
      </tr>
    </thead>
  )
}

function MetricRow({ name, stats: s, test = false }: { name: string; stats: Performance; test?: boolean }) {
  return (
    <tr className={test ? 'sRegimeTest' : undefined}>
      <th scope="row">{name}</th>
      <td data-title="笔数">{s.samples}</td>
      <td data-title="净收益">{net(s)}</td>
      <td data-title="收益率">{s.samples ? pct(s.returnPct) : '—'}</td>
      <td data-title="最大回撤">{s.samples ? percent(s.ddPct) : '—'}</td>
      <td data-title="压力净">{amount(s.samples ? s.stress : null)}</td>
      <td data-title="平均手数">{s.samples ? num(s.avgLots, 1) : '—'}</td>
    </tr>
  )
}

function FoldDetails({ model, side }: { model: Model; side: Direction }) {
  return (
    <details>
      <summary>
        {names[side]}逐轮验证 · {model.folds.length} 轮
      </summary>
      <div className="sRegimeFolds">
        {model.folds.map((f, i) => {
          const s = f.stats
          return (
            <div key={f.start}>
              <div className="sRegimeRow">
                <strong>
                  第 {i + 1} 轮 · {f.start} 至 {f.end}
                </strong>
                <span className={f.error ? 'warn' : 'mint'}>{f.error || '通过'}</span>
              </div>
              <small>
                训练 {f.trainStart} 至 {f.trainEnd} · {f.label}
              </small>
              <p>
                {s.samples} 笔 · 净收益 {net(s)} · 压力净 {amount(s.samples ? s.stress : null)} · 回撤{' '}
                {num(s.drawdown)} 元（{percent(s.ddPct)}）
              </p>
              <small>
                平均 {num(s.avgLots, 1)} 手 · 最高 {s.maxLots} 手 · 最多连亏 {s.maxLossStreak} 笔 · 熔断{' '}
                {s.breakers} 次 · 过滤 {s.filtered} 次
              </small>
            </div>
          )
        })}
      </div>
    </details>
  )
}

function Trades({ trades, side }: { trades: Trade[]; side: Direction }) {
  if (!trades.length) return <small>独立两日无模拟成交。</small>
  return (
    <details>
      <summary>
        {names[side]}两日逐笔回放 · {trades.length} 笔
      </summary>
      <div className="sRegimeLedger" tabIndex={0} aria-label={names[side] + '风控逐笔回放'}>
        {trades.map((t) => (
          <div key={t.time}>
            <div className="sRegimeRow">
              <strong>
                {t.time.slice(5, 16)} → {t.exitTime.slice(11, 16)} · {t.exitReason}
              </strong>
              <span>
                {t.lots} 手 · 净收益 {amount(t.net)} 元
              </span>
            </div>
            <small>
              模拟 {num(t.entry, 1)} → {num(t.exit, 1)} · 手续费 {num(t.fees)} 元 · 滑点 {num(t.slippage)} 元
            </small>
            <small>
              止损 {num(t.initialStop, 1)} → {num(t.stop, 1)} · 目标 {num(t.initialTarget, 1)} →{' '}
              {num(t.target, 1)}
            </small>
          </div>
        ))}
      </div>
    </details>
  )
}

function Validation({ risk, trial, side }: SideProps) {
  const model = trial[side]
  const live = risk.forward[side]
  const roll = model.roll
  return (
    <section className="sRegimeSide">
      <h3>{names[side]} · 收益与回撤</h3>
      <small>{model.label}</small>
      <table aria-label={names[side] + '验证结果，金额单位元，仓位单位手'}>
        <MetricHead first="阶段" />
        <tbody>
          <MetricRow name="最终训练" stats={model.train} />
          <MetricRow name="滚动合计" stats={roll} />
          <MetricRow name="独立两日" stats={model.test} test />
          {model.days.map((day, i) => (
            <MetricRow key={trial.testDates[i]} name={trial.testDates[i].slice(5)} stats={day} />
          ))}
          <MetricRow name="延续两日" stats={model.carry} />
          <MetricRow name="在线对照" stats={live.stats} />
        </tbody>
      </table>
      <p>
        滚动毛收益 {signed(roll.gross)} · 手续费 {num(roll.fees)} · 滑点 {num(roll.slippage)} · 最大回撤{' '}
        {num(roll.drawdown)} 元
      </p>
      <p>
        普通成本下 {model.positive} 轮盈利，{model.stressPositive} 轮通过压力检验。剔除表现最好的 3
        个交易日后，滚动压力净收益 {amount(roll.exBest3)} 元。
      </p>
      {!!model.reasons.length && <p className="warn">{model.reasons.join('。')}</p>}
      <details>
        <summary>{names[side]}仓位与过滤对照</summary>
        <small>三组采用相同的逐轮入场规则。一手对照固定模拟 1 手，不受动态仓位和熔断限制。</small>
        <table aria-label={names[side] + '仓位和过滤对照，金额单位元'}>
          <MetricHead first="方案" />
          <tbody>
            <MetricRow name="动态仓位" stats={roll} test />
            <MetricRow name="一手过滤" stats={model.oneLot} />
            <MetricRow name="一手原始" stats={model.unfiltered} />
          </tbody>
        </table>
        <small>
          动态账户过滤 {roll.filtered} 次，因仓位或风控条件跳过 {roll.skipped}{' '}
          次。一手原始对照不使用行情过滤。
        </small>
      </details>
      <FoldDetails model={model} side={side} />
      <Trades trades={model.trades} side={side} />
    </section>
  )
}

function Gates(props: SideProps) {
  const { risk, trial, side } = props
  const live = risk.forward[side]
  const enough = live.stats.samples > 0
  return (
    <section className="sRegimeSide">
      <div className="sRegimeRow">
        <h3>{names[side]} · 在线对照</h3>
        <b className={trial[side].passed ? 'muted' : 'warn'}>{status(props)}</b>
      </div>
      <p>
        {trial[side].passed ? '对照通过' : '对照未通过'} · 已观察 {live.days} / 5 日 · 已评{' '}
        {live.stats.samples} / 30 笔 · 漏评 {live.missed} 笔
      </p>
      <p>
        压力盈利 {live.days ? live.good + ' / ' + live.days + ' 日' : '—'} · 累计压力净{' '}
        {amount(enough ? live.stats.stress : null)} · 最近 {enough ? Math.min(10, live.stats.samples) : 10} 笔{' '}
        {amount(enough ? live.recentStress : null)} 元
      </p>
      <p>
        在线净收益 {net(live.stats)} 元 · 最大回撤 {num(live.stats.drawdown)} 元（{percent(live.stats.ddPct)}
        ）· 连亏 {live.streak} 笔 · 熔断 {live.stats.breakers} 次
      </p>
      <p>
        模拟权益 {num(live.equity)} 元 · 历史峰值 {num(live.peak)} 元
      </p>
    </section>
  )
}

function Rules({ risk }: { risk: Risk }) {
  const trial = risk.latest
  return (
    <details className="sRegimeRules">
      <summary>仓位、熔断与行情过滤</summary>
      <p>
        多空分别以 {num((trial?.capital ?? 5000000) / 10000, 0)} 万元模拟。每笔止损预算为当前权益的
        0.25%，并受剩余回撤额度限制。名义仓位不超过本金与当前权益中的较低者，最多 4 手。回撤达到 1% 或连续亏损
        2 笔时手数减半向下取整，回撤达到 {trial?.limitPct ?? 2}% 时停止。连续亏损 3
        笔，暂停至下一交易日收盘。熔断后重置连亏计数，历史最长连亏按成交顺序统计，可跨越暂停期。
      </p>
      <p>
        最近 5 分钟均量低于此前 20 分钟均量的 0.5 倍，或 14 分钟与 60 分钟平均真实波幅之比超出 0.5 到 1.8 时，
        过滤候选。各轮还可加用趋势效率过滤，顺势回调要求效率至少 0.12，偏离反转要求至多 0.25。
      </p>
      {trial && <Pricing fees={trial.fees ?? risk.fees} multiplier={trial.multiplier} />}
    </details>
  )
}

type Props = { symbol: string; risk?: Risk | null }
export function RiskPanel({ symbol, risk }: Props) {
  const trial = risk?.latest
  return (
    <details className="panel box sRegime sRegimeArchive sRisk">
      <ArchiveHeader
        symbol={symbol}
        title="三年滚动风控研究"
        period="日内"
        icon={ShieldCheck}
        unit="净收益（元）"
        trial={trial}
      />
      <p>原日内风控模型仅供历史对照，不参与方向提醒。</p>
      {risk?.error && <p className="warn">{risk.error}</p>}
      {risk?.busy && <p>正在更新历史对照…</p>}
      {risk && trial ? (
        <>
          <small>
            {risk.current && !risk.error ? '研究区间' : '上期记录'} {trial.start} 至 {trial.through}
          </small>
          <div className="sRegimeGrid sRegimeIntro">
            <Summary risk={risk} trial={trial} side="long" />
            <Summary risk={risk} trial={trial} side="short" />
          </div>
        </>
      ) : (
        !risk?.busy && !risk?.error && <p>尚无历史对照记录。</p>
      )}
      {risk && (
        <div className="sRegimeFoot">
          {trial && (
            <details className="sRegimeDetails">
              <summary>逐轮验证、两日留出与逐笔回放</summary>
              <p>
                每轮训练 {trial.trainDays} 个交易日，再验证约 {trial.foldDays}{' '}
                日。滚动收益从首轮验证开始计算，不包含初始训练段。
                最后两日独立检验重置模拟本金，延续检验保留滚动账户的仓位限制、回撤与熔断状态。金额为元，手数为每笔平均手数。
              </p>
              <div className="sRegimeGrid">
                <Validation risk={risk} trial={trial} side="long" />
                <Validation risk={risk} trial={trial} side="short" />
              </div>
            </details>
          )}
          <Rules risk={risk} />
          <details className="sRegimeDetails">
            <summary>历史检验条件与在线对照</summary>
            <p>
              最终训练至少 60 笔，滚动合计至少 120 笔，独立两日至少 6 笔。三段均须压力成本后盈利、最大回撤低于
              2% 且净收益覆盖最大回撤。 8 轮滚动验证每轮至少 10 笔，至少 6
              轮压力盈利，剔除最佳三日后压力净收益仍须为正。 独立两天均须压力盈利，延续账户也须满 6
              笔、压力盈利且未触发回撤停用。
            </p>
            <p>
              每个方向取最近 100 笔模拟中的同版本记录，至少 5 个交易日、30 笔且无漏评。累计与最近 10
              笔的压力净收益均为正， 压力盈利日占比至少 60%，回撤低于 2%
              且净收益覆盖最大回撤。这些条件仅用于复核历史结果。
            </p>
            {trial && (
              <div className="sRegimeGrid">
                <Gates risk={risk} trial={trial} side="long" />
                <Gates risk={risk} trial={trial} side="short" />
              </div>
            )}
          </details>
          {trial && (
            <small>
              滚动验证 {trial.long.folds[0]?.start} 至 {trial.long.folds.at(-1)?.end} · 多空各{' '}
              {num(trial.capital / 10000, 0)} 万元模拟 · 不下单
            </small>
          )}
        </div>
      )}
    </details>
  )
}
