import { Activity, ExternalLink, MoonStar } from 'lucide-react'
import { num, pct, signed } from './types'
import { names, type Direction } from './regime'
import {
  amount,
  CompareRow,
  CostLimits,
  dd,
  directions,
  MetricRow,
  net,
  Positions,
  Scenario,
  sizing,
  stress,
  TradeLedger,
  type Stats,
  type Swing,
  type Trade,
} from './swing'

type NightStats = Stats & {
  simplePct?: number | null
  top3: { day: string; stress: number }[]
  trimDdPct: number
  trimDrawdown: number
  stressDdPct: number
  stressDrawdown: number
  gaps: number
  gapGross: number
  gapWorst: number | null
  gapTail: number | null
  beforeGross: number
  afterGross: number
  earlyGross: number
}
type Pair = { fixed: NightStats; dynamic: NightStats }
type Segment = { start: string; end: string; stats: Pair }
type Fold = Segment & { trainStart: string; trainEnd: string; label: string; sizing?: keyof Pair }
type Model = {
  label: string
  sizing: keyof Pair
  passed: boolean
  reasons: string[]
  train: Pair
  roll: Pair
  walkForward?: NightStats | null
  independent: Pair
  test: Pair
  positive: number
  stressPositive: number
  folds: Fold[]
  independentFolds: Segment[]
  trades: Trade[]
  original15: Pair
  original30: Pair
  original15Independent: Pair
  original30Independent: Pair
  original15Test?: Pair
  original30Test?: Pair
}
type Trial = Record<Direction, Model> & {
  id: string
  start: string
  end: string
  through: string
  trainDays: number
  independentDates: string[]
  testDates: string[]
  capital: number
  multiplier: number
  limitPct: number
  gap95?: number
  fees?: Swing['fees']
}
export type Night = Omit<Swing, 'latest'> & {
  latest: Trial | null
  gap95?: number | null
  source?: {
    name: string
    url: string
    status: 'verified' | 'changed' | 'unavailable'
    checked: string
    error: string
  }
}
type Props = { night: Night; trial: Trial; side: Direction }
const plans = { roll: '逐轮优化', original15: '原版 15 分', original30: '原版 30 分' }
const trim = (s: NightStats) => amount(s.samples > 0 ? s.exBest3 : null)

function stages(m: Model): [string, NightStats][] {
  const rows: [string, NightStats][] = [['最终训练', m.train[m.sizing]]]
  if (m.walkForward) rows.push(['逐轮预定仓位', m.walkForward])
  rows.push(
    [m.walkForward ? '滚动对照 · ' + sizing[m.sizing] : '滚动验证', m.roll[m.sizing]],
    ['独立 240 日', m.independent[m.sizing]],
  )
  return rows
}

function passesWalk(s: NightStats, limit: number) {
  return (
    s.stress > 0 &&
    s.stress >= Math.max(s.drawdown, s.stressDrawdown) &&
    s.exBest3 > 0 &&
    s.exBest3 >= s.trimDrawdown &&
    Math.max(s.ddPct, s.stressDdPct, s.trimDdPct) < limit
  )
}

function restriction({ night, trial, side }: Props) {
  const live = night.forward[side]
  const m = trial[side]
  const test = m.test[m.sizing]
  if (night.source?.status !== 'verified') return '原文待核验'
  if (!night.current || night.error) return '上期记录'
  if (live.halted || live.stats.ddPct >= trial.limitPct) return '回撤停用'
  if (live.blockedUntil) return '熔断至 ' + live.blockedUntil + ' 收盘'
  if (
    !m.passed ||
    (m.walkForward && !passesWalk(m.walkForward, trial.limitPct)) ||
    test.samples !== 1 ||
    test.gaps !== 1 ||
    test.stress <= 0 ||
    test.stress < Math.max(test.drawdown, test.stressDrawdown) ||
    Math.max(test.ddPct, test.stressDdPct) >= trial.limitPct ||
    m.trades.length !== 1 ||
    !m.trades[0].overnight ||
    m.trades[0].stress <= 0
  )
    return '历史未通过'
  if (live.stats.overBudget > 0) return '在线预算不足'
  if (
    !live.active ||
    (m.walkForward && !(live.stats.exBest3 > 0 && live.stats.exBest3 >= live.stats.drawdown))
  )
    return '在线观察中'
  return null
}

export function nightSide(night?: Night | null) {
  const trial = night?.latest
  if (!night || !trial || (night.signal !== 'long' && night.signal !== 'short')) return null
  const side = night.signal
  return restriction({ night, trial, side }) ? null : side
}

function Source({ source }: { source?: Night['source'] }) {
  const label = source?.name || '海通量化团队《海量专题152》'
  const ok = source?.status === 'verified'
  return (
    <div className="sNightSource">
      {source?.url && /^https?:\/\//i.test(source.url) ? (
        <a href={source.url} target="_blank" rel="noreferrer">
          {label} <ExternalLink size={13} />
        </a>
      ) : (
        <span>{label}</span>
      )}
      <span className={ok ? 'mint' : 'warn'}>
        {ok ? '已核验原文规则' : source?.status === 'changed' ? '原文有变，暂停提醒' : '原文待核验，暂停提醒'}
      </span>
      {source?.checked && <small>{source.checked.slice(0, 16).replace('T', ' ')}</small>}
      {source?.error && <small className="warn">{source.error}</small>}
    </div>
  )
}

function Summary(props: Props) {
  const { night, trial, side } = props
  const m = trial[side]
  const roll = m.walkForward ?? m.roll[m.sizing]
  const hold = m.independent[m.sizing]
  const test = m.test[m.sizing]
  const live = night.forward[side]
  const blocked = restriction(props)
  return (
    <section className="sRegimeSummary">
      <div className="sRegimeRow">
        <h3>
          {names[side]}{' '}
          <small>
            {m.walkForward && '冻结方案 · '}
            {sizing[m.sizing]}
          </small>
        </h3>
        <b className={blocked ? 'warn' : 'mint'}>{blocked ?? '已通过验证'}</b>
      </div>
      <p className="sNightRule">{m.label}</p>
      {m.walkForward && (
        <p>
          逐轮预定仓位合计 · {roll.samples} 笔
          {m.folds.every((f) => f.sizing) && (
            <>
              {' '}
              · 固定一手 {m.folds.filter((f) => f.sizing === 'fixed').length} 轮 · 动态{' '}
              {m.folds.filter((f) => f.sizing === 'dynamic').length} 轮
            </>
          )}
        </p>
      )}
      <div className="sRegimeFigures">
        <span>滚动净收益{net(roll)}</span>
        <span>滚动压力净{stress(roll)}</span>
        <span>去最佳三日压力净{trim(roll)}</span>
        <span>
          常规最大回撤<b className={roll.ddPct >= trial.limitPct ? 'warn' : ''}>{dd(roll)}</b>
        </span>
      </div>
      <p>
        滚动压力回撤{' '}
        <b className={roll.stressDdPct >= trial.limitPct ? 'warn' : ''}>{dd(roll, roll.stressDdPct)}</b> ·
        剔除最佳三日后{' '}
        <b className={roll.trimDdPct >= trial.limitPct ? 'warn' : ''}>{dd(roll, roll.trimDdPct)}</b> · 上限{' '}
        {trial.limitPct}%
      </p>
      <table aria-label={names[side] + '原版与优化净收益，单位元'}>
        <thead>
          <tr>
            <th scope="col">方案</th>
            <th scope="col">笔数</th>
            <th scope="col">固定 1 手净利</th>
            <th scope="col">动态净利</th>
          </tr>
        </thead>
        <tbody>
          <CompareRow name="原版 15 分" pair={m.original15} />
          <CompareRow name="原版 30 分" pair={m.original30} />
          <CompareRow name={m.walkForward ? '滚动对照' : '逐轮优化'} pair={m.roll} selected />
          <CompareRow name="独立 240 日" pair={m.independent} />
          <CompareRow name="最新两日" pair={m.test} />
        </tbody>
      </table>
      <p>
        滚动压力达标 {m.stressPositive} / {m.folds.length} 轮 · 独立期压力净 {stress(hold)} 元
      </p>
      <p>
        独立期最差跳空 {amount(hold.gaps ? hold.gapWorst : null)} 元 · 最新两日
        {test.gaps ? (
          <>
            {' '}
            跨日 {test.gaps} 笔，压力净 {stress(test)} 元
          </>
        ) : (
          <b className="warn"> 无跨日交易</b>
        )}
      </p>
      <p>
        在线观察 {live.days} 日 · 已评 {live.stats.samples} / 30 笔 · 漏评 {live.missed} 笔
      </p>
    </section>
  )
}

function Comparison({ trial, side }: Props) {
  const m = trial[side]
  const rows: [string, Pair | undefined, boolean][] = [
    ['滚动 15 分', m.original15, false],
    ['滚动 30 分', m.original30, false],
    ['滚动优化', m.roll, true],
    ['独立 15 分', m.original15Independent, false],
    ['独立 30 分', m.original30Independent, false],
    ['独立优化', m.independent, true],
    ['两日 15 分', m.original15Test, false],
    ['两日 30 分', m.original30Test, false],
    ['两日优化', m.test, true],
  ]
  return (
    <section className="sRegimeSide">
      <h3>{names[side]} · 原版与优化对照</h3>
      <table aria-label={names[side] + '原版与优化研究，净利单位元'}>
        <thead>
          <tr>
            {['区间', '笔数', '原版单利', '固定净利', '动态净利'].map((k) => (
              <th scope="col" key={k}>
                {k}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(
            ([label, pair, optimized]) =>
              pair && (
                <tr key={label} className={optimized ? 'sRegimeTest' : ''}>
                  <th scope="row">{label}</th>
                  <td data-title="笔数">{pair.fixed.samples}</td>
                  <td data-title="原版单利">
                    {optimized || !pair.fixed.samples ? '—' : pct(pair.fixed.simplePct ?? null)}
                  </td>
                  <td data-title="固定净利">{net(pair.fixed)}</td>
                  <td data-title="动态净利">{net(pair.dynamic)}</td>
                </tr>
              ),
          )}
        </tbody>
      </table>
      <CostLimits
        label={m.walkForward ? '滚动合计 · 逐轮预定仓位' : '滚动优化 · ' + sizing[m.sizing]}
        s={m.walkForward ?? m.roll[m.sizing]}
      />
    </section>
  )
}

function Segments({ title, rows }: { title: string; rows: (Segment | Fold)[] }) {
  return (
    <details>
      <summary>
        {title} · {rows.length} 段
      </summary>
      <div className="sRegimeFolds">
        {rows.map((f, i) => (
          <div key={f.start}>
            <strong>
              第 {i + 1} 段 · {f.start} 至 {f.end} · {f.stats.fixed.samples} 笔
              {'sizing' in f && f.sizing && <> · 预定仓位 {sizing[f.sizing]}</>}
            </strong>
            {'label' in f && (
              <small>
                {f.label} · 训练 {f.trainStart} 至 {f.trainEnd}
              </small>
            )}
            {(['fixed', 'dynamic'] as const).map((k) => (
              <p key={k}>
                {sizing[k]} · 净收益 {net(f.stats[k])} · 压力净 {stress(f.stats[k])} · 回撤 {dd(f.stats[k])}
              </p>
            ))}
          </div>
        ))}
      </div>
    </details>
  )
}

function Validation({ night, trial, side }: Props) {
  const m = trial[side]
  const live = night.forward[side]
  const positive = m.independentFolds.filter((f) => f.stats[m.sizing].stress > 0).length
  return (
    <section className="sRegimeSide">
      <h3>
        {names[side]} · {sizing[m.sizing]}
      </h3>
      <small>{m.label}</small>
      <table aria-label={names[side] + '各阶段净收益，单位元'}>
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
          {stages(m).map(([name, s]) => (
            <MetricRow
              name={name}
              key={name}
              s={s}
              selected={s === m.walkForward || s === m.independent[m.sizing]}
            />
          ))}
          <MetricRow name="最新两日" s={m.test[m.sizing]} />
          <MetricRow name="在线模拟" s={live.stats} />
        </tbody>
      </table>
      <p>
        滚动盈利 {m.positive} 轮 · 压力达标 {m.stressPositive} 轮 · 独立期压力盈利 {positive} /{' '}
        {m.independentFolds.length} 段
      </p>
      {!!m.reasons.length && <p className="warn">{m.reasons.join('。')}</p>}
      <Segments title={names[side] + '逐轮验证'} rows={m.folds} />
      <Segments title="独立期分段" rows={m.independentFolds} />
      {!!m.test[m.sizing].samples && (
        <p>
          最新两日压力回撤 {num(m.test[m.sizing].stressDrawdown)} 元（
          {dd(m.test[m.sizing], m.test[m.sizing].stressDdPct)}）
        </p>
      )}
      <TradeLedger trades={m.trades} />
      <p>
        在线模拟 {live.good} / {live.days} 日压力盈利 · 漏评 {live.missed} 笔 · 连亏 {live.streak} 笔
      </p>
      {live.stats.samples > 0 && (
        <>
          <small>
            最近 {Math.min(10, live.stats.samples)} 笔压力净 {amount(live.recentStress)} 元 · 在线最大回撤{' '}
            {num(live.stats.drawdown)} 元
          </small>
          <small>
            在线剔除最佳三日后压力净 {amount(live.stats.exBest3)} 元 · 预算不足 {live.stats.overBudget} 笔
          </small>
        </>
      )}
    </section>
  )
}

function Risks({ trial, side }: Props) {
  const m = trial[side]
  return (
    <section className="sRegimeSide">
      <h3>
        {names[side]} · {sizing[m.sizing]}
      </h3>
      {stages(m).map(([name, s]) => {
        const ok = s.exBest3 > 0 && s.exBest3 >= s.trimDrawdown && s.trimDdPct < trial.limitPct
        return (
          <div className="sNightRisk" key={name}>
            <strong>
              {name} · 实际跨日 {s.gaps} 笔 · 一手超预算 {s.overBudget} 笔
            </strong>
            {s.samples ? (
              <>
                <p>
                  净收益 {net(s)} · 常规回撤 {num(s.drawdown)} 元（{dd(s)}）
                </p>
                <p>
                  压力净 {stress(s)} · 压力回撤 {num(s.stressDrawdown)} 元
                  <b className={s.stressDdPct >= trial.limitPct ? 'warn' : ''}>（{dd(s, s.stressDdPct)}）</b>
                </p>
                <p>
                  剔除后压力净 {trim(s)} · 重算回撤 {num(s.trimDrawdown)} 元{' '}
                  <b className={ok ? '' : 'warn'}>（{dd(s, s.trimDdPct)}）</b>
                </p>
                <small>
                  剔除平仓日及压力净收益 {s.top3.map((t) => t.day + ' ' + signed(t.stress)).join('、') || '—'}
                </small>
                {s.gaps > 0 && (
                  <>
                    <p>
                      跳空毛收益 {amount(s.gapGross)} · 最差一笔 {amount(s.gapWorst)} · 最差 5% 均值{' '}
                      {amount(s.gapTail)}
                    </p>
                    <small>
                      隔夜前 {signed(s.beforeGross)} · 次日开盘后 {signed(s.afterGross)} · 当日提前平仓{' '}
                      {signed(s.earlyGross)}
                    </small>
                  </>
                )}
              </>
            ) : (
              <small>无成交样本。</small>
            )}
          </div>
        )
      })}
    </section>
  )
}

function Rules({ trial, fees }: { trial: Trial; fees: Swing['fees'] }) {
  return (
    <details className="sRegimeRules">
      <summary>规则、费用与提醒门槛</summary>
      <p>
        原版取收盘前 15 或 30 分钟涨跌，跌做多、涨做空，15:00 同时形成信号并按收盘价模拟入场，下一交易日 10:00
        退出。该成交假设只供研究，不能触发提醒。
      </p>
      <p>
        优化方案按方向各用 {trial.trainDays} 个交易日训练，选择 14:35、14:45 或 14:54
        已收盘的分钟线判断反转，按下一分钟开盘价模拟入场，最晚于下一交易日 09:35、10:00 或 10:25 退出。比较 15
        与 30 分钟窗口及是否过滤波动。冻结规则后不使用独立期或最新两日改选。
      </p>
      <p>
        每个方向单独模拟 {num(trial.capital / 10000, 0)} 万元，每手每点 {trial.multiplier}{' '}
        元。手续费按成交额计算，开仓万分之 {fees.open}，平今万分之 {fees.close}，平昨万分之 {fees.overnight}
        。每边滑点 {fees.slip} 跳，每跳 {fees.tick} 点，压力测试每边再加 1 跳。
      </p>
      <p>
        仓位同时考虑止损和跳空风险。按单笔 0.25%
        预算与名义金额上限测算，研究保留至少一手，线上超预算不提醒。动态仓位须在训练、滚动和独立期持续优于固定一手，回撤不得增加。
      </p>
      <p>
        训练至少 90 笔，滚动至少 120 笔，8 轮每轮至少 10 笔，至少 6 轮压力盈利。独立期至少 60 笔，4 段中至少 3
        段压力盈利。训练、滚动、独立期都须压力盈利并覆盖常规和压力回撤，剔除最佳三日后仍须压力盈利并覆盖重算回撤。
        {(trial.long.walkForward || trial.short.walkForward) &&
          '逐轮预定仓位的合计结果也须通过相同的压力和回撤检验。'}
        最新两日须有一笔完整跨日交易，压力净额为正并覆盖常规和压力回撤。以上各项最大回撤均须低于{' '}
        {trial.limitPct}%。
      </p>
      <p>
        同规则在线模拟至少 5 日、30 笔，无漏评，压力盈利日占比至少 60%。累计及最近 10
        笔压力净收益均为正，净收益覆盖最大回撤且回撤低于 {trial.limitPct}
        %。在线剔除最佳三日后压力净收益仍须为正且覆盖回撤，预算不足的样本不能用于取得提醒资格。原文核验、历史验证、在线观察和风控全部通过后，IH0
        才能发出方向提醒。
      </p>
    </details>
  )
}

export function NightPanel({ night, paused }: { night?: Night | null; paused: string }) {
  const trial = night?.latest
  const signal = paused ? null : nightSide(night)
  const current = night?.current && !night.error && night.source?.status === 'verified'
  return (
    <section className="panel box sRegime sSwing sNight">
      <div className="sectionTitle">
        <h2>
          <MoonStar size={18} className="mint" />
          五年隔夜研究<small>IH0{trial && ' · 截至 ' + trial.through}</small>
        </h2>
        <span className="sRegimeMarket">
          <Activity size={15} />
          {paused || '方向提醒'}
          <b className={signal ? (signal === 'long' ? 'up' : 'down') : 'muted'}>
            {signal ? (signal === 'long' ? '偏多提醒' : '偏空提醒') : '仅观察'}
          </b>
        </span>
      </div>
      <Source source={night?.source} />
      {night?.busy && <p>正在更新五年历史与独立验证…</p>}
      {night?.error && night.error !== night.source?.error && <p className="warn">{night.error}</p>}
      {night && trial ? (
        <>
          {!paused && current && (night.signal === 'flat' || signal) && night.reason && <p>{night.reason}</p>}
          {current && <Positions positions={night.positions} />}
          <div className="sRegimeGrid sRegimeIntro">
            {directions.map((side) => (
              <Summary key={side} side={side} trial={trial} night={night} />
            ))}
          </div>
          <small>
            金额为元。原版 15 或 30 分钟反转按 15:00 收盘价入场，下一交易日 10:00
            退出，仅供历史对照。滚动期比较原版和逐轮优化，固定 1 手与动态 1–2 手采用相同进出场。
            {(trial.long.walkForward || trial.short.walkForward) &&
              '逐轮预定仓位只用各轮训练段选定，表内两列分别按全程固定与全程动态重算。'}
          </small>
          <small>
            独立期 {trial.independentDates.join(' 至 ')} 仅与本轮选参隔离，旧版本曾使用同期数据。最新两日{' '}
            {trial.testDates.join('、')} 单列。
          </small>
          <div className="sRegimeFoot">
            <details className="sRegimeDetails">
              <summary>原版对照与成本试算</summary>
              <Scenario key={trial.id} trial={trial} fees={trial.fees ?? night.fees} plans={plans} />
              <p>
                试算采用滚动期数据。下表沿用报告成本，原版单利按无杠杆、未扣费的百分比收益累加，固定与动态净利均已扣除手续费及滑点。
              </p>
              <div className="sRegimeGrid">
                {directions.map((side) => (
                  <Comparison key={side} side={side} trial={trial} night={night} />
                ))}
              </div>
            </details>
            <details className="sRegimeDetails">
              <summary>逐轮验证、独立期与在线观察</summary>
              <p>
                历史从 {trial.start} 开始，滚动验证 {trial.long.folds[0]?.start} 至{' '}
                {trial.long.folds.at(-1)?.end}。独立期和最新两日均使用冻结规则。
              </p>
              <div className="sRegimeGrid">
                {directions.map((side) => (
                  <Validation key={side} side={side} trial={trial} night={night} />
                ))}
              </div>
            </details>
            <details className="sRegimeDetails">
              <summary>剔除最佳三日与跳空风险</summary>
              {trial.gap95 != null && (
                <p>
                  最近 60 次同合约开盘跳空绝对幅度的第 95 百分位为 {num(100 * (night.gap95 ?? trial.gap95), 3)}
                  %，用于估算下一笔仓位的跳空风险。
                </p>
              )}
              <p>
                分阶段剔除压力净收益最好的三个交易日，重新计算最大回撤。跳空按前一交易日收盘至次日开盘估算，分项毛收益均未扣费，单位为元。
              </p>
              <div className="sRegimeGrid">
                {directions.map((side) => (
                  <Risks key={side} side={side} trial={trial} night={night} />
                ))}
              </div>
            </details>
            <Rules trial={trial} fees={trial.fees ?? night.fees} />
            <small>仅模拟 · 不下单</small>
          </div>
        </>
      ) : (
        !night?.busy && !night?.error && <p>等待完整五年行情与验证结果，暂不发出方向提醒。</p>
      )}
    </section>
  )
}
