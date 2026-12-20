import { useState } from 'react'
import { Activity, RotateCcw, SunMoon } from 'lucide-react'
import { num, pct, signed, tone } from './types'
import { ArchiveHeader, names, type Direction, type Regime } from './regime'

type Fees = Regime['fees'] & { overnight: number }
type Costs = {
  samples: number
  lots: number
  gross: number
  feeZeroSlip: number
  slipStep: number
  fees: number
  slippage: number
  cost: number
  net: number
  stress: number
  grossPts: number | null
  costPts: number | null
  feePts: number | null
  slippagePts: number | null
  netPts: number | null
  needPts: number | null
  feeCap: number | null
  feeRatio: number | null
  slipCapTicks: number | null
  coverage: number | null
  zeroSlipNet: number
  zeroFeeNet: number
}
export type Stats = Costs & {
  drawdown: number
  ddPct: number
  returnPct: number
  overnights: number
  overBudget: number
  avgLots: number
  wins: number
  exBest3: number
  activeDays: number
}
type Pair = { fixed: Stats; dynamic: Stats }
type Fold = { start: string; end: string; trainStart: string; trainEnd: string; label: string; stats: Pair }
export type Trade = {
  time: string
  exitTime: string
  entry: number
  exit: number
  lots: number
  contract: string
  fees: number
  slippage: number
  net: number
  stress: number
  exitReason: string
  overnight: boolean
}
type Model = {
  label: string
  family: 'day' | 'night'
  sizing: keyof Pair
  passed: boolean
  reasons: string[]
  train: Pair
  roll: Pair
  test: Pair
  day: Pair
  night: Pair
  prior?: Costs | null
  positive: number
  stressPositive: number
  folds: Fold[]
  trades: Trade[]
}
type Trial = Record<Direction, Model> & {
  id: string
  start: string
  through: string
  trainDays: number
  testDates: string[]
  capital: number
  multiplier: number
  limitPct: number
  fees?: Fees
}
type Forward = {
  active: boolean
  days: number
  missed: number
  good: number
  stats: Stats
  recentStress: number
  blockedUntil: string
  halted: boolean
  streak: number
}
type Position = Pick<Trade, 'entry' | 'contract' | 'lots'> & {
  side: Direction
  due: string
  stop: number
  target: number
}
export type Swing = {
  current: boolean
  error: string
  busy: boolean
  signal: Direction | 'flat'
  reason: string
  fees: Fees
  latest: Trial | null
  forward: Record<Direction, Forward>
  positions: Position[]
}
type SideProps = { trial: Trial; swing: Swing; side: Direction; archive?: boolean }

export const directions: Direction[] = ['long', 'short']
export const sizing = { fixed: '固定 1 手', dynamic: '动态仓位' }
const family = { day: '日内波段', night: '隔夜' }
export const amount = (v: number | null) => <b className={tone(v)}>{signed(v)}</b>
export const net = (s: Costs) => amount(s.samples ? s.net : null)
export const stress = (s: Costs) => amount(s.samples ? s.stress : null)
const ratio = (v: number | null) => {
  if (v == null) return '—'
  if (v < 1 && v >= 0.9995) return '<100%'
  if (v > 1 && v < 1.0005) return '>100%'
  return num(v * 100, 1) + '%'
}
export const dd = (s: Stats, value = s.ddPct) =>
  !s.samples ? '—' : value >= 1.9995 && value < 2 ? '<2.000%' : num(value, 3) + '%'
const dateTime = (s: string) => s.slice(5, 16).replace('T', ' ')

function restriction({ swing, trial, side }: SideProps) {
  const model = trial[side]
  const live = swing.forward[side]
  if (!swing.current || swing.error) return '上期记录'
  if (live.halted || live.stats.ddPct >= trial.limitPct) return '回撤停用'
  if (live.blockedUntil) return '熔断至 ' + live.blockedUntil + ' 收盘'
  const test = model.test[model.sizing]
  if (
    !model.passed ||
    !test.samples ||
    model.trades.length !== test.samples ||
    !model.trades.every((t) => t.stress > 0) ||
    (model.family === 'night' && !test.overnights)
  )
    return '历史未通过'
  if (!live.active) return '在线观察中'
  return null
}

export function alertSide(swing?: Swing | null): Direction | null {
  const trial = swing?.latest
  if (!swing || !trial || (swing.signal !== 'long' && swing.signal !== 'short')) return null
  const side = swing.signal
  return restriction({ swing, trial, side }) ? null : side
}

export function CompareRow({ name, pair, selected }: { name: string; pair: Pair; selected?: boolean }) {
  return (
    <tr className={selected ? 'sRegimeTest' : undefined}>
      <th scope="row">{name}</th>
      <td>{pair.fixed.samples}</td>
      <td>{net(pair.fixed)}</td>
      <td>{net(pair.dynamic)}</td>
    </tr>
  )
}

function Summary(props: SideProps) {
  const { swing, trial, side } = props
  const model = trial[side]
  const live = swing.forward[side]
  const roll = model.roll[model.sizing]
  const test = model.test[model.sizing]
  const blocked = props.archive ? (model.passed ? '对照通过' : '对照未通过') : restriction(props)
  return (
    <section className="sRegimeSummary">
      <div className="sRegimeRow">
        <h3>
          {names[side]}{' '}
          <small>
            留出方案 · {family[model.family]} · {sizing[model.sizing]}
          </small>
        </h3>
        <b className={props.archive ? 'muted' : blocked ? 'warn' : 'mint'}>{blocked ?? '已通过验证'}</b>
      </div>
      <div className="sRegimeFigures">
        <span>
          滚动成本覆盖率<b className={tone(roll.net)}>{ratio(roll.coverage)}</b>
        </span>
        <span>滚动净收益（元）{net(roll)}</span>
        <span>压力净收益（元）{stress(roll)}</span>
        <span>
          最大回撤<b className={roll.ddPct >= trial.limitPct ? 'warn' : ''}>{dd(roll)}</b>
        </span>
      </div>
      {roll.samples ? (
        <p>
          每手毛利 {signed(roll.grossPts)} 点 · 成本 {num(roll.costPts)} 点 ·
          <strong className={tone(roll.net)}>
            {roll.net < 0
              ? ' 回本还差 ' + num(roll.needPts) + ' 点'
              : roll.net > 0
                ? ' 覆盖后净赚 ' + num(roll.netPts) + ' 点'
                : ' 刚好回本'}
          </strong>
        </p>
      ) : (
        <p>滚动期无成交，暂无法评估成本覆盖。</p>
      )}
      <table aria-label={names[side] + '独立滚动方案净收益对照，单位元'}>
        <thead>
          <tr>
            <th scope="col">滚动方案</th>
            <th scope="col">笔数</th>
            <th scope="col">固定 1 手净利</th>
            <th scope="col">动态净利</th>
          </tr>
        </thead>
        <tbody>
          <CompareRow name="逐轮择优" pair={model.roll} selected />
          <CompareRow name="日内波段" pair={model.day} />
          <CompareRow name="隔夜" pair={model.night} />
        </tbody>
      </table>
      <p>留出规则 · {model.label}</p>
      <p>
        压力达标 {model.stressPositive} / {model.folds.length} 轮 · 独立两日{' '}
        {test.samples ? (
          <>
            {test.samples} 笔 · 压力净 {stress(test)} 元
            {model.family === 'night' && !test.overnights && <b className="warn"> · 无跨日成交</b>}
          </>
        ) : (
          <b className="warn">0 笔，样本不足</b>
        )}
      </p>
      <p>
        {props.archive ? '在线对照' : '在线模拟'} {live.days} 日 · 已评 {live.stats.samples} / 30 笔 · 漏评{' '}
        {live.missed} 笔
      </p>
    </section>
  )
}

const swingPlans = { roll: '逐轮择优', ...family }

// A worse fill changes the commission basis as well as the round-trip slippage.
function scenarioNet(s: Stats, rate: number, ticks: number, prices: Fees, multiplier: number) {
  if (!s.samples || !s.lots) return null
  if (rate === 100 && ticks === prices.slip) return s.net
  const perTick = 2 * prices.tick * multiplier * s.lots
  const fees = s.feeZeroSlip + ticks * (s.slipStep - perTick)
  const value = s.gross - (rate * fees) / 100 - ticks * perTick
  return Number.isFinite(value) ? Number(value.toFixed(8)) : null
}

// Do not show a sign or a gain/loss color on a value that displays as zero.
const cents = (v: number | null) => (v != null && Math.abs(v) < 0.005 ? 0 : v)

export function Scenario<Plan extends string>({
  trial,
  fees,
  plans,
}: {
  trial: Record<Direction, Record<NoInfer<Plan>, Pair>> & { multiplier: number }
  fees: Fees
  plans: Record<Plan, string>
}) {
  const keys = Object.keys(plans) as Plan[]
  const [plan, choose] = useState<Plan>(keys[0])
  const [rate, setRate] = useState(100)
  const [ticks, setTicks] = useState(fees.slip)
  const maxTicks = Math.max(5, fees.slip)
  const reset = () => {
    setRate(100)
    setTicks(fees.slip)
  }
  return (
    <section className="sScenario" aria-label="交易成本试算">
      <div className="sRegimeRow">
        <h3>
          交易成本试算 <small>净收益（元）</small>
        </h3>
        <button className="textbtn" type="button" onClick={reset}>
          <RotateCcw size={14} /> 还原成本
        </button>
      </div>
      <div className="sScenarioControls">
        <div className="sScenarioPlans" role="group" aria-label="滚动方案">
          {keys.map((k) => (
            <button type="button" key={k} aria-pressed={plan === k} onClick={() => choose(k)}>
              {plans[k]}
            </button>
          ))}
        </div>
        <label>
          <span className="sRegimeRow">
            <span>
              手续费比例 <small>报告 100%</small>
            </span>
            <b>{rate}%</b>
          </span>
          <input
            type="range"
            aria-label="手续费比例"
            min={0}
            max={150}
            step={1}
            value={rate}
            aria-valuetext={rate + '%'}
            onChange={(e) => setRate(e.currentTarget.valueAsNumber)}
          />
          <small className="sRegimeRow">
            <span>0%</span>
            <span>150%</span>
          </small>
        </label>
        <label>
          <span className="sRegimeRow">
            <span>
              单边滑点 <small>报告 {fees.slip} 跳</small>
            </span>
            <b>{ticks} 跳</b>
          </span>
          <input
            type="range"
            aria-label="单边滑点"
            min={0}
            max={maxTicks}
            step={1}
            value={ticks}
            aria-valuetext={ticks + ' 跳'}
            onChange={(e) => setTicks(e.currentTarget.valueAsNumber)}
          />
          <small className="sRegimeRow">
            <span>0 跳</span>
            <span>{maxTicks} 跳</span>
          </small>
        </label>
      </div>
      <div className="sRegimeGrid" aria-live="polite">
        {directions.map((side) => {
          const pair = trial[side][plan]
          return (
            <div key={side} className="sRegimeSide">
              <strong>
                {names[side]} · {plans[plan]} · {pair.fixed.samples ? pair.fixed.samples + ' 笔' : '无样本'}
              </strong>
              <table aria-label={names[side] + plans[plan] + '试算净收益，单位元'}>
                <thead>
                  <tr>
                    {['仓位', '报告净收益', '试算净收益', '较报告变化'].map((k) => (
                      <th key={k} scope="col">
                        {k}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(['fixed', 'dynamic'] as const).map((key) => {
                    const s = pair[key]
                    const value = scenarioNet(s, rate, ticks, fees, trial.multiplier)
                    const delta = value == null ? null : Number((value - s.net).toFixed(8))
                    return (
                      <tr key={key}>
                        <th scope="row">{sizing[key]}</th>
                        <td data-title="报告净收益">{signed(s.samples ? cents(s.net) : null)}</td>
                        <td data-title="试算净收益">{amount(cents(value))}</td>
                        <td data-title="较报告变化">{signed(cents(delta))}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )
        })}
      </div>
      <small>
        仅在本页试算。沿用各方案原有的进出场和手数，按滑点调整成交价后重算手续费。不会更改冻结参数、回测报告或提醒资格。
      </small>
    </section>
  )
}

function CostRow({ name, s }: { name: string; s: Costs }) {
  return (
    <tr>
      <th scope="row">{name}</th>
      <td data-title="每手毛利">{signed(s.grossPts)}</td>
      <td data-title="每手成本">{num(s.costPts)}</td>
      <td data-title="每手净">{amount(s.netPts)}</td>
      <td data-title="回本还差">{num(s.needPts)}</td>
      <td data-title="覆盖率">{ratio(s.coverage)}</td>
    </tr>
  )
}

export function CostLimits({ label, s }: { label: string; s: Costs }) {
  return (
    <>
      <h4>
        {label} · {s.samples} 笔 · {s.lots} 手
      </h4>
      {s.samples > 0 ? (
        <>
          <p>
            毛利 {signed(s.gross)} · 手续费 {num(s.fees)} · 滑点 {num(s.slippage)} · 净收益 {net(s)} 元
          </p>
          <p>
            平均每手成本 {num(s.costPts)} 点，其中手续费 {num(s.feePts)} 点，滑点 {num(s.slippagePts)} 点。
          </p>
          <p>
            仅免手续费 {amount(s.zeroFeeNet)} 元 · 仅免滑点 {amount(s.zeroSlipNet)} 元
          </p>
          <small>
            手续费上限 {num(s.feeCap)} 元（现费的 {ratio(s.feeRatio)}） · 每边滑点上限 {num(s.slipCapTicks)}{' '}
            跳
          </small>
        </>
      ) : (
        <small>无成交。</small>
      )}
    </>
  )
}

function CostAnalysis({ trial, side }: SideProps) {
  const m = trial[side]
  const roll = m.roll[m.sizing]
  return (
    <section className="sRegimeSide">
      <h3>{names[side]} · 每手盈亏平衡（点）</h3>
      <table aria-label={names[side] + '每手成本对照'}>
        <thead>
          <tr>
            {['滚动方案', '毛利', '成本', '净点数', '回本还差', '覆盖率'].map((k) => (
              <th scope="col" key={k}>
                {k}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {m.prior && <CostRow name="上版日内" s={m.prior} />}
          <CostRow name="逐轮择优" s={roll} />
          <CostRow name="日内波段" s={m.day[m.sizing]} />
          <CostRow name="隔夜" s={m.night[m.sizing]} />
        </tbody>
      </table>
      <CostLimits label={'逐轮择优 · ' + sizing[m.sizing]} s={roll} />
      {m.prior ? <CostLimits label="上版日内风控" s={m.prior} /> : <small>暂无同期上版日内风控记录。</small>}
    </section>
  )
}

export function MetricRow({ name, s, selected }: { name: string; s: Stats; selected?: boolean }) {
  return (
    <tr className={selected ? 'sRegimeTest' : undefined}>
      <th scope="row">{name}</th>
      <td data-title="笔数">{s.samples}</td>
      <td data-title="净收益">{net(s)}</td>
      <td data-title="压力净">{stress(s)}</td>
      <td data-title="收益率">{s.samples ? pct(s.returnPct, 3) : '—'}</td>
      <td data-title="最大回撤">{dd(s)}</td>
      <td data-title="平均手数">{s.samples ? num(s.avgLots) : '—'}</td>
    </tr>
  )
}

export function TradeLedger({ trades }: { trades: Trade[] }) {
  return trades.length ? (
    <details>
      <summary>独立两日逐笔回放 · {trades.length} 笔</summary>
      <div className="sRegimeLedger">
        {trades.map((t) => (
          <div key={t.time}>
            <strong>
              {t.contract} · {t.lots} 手 · {t.overnight ? '平昨' : '平今'} · {t.exitReason}
            </strong>
            <small>
              {dateTime(t.time)} 开 {num(t.entry, 1)} → {dateTime(t.exitTime)} 平 {num(t.exit, 1)}
            </small>
            <small>
              手续费 {num(t.fees)} 元 · 滑点 {num(t.slippage)} 元
            </small>
            <p>
              净收益 {amount(t.net)} 元 · 压力净 {amount(t.stress)} 元
            </p>
          </div>
        ))}
      </div>
    </details>
  ) : (
    <small className="warn">独立两日无成交，样本不足，不能通过。</small>
  )
}

function Validation({ trial, side, swing, archive }: SideProps) {
  const m = trial[side]
  const roll = m.roll[m.sizing]
  const live = swing.forward[side]
  return (
    <section className="sRegimeSide">
      <h3>
        {names[side]} · {family[m.family]} · {sizing[m.sizing]}
      </h3>
      <small>{m.label}</small>
      <table aria-label={names[side] + '各阶段验证结果，金额单位元'}>
        <thead>
          <tr>
            {['阶段', '笔数', '净收益', '压力净', '收益率', '回撤', '平均手数'].map((k) => (
              <th key={k} scope="col">
                {k}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <MetricRow name="训练固定" s={m.train.fixed} />
          <MetricRow name="训练动态" s={m.train.dynamic} />
          <MetricRow name="滚动固定" s={m.roll.fixed} />
          <MetricRow name="滚动动态" s={m.roll.dynamic} />
          <MetricRow name="独立两日" s={m.test[m.sizing]} selected />
          <MetricRow name={archive ? '在线对照' : '在线模拟'} s={live.stats} />
        </tbody>
      </table>
      <p>
        滚动盈利 {m.positive} 轮 · 压力达标 {m.stressPositive} 轮 · 剔除最佳三日后压力净{' '}
        {roll.samples ? amount(roll.exBest3) : '—'} 元
      </p>
      <p>
        滚动平仓 {roll.activeDays} 日 · 实际跨日 {roll.overnights} 笔 · 最大回撤 {num(roll.drawdown)} 元
      </p>
      <p className={roll.overBudget ? 'warn' : ''}>
        一手已超预算的交易共 {roll.overBudget} 笔。{!archive && '线上超预算不提醒。'}
      </p>
      {!!m.reasons.length && <p className="warn">{m.reasons.join('。')}</p>}
      <details>
        <summary>
          {names[side]}逐轮验证 · {m.folds.length} 轮
        </summary>
        <div className="sRegimeFolds">
          {m.folds.map((f, i) => (
            <div key={f.start}>
              <strong>
                第 {i + 1} 轮 · {f.start} 至 {f.end} · {f.stats.fixed.samples} 笔
              </strong>
              <small>
                训练 {f.trainStart} 至 {f.trainEnd} · {f.label}
              </small>
              {(['fixed', 'dynamic'] as const).map((key) => (
                <p key={key}>
                  {sizing[key]} · 净收益 {net(f.stats[key])} · 压力净 {stress(f.stats[key])} · 回撤{' '}
                  {dd(f.stats[key])}
                </p>
              ))}
            </div>
          ))}
        </div>
      </details>
      <TradeLedger trades={m.trades} />
      <p>
        {archive ? '在线对照' : '在线模拟'} {live.good} / {live.days} 日压力盈利 · 漏评 {live.missed} 笔 ·
        连亏 {live.streak} 笔
      </p>
      {live.stats.samples > 0 && (
        <small>
          最近 {Math.min(10, live.stats.samples)} 笔压力净 {amount(live.recentStress)} 元 · 在线最大回撤{' '}
          {num(live.stats.drawdown)} 元
        </small>
      )}
    </section>
  )
}

function Rules({ swing, archive }: { swing: Swing; archive: boolean }) {
  const trial = swing.latest
  const fees = trial?.fees ?? swing.fees
  return (
    <details className="sRegimeRules">
      <summary>费用、仓位与{archive ? '对照条件' : '提醒门槛'}</summary>
      <p>
        日内波段在 10:30 判断，最晚 14:55 平仓。隔夜在 10:30 或 14:30 判断，最晚下一交易日 10:25
        平仓。按平均真实波幅（ATR）设置止损与目标，遇不利跳空按开盘价模拟。隔夜规则若当天提前平仓，按平今计费。
      </p>
      <p>
        {trial && <>每手每点 {trial.multiplier} 元。</>}手续费按成交额计算，开仓万分之 {fees.open}，平今万分之{' '}
        {fees.close}，平昨万分之 {fees.overnight}。 滑点每边 {fees.slip} 跳，每跳 {num(fees.tick, 1)}{' '}
        点，压力测试每边再加 1 跳。实际费用可能不同。
      </p>
      <p>
        多空各以 {num((trial?.capital ?? 5000000) / 10000, 0)} 万元模拟。每轮用前 {trial?.trainDays ?? 240}{' '}
        个交易日训练，按固定一手的压力净收益扣除按日估计的不确定性与回撤后选方案。默认固定 1
        手，动态仓位须在训练和滚动中均提高净收益及压力净收益，压力净收益为正且回撤不增加。动态按 ATR
        压力止损预算 0.25% 和名义金额上限取 1 至 2 手，历史研究至少模拟 1 手。
        {!archive && '线上超预算不提醒。'}
      </p>
      <p>
        训练至少 60 笔，滚动至少 120 笔。8 轮每轮至少 10 笔，至少 6
        轮压力盈利，剔除最佳三日后压力净收益仍为正。选定规则后独立检验最后两个交易日，至少 1
        笔且每笔压力盈利，隔夜规则还须实际跨日。训练、滚动、留出均须压力盈利，净收益覆盖最大回撤且回撤低于
        2%。
      </p>
      <p>
        在线模拟同一规则至少 5 日、30 笔且无漏评。压力盈利日占比至少 60%，累计及最近 10
        笔压力净收益均为正，净收益覆盖最大回撤且回撤低于 2%。连续亏损 3 笔暂停至下一交易日收盘，回撤达到 2%
        停用。{archive ? '以上条件仅供历史复核。' : '仅此模型通过全部验证且风控允许时可发方向提醒。'}
      </p>
    </details>
  )
}

export function Positions({ positions }: { positions: Position[] }) {
  return positions.map((p) => (
    <div className="sMultiPosition" key={p.side}>
      <strong>
        模拟持仓 · {p.contract} · {names[p.side]} {p.lots} 手
      </strong>
      <span>开仓 {num(p.entry, 1)}</span>
      <span>止损 {num(p.stop, 1)}</span>
      <span>目标 {num(p.target, 1)}</span>
      <span>最晚 {dateTime(p.due)} 平仓</span>
    </div>
  ))
}

export function SwingPanel({
  symbol,
  swing,
  paused,
}: {
  symbol: string
  swing?: Swing | null
  paused: string
}) {
  const trial = swing?.latest
  const archive = symbol === 'IH0'
  const signal = paused || archive ? null : alertSide(swing)
  const Shell = archive ? 'details' : 'section'
  return (
    <Shell className={'panel box sRegime sSwing' + (archive ? ' sRegimeArchive' : '')}>
      {archive ? (
        <>
          <ArchiveHeader
            symbol={symbol}
            title="波段与隔夜"
            period="三年"
            icon={SunMoon}
            unit="净收益（元）"
            trial={
              trial && {
                through: trial.through,
                long: { test: trial.long.test[trial.long.sizing] },
                short: { test: trial.short.test[trial.short.sizing] },
              }
            }
          />
          <p>原波段与隔夜模型仅供历史对照，不参与方向提醒。</p>
        </>
      ) : (
        <div className="sectionTitle">
          <h2>
            <SunMoon size={18} className="mint" />
            波段与隔夜
            <small>
              {symbol}
              {trial && ' · 截至 ' + trial.through}
            </small>
          </h2>
          <span className="sRegimeMarket">
            <Activity size={15} />
            {paused || '方向提醒'}
            <b className={signal ? (signal === 'long' ? 'up' : 'down') : 'muted'}>
              {signal ? (signal === 'long' ? '偏多提醒' : '偏空提醒') : '仅观察'}
            </b>
          </span>
        </div>
      )}
      {swing?.busy && <p>正在核验历史行情并更新研究…</p>}
      {swing?.error && <p className="warn">{swing.error}</p>}
      {swing && trial ? (
        <>
          {!archive &&
            !paused &&
            swing.current &&
            !swing.error &&
            (swing.signal === 'flat' || signal) &&
            swing.reason && <p>{swing.reason}</p>}
          {!archive && swing.current && !swing.error && <Positions positions={swing.positions} />}
          <div className="sRegimeGrid sRegimeIntro">
            {directions.map((side) => (
              <Summary key={side} trial={trial} swing={swing} side={side} archive={archive} />
            ))}
          </div>
          <small>
            表内金额为元。同一行两种仓位的进出场相同。日内与隔夜各自独立选参，逐轮择优按每轮训练结果在两者中选择。留出规则由最后{' '}
            {trial.trainDays} 日训练确定。
          </small>
          <div className="sRegimeFoot">
            <details className="sRegimeDetails">
              <summary>盈亏平衡与上版成本对照</summary>
              <Scenario plans={swingPlans} key={trial.id} trial={trial} fees={trial.fees ?? swing.fees} />
              <p>
                下表沿用原报告成本，每手点数按成交手数加权。覆盖率为毛利除以手续费与滑点之和，100%
                为回本。上版沿用原仓位，本版按各方向最终选定的仓位方案比较。
              </p>
              <p>
                测算回本上限时只调整手续费或滑点中的一项，保持成交路径和另一项假设不变。上限为负时，单独免除这项成本仍亏损。
              </p>
              <div className="sRegimeGrid">
                {directions.map((side) => (
                  <CostAnalysis key={side} trial={trial} swing={swing} side={side} />
                ))}
              </div>
            </details>
            <details className="sRegimeDetails">
              <summary>滚动验证、留出与{archive ? '在线对照' : '在线模拟'}</summary>
              <p>
                滚动验证 {trial.long.folds[0]?.start} 至 {trial.long.folds.at(-1)?.end}，独立留出{' '}
                {trial.testDates.join('、')}。金额为元，回撤为最大回撤。
              </p>
              <div className="sRegimeGrid">
                {directions.map((side) => (
                  <Validation key={side} trial={trial} swing={swing} side={side} archive={archive} />
                ))}
              </div>
            </details>
            <Rules swing={swing} archive={archive} />
            <small>仅模拟 · 不下单</small>
          </div>
        </>
      ) : (
        !swing?.busy &&
        !swing?.error && (
          <p>{archive ? '尚无历史对照记录。' : '等待完整行情，完成滚动验证与在线模拟前仅观察。'}</p>
        )
      )}
    </Shell>
  )
}
