import { useCallback, useEffect, useRef, useState } from 'react'
import { CalendarCheck2, RefreshCw, Library, PencilLine } from 'lucide-react'
import { api, bj, pct, signed, tone } from './types'
import { Dialog, ErrorNote } from './shared'

type Measurement = { return_pct: number; drawdown_pct: number; trades: number; per_day: number[] }
export type Pair = { dates: string[]; before: Measurement; after: Measurement; delta_pct: number }
type Report = Pair & {
  id: string
  created: string
  source: string
  fee: number
  kind: string
  version: string | null
}
type Status = {
  latest: Report | null
  history: Report[]
  error: string
  checked: string | null
  next_date: string
  due: boolean
  through: string
  version: string | null
}
export type Memory = {
  id: string
  date: string
  saved: string
  params: Record<string, number>
  summary: string
  fee: number
  tick_days: number
  parent: string | null
}
const dateLabel = (dates: string[]) => dates.map((d) => d.slice(5).replace('-', '/')).join(' – ')

export function PairSummary({ pair, tail }: { pair: Pair; tail?: string }) {
  return (
    <div className="pairSummary">
      <div>
        <b>最近两日对照</b>
        <small>{dateLabel(pair.dates)}</small>
      </div>
      <div>
        <span>原规则 {pct(pair.before.return_pct)}</span>
        <span>修正后 {pct(pair.after.return_pct)}</span>
        <strong className={tone(pair.delta_pct)}>{signed(pair.delta_pct, 3)} 个百分点</strong>
      </div>
      {tail && tail >= pair.dates[0] && (
        <p className="note warn">两日窗口包含 Tick 采样期，不能视为独立检验。</p>
      )}
    </div>
  )
}

export function ReviewPanel({
  path,
  version,
  library,
  edit,
  disabled,
}: {
  path: string
  version: string | null
  library: Memory[]
  edit: (m: Memory) => void
  disabled: boolean
}) {
  const [state, set] = useState<Status>(),
    [selected, pick] = useState(''),
    [busy, wait] = useState(false),
    [error, fail] = useState(''),
    [open, show] = useState(false)
  const request = useRef(0)
  const read = useCallback(
    async (manual = false) => {
      const seq = ++request.current
      if (manual) wait(true)
      try {
        const result = await api<Status>(path, manual ? 'POST' : 'GET')
        if (seq !== request.current) return
        if (result.version !== version) {
          fail('生效规则已变化，请重新打开微调页面。')
          return
        }
        set(result)
        if (manual) pick('')
        fail('')
      } catch (e) {
        if (seq === request.current) fail((e as Error).message)
      } finally {
        if (manual) wait(false)
      }
    },
    [path, version],
  )
  useEffect(() => {
    if (busy) return
    void read()
    const timer = setInterval(() => void read(), state?.latest || state?.error ? 30000 : 4000)
    return () => clearInterval(timer)
  }, [busy, read, !!state?.latest, !!state?.error])
  const r = state?.history.find((h) => h.id === selected) || state?.latest
  const personal = !!version
  return (
    <section className="panel box twoDay">
      <div className="sectionTitle">
        <h2>
          <CalendarCheck2 size={18} className="mint" />
          两日回归 <small>{personal ? '个人规则' : '内置规则'} · 每 2 个交易日</small>
        </h2>
        <div className="pairActions">
          {state && state.history.length > 1 && (
            <select aria-label="两日回归历史" value={selected} onChange={(e) => pick(e.target.value)}>
              <option value="">最近一期</option>
              {state.history.slice(1).map((h) => (
                <option value={h.id} key={h.id}>
                  {h.dates.join(' 至 ')} · {h.id.slice(0, 4)}
                </option>
              ))}
            </select>
          )}
          <button className="btn" onClick={() => show(true)} disabled={disabled || busy}>
            <Library size={15} />
            经验库 · {library.length}
          </button>
          <button className="btn" onClick={() => void read(true)} disabled={busy || disabled}>
            <RefreshCw size={14} className={busy ? 'spin' : ''} />
            {busy ? '联网更新中' : '立即复验'}
          </button>
        </div>
      </div>
      {r && (
        <div className="reviewValues">
          {r.dates.map((d, i) => (
            <div key={d}>
              <small>{d}</small>
              <b className={tone(r.after.per_day[i])}>{pct(r.after.per_day[i], 3)}</b>
            </div>
          ))}
          <div>
            <small>两日累计</small>
            <b className={tone(r.after.return_pct)}>{pct(r.after.return_pct, 3)}</b>
          </div>
          {personal && (
            <div>
              <small>较修正前</small>
              <b className={tone(r.delta_pct)}>{signed(r.delta_pct, 3)} 个百分点</b>
            </div>
          )}
          <div>
            <small>最大回撤</small>
            <b>{pct(r.after.drawdown_pct, 3)}</b>
          </div>
          <div>
            <small>成交次数</small>
            <b>{r.after.trades}</b>
          </div>
        </div>
      )}
      {(error || state?.error) && (
        <ErrorNote>
          {error || state?.error} {r ? '当前显示上次保存的报告。' : '暂未产生有效报告。'}
        </ErrorNote>
      )}
      <div className="reviewLine">
        <span>
          {r
            ? (selected ? '历史记录 · ' : '') +
              r.source +
              ' · 单边 ' +
              r.fee +
              ' bp · ' +
              (r.after.trades ? '保留此前仓位' : '窗口内无新成交，延续此前仓位')
            : '等待两日完整收盘数据，可手动联网复验。'}
        </span>
        <span>
          {state?.checked ? '最近检查 ' + bj(state.checked) + ' · ' : ''}
          {state?.due
            ? '到期等待更新'
            : state?.next_date
              ? '下次收盘后更新 ' + state.next_date
              : '按交易日历更新'}
        </span>
      </div>
      {open && (
        <Dialog title="已保存的修正经验" close={() => show(false)}>
          <p>应用过的个人版本保存在本机。载入后可以继续修改，提交并联网回归后才能重新应用。</p>
          {library.length === 0 ? (
            <p className="note">尚未应用个人规则。未启用的候选可从验证历史继续修正。</p>
          ) : (
            <div className="memoryList">
              {library.map((m) => (
                <div key={m.id}>
                  <div className="sectionTitle">
                    <b>
                      {bj(m.saved)} · {m.id.slice(0, 6)} {m.id === version ? ' · 生效中' : ''}
                    </b>
                    <button
                      className="textbtn"
                      onClick={() => {
                        show(false)
                        edit(m)
                      }}
                    >
                      <PencilLine size={14} />
                      载入修正
                    </button>
                  </div>
                  <p>{m.summary}</p>
                  <small>
                    单边 {m.fee} bp · 行情截至 {m.date}
                    {m.tick_days ? ' · Tick ' + m.tick_days + ' 日' : ''}
                    {m.parent ? ' · 源自 ' + m.parent.slice(0, 6) : ''}
                  </small>
                </div>
              ))}
            </div>
          )}
        </Dialog>
      )}
    </section>
  )
}
