import { Layers } from 'lucide-react'
import { num, signed } from './types'
import {
  ArchiveHeader,
  DirectionPanel,
  Pricing,
  mean,
  names,
  points,
  type Direction,
  type Regime,
  type Stats,
  type Trial,
} from './regime'

const periods = [15, 30, 60] as const
type Period = (typeof periods)[number]
type AuditStats = Omit<Stats, 'types' | 'drawdown'>
type Audit = { full: AuditStats; common: Record<5 | Period, AuditStats> }
type Experiment = Trial & {
  audit: Record<Direction, Audit> & { start: string; end: string }
} & Record<Direction, { horizon: Period }>
export type Multi = Omit<Regime, 'latest'> & { latest: Experiment | null }

function DirectionSummary({ trial, multi, side }: { trial: Experiment; multi: Multi; side: Direction }) {
  const model = trial[side]
  const { roll, test } = model
  const live = multi.forward[side]
  const status = !multi.current || multi.error ? '上期记录' : model.passed ? '对照通过' : '对照未通过'
  return (
    <section className="sRegimeSummary">
      <div className="sRegimeRow">
        <h3>
          {names[side]}{' '}
          <small>
            最长 {model.horizon} 分钟 · 滚动 {roll.samples} 笔
          </small>
        </h3>
        <b className={model.passed ? 'muted' : 'warn'}>{status}</b>
      </div>
      <div className="sRegimeFigures">
        <span>滚动毛点{points(roll.samples ? roll.gross : null)}</span>
        <span>
          手续费<b>{num(roll.samples ? roll.fees : null)}</b>
        </span>
        <span>
          滑点<b>{num(roll.samples ? roll.slippage : null)}</b>
        </span>
        <span>滚动净点{points(roll.samples ? roll.net : null)}</span>
        <span>两日净点{points(test.samples ? test.net : null)}</span>
      </div>
      {test.samples ? (
        <p>
          独立两日{' '}
          <span className={test.samples < 6 ? 'warn' : ''}>
            {test.samples} 笔{test.samples < 6 && '（不足 6 笔）'}
          </span>{' '}
          · <span>单笔净 {mean(test)}</span> · <span>对照均值 {mean(model.baseline)}</span> ·{' '}
          <span>压力净 {points(test.stress)}</span>
        </p>
      ) : (
        <p>独立两日没有符合条件的样本，未达到 6 笔检验门槛。</p>
      )}
      <p>
        在线对照 {live.days} 日 · 已评 {live.stats.samples} 笔 · 漏评 {live.missed} 笔 · 净{' '}
        {points(live.stats.samples ? live.stats.net : null)} 点
      </p>
    </section>
  )
}

function AuditTable({ side, audit }: { side: Direction; audit: Audit }) {
  const full = audit.full
  return (
    <section className="sRegimeSide">
      <h3>{names[side]} · 同入场对照</h3>
      <p>
        原 5 分钟全量 {full.samples} 笔 · 毛 {signed(full.gross)} · 手续费 {num(full.fees)} · 滑点{' '}
        {num(full.slippage)} · 净 {points(full.samples ? full.net : null)}
      </p>
      {!!full.samples && (
        <small>
          平均每笔成本 {num((full.fees + full.slippage) / full.samples)} 点。方向正确 {full.correct} 笔，其中{' '}
          {full.correct - full.wins} 笔扣除成本后未盈利。
        </small>
      )}
      <table aria-label={names[side] + '同一入场不同持有时间'}>
        <thead>
          <tr>
            <th scope="col">持有</th>
            <th scope="col">笔数</th>
            <th scope="col">毛点数</th>
            <th scope="col">手续费</th>
            <th scope="col">滑点</th>
            <th scope="col">净点数</th>
            <th scope="col">单笔净</th>
          </tr>
        </thead>
        <tbody>
          {([5, ...periods] as const).map((period) => {
            const s = audit.common[period]
            return (
              <tr key={period}>
                <th scope="row">{period} 分钟</th>
                <td data-title="笔数">{s.samples}</td>
                <td data-title="毛点数">{points(s.samples ? s.gross : null)}</td>
                <td data-title="手续费">{num(s.samples ? s.fees : null)}</td>
                <td data-title="滑点">{num(s.samples ? s.slippage : null)}</td>
                <td data-title="净点数">{points(s.samples ? s.net : null)}</td>
                <td data-title="单笔净">{mean(s)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function EntryAudit({ trial }: { trial: Experiment }) {
  const { audit } = trial
  return (
    <details className="sRegimeDetails sMultiAudit">
      <summary>同一入场 · 5 / 15 / 30 / 60 分钟与成本归因</summary>
      <p>
        {audit.start} 至 {audit.end}，回看 5 分钟「趋势与反转」的五轮滚动样本。表中仅比较同一时段内可持有满 60
        分钟的入场，固定持有时间，不使用动态退出。样本可能重叠，累计点数仅供比较。
      </p>
      <div className="sRegimeGrid">
        <AuditTable side="long" audit={audit.long} />
        <AuditTable side="short" audit={audit.short} />
      </div>
    </details>
  )
}

function Rules({ multi }: { multi: Multi }) {
  const trial = multi.latest
  return (
    <details className="sRegimeRules">
      <summary>共振规则、检验方法与费率</summary>
      <p>
        上午和下午各预热 60 分钟，之后每 5 分钟判断一次，休盘前最后 15 分钟停止新判断。 将 15、30、60
        分钟开收差按波幅和时间折算强度。须有包含 60 分钟在内的 2 或 3 个周期同向达标，
        再检查顺势回调或过度偏离后的反转。多空分别模拟，同方向不重复持仓。
        止损与目标随平均真实波幅（ATR）调整，支持跟踪止盈，不跨休市。
      </p>
      <p>
        每轮训练 {trial?.trainDays ?? 120} 个交易日，用随后 {trial?.foldDays ?? 20} 日验证，共 6 轮。
        最终训练和滚动合计各至少 60 笔，各轮验证至少 12 笔。锁定参数后独立检验最近两个交易日，至少 6
        笔且两天分别盈利。各项压力成本后均须盈利，单笔净点数还须超过同期同费率的原始固定权重 5 分钟信号。
      </p>
      <Pricing fees={trial?.fees ?? multi.fees} />
    </details>
  )
}

type Props = { symbol: string; multi?: Multi | null }
export function MultiPanel({ symbol, multi }: Props) {
  const trial = multi?.latest
  return (
    <details className="panel box sRegime sRegimeArchive sMulti">
      <ArchiveHeader
        symbol={symbol}
        title="多周期共振"
        period="15 / 30 / 60 分钟"
        icon={Layers}
        trial={trial}
      />
      <p>原多周期模型仅作历史对照，不参与方向提醒。</p>
      {multi?.error && <p className="warn">{multi.error}</p>}
      {multi?.busy && <p>正在更新历史对照…</p>}
      {multi && trial ? (
        <>
          <small>
            {multi.current && !multi.error ? '研究区间' : '上期记录'} {trial.start} 至 {trial.through}
          </small>
          <div className="sRegimeGrid sRegimeIntro">
            <DirectionSummary multi={multi} trial={trial} side="long" />
            <DirectionSummary multi={multi} trial={trial} side="short" />
          </div>
        </>
      ) : (
        !multi?.busy && !multi?.error && <p>尚无历史对照记录。</p>
      )}
      {multi && (
        <div className="sRegimeFoot">
          {trial && (
            <>
              <EntryAudit trial={trial} />
              <details className="sRegimeDetails">
                <summary>多空滚动验证、独立两日与动态止盈止损</summary>
                <div className="sRegimeGrid">
                  <DirectionPanel regime={multi} trial={trial} side="long" />
                  <DirectionPanel regime={multi} trial={trial} side="short" />
                </div>
              </details>
            </>
          )}
          <Rules multi={multi} />
          <small>均为指数点 · 仅供对照</small>
        </div>
      )}
    </details>
  )
}
