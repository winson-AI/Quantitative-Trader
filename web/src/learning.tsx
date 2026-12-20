import { ChevronDown, SlidersHorizontal } from 'lucide-react'
import { bj, num, signed, tone } from './types'

type Score = { samples: number; wins: number; net: number }
type Direction = 'long' | 'short'
type Side = Score & {
  gross: number
  correct: number
  wrong: number
  flat: number
  drawdown: number
  stress: number
}
type Stats = Side & { long: Side; short: Side }
type Review = {
  am: Side
  pm: Side
  worst: {
    time: string
    entry: number
    exit: number
    score: number
    net: number
    factors: { name: string; points: number; value: string }[]
  } | null
}
type Stage = { start: string; end: string; days: number; before: Stats; after: Stats }
type Trial = {
  through: string
  created: string
  label: string
  cost: number
  accepted: boolean
  blocked: Direction[]
  breakdown?: Record<Direction, Review>
  reasons: string[]
  train: Stage
  check: Stage
  test: Stage
  sources: string[]
  candidates: number
}
type Mini = Pick<Trial, 'through' | 'label' | 'accepted' | 'cost' | 'blocked'> &
  Pick<Score, 'net' | 'samples'>
export type Learning = {
  error: string
  busy: boolean
  latest: Trial | null
  history: Mini[]
  shadow: Score & { missed: number; before?: Score }
  current: boolean
}

const rate = (s: Score, count = s.wins) => (s.samples ? num((100 * count) / s.samples, 1) + '%' : '—')
const directions = (sides?: Direction[]) =>
  sides?.map((side) => (side === 'long' ? '偏多' : '偏空')).join('、')
function Points({ item }: { item: Pick<Score, 'samples' | 'net'> }) {
  return <b className={item.samples ? tone(item.net) : 'muted'}>{item.samples ? signed(item.net) : '—'}</b>
}

function SessionDetails({ review, name }: { review: Review; name: string }) {
  const { am, pm, worst } = review
  return (
    <details className="sLearnDetail">
      <summary>
        {name}分时复盘{worst && '与最弱一笔'}
      </summary>
      <p className="sLearnSessions">
        <span>
          上午 {am.samples} 笔 · 净 <Points item={am} /> 点
        </span>
        <span>
          下午 {pm.samples} 笔 · 净 <Points item={pm} /> 点
        </span>
      </p>
      {worst && (
        <>
          <p>
            最弱一笔 · {worst.time.slice(5, 16)} 评分 {signed(worst.score, 0)} · 模拟 {num(worst.entry, 1)} →{' '}
            {num(worst.exit, 1)} · 净 <b className={tone(worst.net)}>{signed(worst.net)}</b> 点
          </p>
          <div className="sFactorList">
            {worst.factors.map((f) => (
              <div key={f.name}>
                <span>{f.name}</span>
                <span>{f.value}</span>
                <b className={tone(f.points)}>{signed(f.points, 0)}</b>
              </div>
            ))}
          </div>
        </>
      )}
    </details>
  )
}

function Breakdown({ side, trial }: { side: Direction; trial: Trial }) {
  const original = trial.test.before[side]
  const candidate = trial.test.after[side]
  const review = trial.breakdown?.[side]
  const name = side === 'long' ? '偏多' : '偏空'
  const { samples, correct, wrong, flat, wins, gross } = original
  const parts = [
    ['净胜', wins],
    ['反向', wrong],
    ['持平', flat],
    ['成本抵消', correct - wins],
  ] as const
  return (
    <div>
      <h3>
        {name} · 原始 {samples} 笔
        {!!samples && (
          <span>
            毛点数 {signed(gross)} · 净 <Points item={original} /> 点
          </span>
        )}
      </h3>
      {samples ? (
        <>
          <div className="sLearnBar" aria-hidden="true">
            {parts.map(([label, count]) => (
              <i key={label} style={{ flexGrow: count }} />
            ))}
          </div>
          <div className="sLearnKey">
            {parts.map(([label, count]) => (
              <span key={label}>
                {label} {count}
              </span>
            ))}
          </div>
        </>
      ) : (
        <p className="note">原始规则没有该方向的样本。</p>
      )}
      <p>
        候选 {candidate.samples} 笔 · 净胜率 {rate(candidate)} · 净 <Points item={candidate} /> 点
      </p>
      {review && !!samples && <SessionDetails review={review} name={name} />}
    </div>
  )
}

function Comparison({ title, stage }: { title: string; stage: Stage }) {
  const { before, after } = stage
  return (
    <table>
      <caption>
        <strong>{title}</strong>
        {stage.days !== 2 && ' · ' + stage.days + ' 日'}
        <small>
          {stage.start} 至 {stage.end}
        </small>
      </caption>
      <thead>
        <tr>
          <th scope="col">指标</th>
          <th scope="col">原始</th>
          <th scope="col">候选</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <th scope="row">样本</th>
          <td>{before.samples}</td>
          <td>{after.samples}</td>
        </tr>
        <tr>
          <th scope="row">方向准确率</th>
          <td>{rate(before, before.correct)}</td>
          <td>{rate(after, after.correct)}</td>
        </tr>
        <tr>
          <th scope="row">净胜率</th>
          <td>{rate(before)}</td>
          <td>{rate(after)}</td>
        </tr>
        <tr>
          <th scope="row">净点数</th>
          <td>
            <Points item={before} />
          </td>
          <td>
            <Points item={after} />
          </td>
        </tr>
        <tr>
          <th scope="row">每笔净点数</th>
          <td>{before.samples ? signed(before.net / before.samples) : '—'}</td>
          <td>{after.samples ? signed(after.net / after.samples) : '—'}</td>
        </tr>
        <tr>
          <th scope="row">最大回撤</th>
          <td>{before.samples ? num(before.drawdown) : '—'}</td>
          <td>{after.samples ? num(after.drawdown) : '—'}</td>
        </tr>
        <tr>
          <th scope="row">加费后净点数</th>
          <td>{before.samples ? signed(before.stress) : '—'}</td>
          <td>{after.samples ? signed(after.stress) : '—'}</td>
        </tr>
      </tbody>
    </table>
  )
}

function TrialDetails({ trial }: { trial: Trial }) {
  const { test, accepted, reasons } = trial
  return (
    <>
      <div className="sLearnRule">
        <strong>候选规则 · {trial.label}</strong>
        <small>
          {trial.candidates} 组候选 · 每笔往返 {num(trial.cost)} 点
        </small>
      </div>
      <p className={accepted ? 'mint' : 'warn'}>
        {accepted ? '候选通过对照检验，已归档。' : '候选未通过对照检验。'}
        {reasons.join('。')}
      </p>
      <div className="sLearnSides">
        <Breakdown side="long" trial={trial} />
        <Breakdown side="short" trial={trial} />
      </div>
      <p className="note">
        {test.start} 至 {test.end}{' '}
        方向复盘。反向、持平按扣费前价格变化统计。成本抵消表示方向正确，扣费后未盈利。
      </p>
      <div className="sLearnStages">
        <Comparison title="历史训练" stage={trial.train} />
        <Comparison title="后段验证" stage={trial.check} />
        <Comparison title="两日独立检验" stage={test} />
      </div>
      <p className="note">
        训练结束后锁定规则，后段和最近两日均不参与选参。方向准确率按扣费前判断，回撤按点数计。加费测试每笔额外扣
        0.4 点。
        {trial.sources.join('、')} · {bj(trial.created)} 生成
      </p>
    </>
  )
}

function learningStatus(learning: Learning | null | undefined, previous: boolean) {
  if (learning?.busy) return '训练中'
  if (learning?.error) return '等待重试'
  if (previous) return '等待更新'
  if (!learning?.latest) return '等待训练'
  return learning.latest.accepted ? '对照通过' : '对照未通过'
}

type Props = { symbol: string; learning?: Learning | null; cost: number; due: boolean }
export function LearningPanel({ symbol, learning, cost, due }: Props) {
  const { latest, busy, error, shadow, history } = learning ?? {}
  const blocked = directions(latest?.blocked)
  const previous = !!latest && !!(busy || error || latest.cost !== cost || due || learning?.current === false)
  return (
    <details className="panel sLearn">
      <summary>
        <h2>
          <span>
            <SlidersHorizontal className="mint" size={18} />
            原始信号复盘 <small>{symbol} · 仅对照</small>
          </span>
          <span className={'sState' + (error || (!busy && latest && !latest.accepted) ? ' sLearnWarn' : '')}>
            {learningStatus(learning, previous)}
          </span>
          <span className="sLearnBrief">
            {latest ? (
              <>
                {previous ? '上期截至' : '截至'} {latest.through} · 两日净点数
                <span>
                  原始 <Points item={latest.test.before} /> → 候选 <Points item={latest.test.after} />
                </span>
              </>
            ) : (
              '随两日回归自动更新'
            )}
          </span>
          <ChevronDown size={17} className="mint" />
          {blocked && (
            <span className="sLearnDefense warn">
              {previous && '上期'}原始信号 · {blocked}连续三段亏损
            </span>
          )}
        </h2>
      </summary>
      <div className="sLearnBody">
        {error && <p className="warn">{error}</p>}
        {previous && <p className="note warn">以下是上次完成的检验，使用当时的数据与成本。</p>}
        {latest ? (
          <>
            <TrialDetails trial={latest} />
            {shadow && (
              <div className="sLearnTrack">
                <h3>在线对照观察</h3>
                {shadow.before && (
                  <span>
                    原始 {shadow.before.samples} 笔 · 净胜率 {rate(shadow.before)} · 净{' '}
                    <Points item={shadow.before} /> 点
                  </span>
                )}
                <span>
                  候选 {shadow.samples} 笔 · 净胜率 {rate(shadow)} · 净 <Points item={shadow} /> 点 · 漏评{' '}
                  {shadow.missed} 笔
                </span>
              </div>
            )}
          </>
        ) : (
          !error && <p>{busy ? '正在训练并检验候选规则。' : '等待完整分钟线，数据就绪后自动训练。'}</p>
        )}
        <p className="note">候选仅保留符合规则的原始信号。以上结果仅用于对照研究，不参与方向提醒。</p>
        {!!history?.length && (
          <details className="sLearnHistory">
            <summary>过往检验 · {history.length} 期</summary>
            {history.map((item, i) => (
              <div key={i}>
                <span>{item.through}</span>
                <span>
                  {item.label} · 往返 {num(item.cost)} 点
                  {!!item.blocked?.length && (
                    <span className="warn"> · {directions(item.blocked)}连续三段亏损</span>
                  )}
                </span>
                <span>
                  两日 {item.samples} 笔 · 净 <Points item={item} /> 点
                </span>
                <span className={item.accepted ? 'mint' : 'muted'}>{item.accepted ? '通过' : '未通过'}</span>
              </div>
            ))}
          </details>
        )}
      </div>
    </details>
  )
}
