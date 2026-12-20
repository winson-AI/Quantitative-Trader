import { useEffect, useState } from 'react'
import {
  ArrowUpRight,
  BookOpenText,
  CalendarClock,
  CheckCircle2,
  Clock3,
  Download,
  ExternalLink,
  FileClock,
  FlaskConical,
  Radio,
  ScrollText,
} from 'lucide-react'
import {
  api,
  bj,
  Dashboard,
  Detail,
  Market,
  marketNames,
  num,
  Paper,
  pct,
  Report,
  Reports,
  shortCode,
  states,
  strategies,
  Strategy,
  tone,
} from './types'
import { StrategyPick } from './board'
import { Emblem, ErrorNote, Loading, Signal } from './shared'
import { EquityChart } from './charts'

type Base = { data: Dashboard; strategy: Strategy; change: (s: Strategy) => void }
export function Backtest({
  data,
  strategy,
  change,
  symbol,
  select,
}: { symbol: string; select: (s: string) => void } & Base) {
  const [config, run] = useState({ fee: 10, days: 0 }),
    [q, set] = useState<Detail>(),
    [error, fail] = useState(''),
    [loading, load] = useState(true)
  const { fee, days } = config
  const info = data.strategies[strategy]
  const list = [...data.watch, ...data.indices],
    current = list.find((a) => a.symbol === symbol)
  const ruleKey = JSON.stringify(current?.rules)
  useEffect(() => {
    let active = true
    load(true)
    fail('')
    api<Detail>('detail/' + encodeURIComponent(symbol) + '?fee=' + fee + '&days=' + days)
      .then((v) => {
        if (active) set(v)
      })
      .catch((e) => {
        if (active) fail(e.message)
      })
      .finally(() => {
        if (active) load(false)
      })
    return () => {
      active = false
    }
  }, [symbol, config, current?.fetched, current?.issue, ruleKey])
  const a = q?.analyses[strategy],
    b = a?.backtest
  return (
    <div className="page">
      <div className="pageHeading">
        <h1>策略回测</h1>
        <p>用已收盘日线比较策略与买入持有，计入每次成交的单边成本。</p>
        <a href="#tuning" className="btn tuneShortcut">
          微调当前策略 <ArrowUpRight size={15} />
        </a>
      </div>
      <form
        className="panel box testForm"
        onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          run({ fee: Number(form.get('fee')), days: Number(form.get('days')) })
        }}
      >
        <label>
          回测标的
          <select value={symbol} onChange={(e) => select(e.target.value)}>
            {list.map((q) => (
              <option key={q.symbol} value={q.symbol}>
                {q.name} · {shortCode(q)}
              </option>
            ))}
          </select>
        </label>
        <label>
          量化策略
          <select value={strategy} onChange={(e) => change(e.target.value as Strategy)}>
            {strategies.map((s) => (
              <option key={s} value={s}>
                {data.strategies[s].name}
              </option>
            ))}
          </select>
        </label>
        <label>
          回测区间
          <select name="days" defaultValue={0}>
            <option value={0}>全部可用日线</option>
            <option value={504}>近 504 个交易日</option>
            <option value={252}>近 252 个交易日</option>
            <option value={126}>近 126 个交易日</option>
          </select>
        </label>
        <label>
          单边成本（基点）
          <input required min="0" max="500" step="0.1" type="number" name="fee" defaultValue={10} />
        </label>
        <button className="btn primary" disabled={loading}>
          <FlaskConical size={16} />
          运行回测
        </button>
      </form>
      {loading ? (
        <Loading text="正在计算三种策略" />
      ) : error || !b || !a || !q ? (
        <ErrorNote>{error || q?.issue || '行情不可用'}</ErrorNote>
      ) : (
        <>
          {q.rules?.[strategy] && (
            <a href="#tuning" className="activeRule">
              本次回测使用个人规则 · {q.rules[strategy]?.summary}
            </a>
          )}
          <section className="panel box equity">
            <div className="sectionTitle">
              <h2>
                {q.name} · {info.name}
              </h2>
              <span className="muted">
                {b.start} — {b.end}　单边 {fee} bp
              </span>
            </div>
            <div className="metrics">
              <div>
                策略累计收益<strong className={tone(b.return_pct)}>{pct(b.return_pct)}</strong>
              </div>
              <div>
                买入持有收益<strong>{pct(b.benchmark_pct)}</strong>
              </div>
              <div>
                最大回撤<strong className={tone(b.drawdown_pct)}>{pct(b.drawdown_pct)}</strong>
              </div>
              <div>
                年化夏普比率<strong>{num(b.sharpe)}</strong>
              </div>
              <div>
                成交次数<strong>{b.trades}</strong>
              </div>
            </div>
            <div className="legend">
              <span className="mint">●　策略收益</span>
              <span style={{ color: '#779aff' }}>●　买入持有</span>
            </div>
            <EquityChart data={b.equity} />
          </section>
          <div className="compareGrid">
            {strategies.map((s) => {
              const item = q.analyses[s]!
              return (
                <button
                  className={'panel box rule ' + (strategy === s ? 'chosen' : '')}
                  key={s}
                  onClick={() => change(s)}
                >
                  <div className="sectionTitle">
                    <h2>
                      {data.strategies[s].name}
                      {q.rules?.[s] && <small className="mint">已微调</small>}
                    </h2>
                    <Signal analysis={item} />
                  </div>
                  <p>
                    {item.reason} {item.condition}
                  </p>
                  <div className="row">
                    累计收益 <b className={tone(item.backtest.return_pct)}>{pct(item.backtest.return_pct)}</b>
                  </div>
                </button>
              )
            })}
          </div>
          <section className="panel box method">
            <h2>
              <BookOpenText size={18} />
              回测说明
            </h2>
            <p>
              {q.rules?.[strategy] ? '以下为内置参数。' : ''}
              {info.description}
            </p>
            <a className="textbtn" href={info.reference} target="_blank" rel="noreferrer">
              {info.reference_title} <ExternalLink size={14} />
            </a>
            <p>
              以 {q.source} 的 {q.count} 条日线为基础，前 80 条用于预热。区间只改变净值统计起点，最长可用{' '}
              {q.count - 80}{' '}
              个交易日。持仓在多头和空仓之间切换，收盘信号于次日开盘模拟成交。买入持有基准在首个可成交日开盘买入，不计费用。按
              252 日、零无风险利率计算年化夏普，期末不强制平仓。
            </p>
            <p>
              每个基点为
              0.01%。未单独模拟税费、滑点、流动性、涨跌停和结算约束。场外基金按下次公布净值模拟，未计实际申赎规则。期货使用未复权主连价格，不含杠杆、保证金及换月成本。历史模拟不代表未来表现。
            </p>
          </section>
        </>
      )}
    </div>
  )
}

const modes = { preview: '当前预览', preopen: '盘前生成', catchup: '盘中补跑' }
const markets: Market[] = ['CN', 'US', 'CFFEX']
function exportReport(r: Report, strategy: Strategy, data: Dashboard) {
  const rows = r.entries.map((e) => {
    const a = e.analyses[strategy]
    return [
      e.name + ' ' + e.symbol,
      e.date,
      e.source,
      e.verification,
      e.rules?.[strategy]?.summary || '内置规则',
      e.issue ||
        [
          a?.signal === 'bullish' ? '偏多' : a?.signal === 'bearish' ? '偏弱' : '观望',
          a?.reason,
          a?.condition,
          '模拟累计收益 ' +
            pct(a?.backtest.return_pct ?? null) +
            '，基准 ' +
            pct(a?.backtest.benchmark_pct ?? null) +
            '，最大回撤 ' +
            pct(a?.backtest.drawdown_pct ?? null) +
            '（' +
            a?.backtest.start +
            ' 至 ' +
            a?.backtest.end +
            '，单边 10 bp）',
        ].join(' '),
      e.model
        ? '次日上涨评分 ' +
          e.model.score +
          ' / 100，方向准确率 ' +
          e.model.accuracy +
          '%，基准 ' +
          e.model.baseline +
          '%'
        : '',
    ].join('\n')
  })
  const content = [
    r.session + ' ' + marketNames[r.market] + ' ' + modes[r.mode] + ' · ' + data.strategies[strategy].name,
    '生成于 ' + r.created,
    '行情截至 ' + r.through,
    ...rows,
    '研究用途。基于日线，不含开盘后信息，模拟结果不能保证未来收益。',
  ].join('\n\n')
  const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a')
  a.download = 'QuantFlow-' + r.session + '-' + r.market + '-' + strategy + '.txt'
  a.href = url
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export function Briefing({ data, change, strategy }: Base) {
  const [reports, set] = useState<Reports>(),
    [market, pick] = useState<Market>('CN'),
    [saved, view] = useState(''),
    [error, fail] = useState('')
  useEffect(() => {
    let active = true
    api<Reports>('reports')
      .then((v) => {
        if (active) {
          set(v)
          fail('')
        }
      })
      .catch((e) => {
        if (active) fail(e.message)
      })
    return () => {
      active = false
    }
  }, [data.now])
  const clock = data.clocks[market],
    archive = reports?.history.filter((r) => r.market === market)
  const report =
    archive?.find((r) => r.created === saved) || reports?.preview.find((r) => r.market === market)
  return (
    <div className="page">
      <div className="pageHeading">
        <h1>盘前简报</h1>
        <p>服务运行期间，按交易所当地时间 09:25 更新自选行情并保存策略。下列时间均为北京时间。</p>
      </div>
      <div className="compareGrid">
        {markets.map((m) => {
          const c = data.clocks[m]
          return (
            <button
              key={m}
              className={'panel box marketCard ' + (market === m ? 'chosen' : '')}
              onClick={() => {
                pick(m)
                view('')
              }}
            >
              <div className="sectionTitle">
                <h2>
                  <CalendarClock size={18} className="mint" />
                  {marketNames[m]}
                </h2>
                <span>{states[c.state]}</span>
              </div>
              <div className="nextTime">
                {bj(c.next_prepare)} <small>准备</small>
              </div>
              <span>常规开盘　{bj(c.next_open)}</span>
            </button>
          )
        })}
      </div>
      {clock.calendar_note && <ErrorNote>{clock.calendar_note}</ErrorNote>}
      {error ? (
        <ErrorNote>{error}</ErrorNote>
      ) : !report ? (
        <Loading text="正在汇总自选策略" />
      ) : (
        <section className="panel box">
          <div className="sectionTitle reportTitle">
            <h2>
              <ScrollText className="mint" size={19} />
              {report.session} {marketNames[market]}
            </h2>
            <div className="buttons">
              <select aria-label="简报记录" value={saved} onChange={(e) => view(e.target.value)}>
                <option value="">当前预览</option>
                {archive?.map((r) => (
                  <option key={r.created} value={r.created}>
                    {r.session} · {modes[r.mode]}
                  </option>
                ))}
              </select>
              <StrategyPick data={data} value={strategy} change={change} />
              <button
                className="btn"
                disabled={!report.entries.length}
                onClick={() => exportReport(report, strategy, data)}
              >
                <Download size={15} />
                导出
              </button>
            </div>
          </div>
          <p className="note">
            {modes[report.mode]} · {bj(report.created)}　行情截至 {report.through}　{report.entries.length}{' '}
            个自选标的
          </p>
          {report.entries.map((e) => {
            const a = e.analyses[strategy]
            return (
              <div key={e.symbol} className="reportRow">
                <div className="row">
                  <Emblem asset={e} />
                  <div className="stockName">
                    <b>{e.name}</b>
                    <small>{shortCode(e)}</small>
                  </div>
                </div>
                {a ? (
                  <>
                    <Signal analysis={a} />
                    <div className="reportReason">
                      {e.rules?.[strategy] && (
                        <small className="mint">个人规则 · {e.rules[strategy]?.summary}</small>
                      )}
                      <p>{a.reason}</p>
                      <span>{a.condition}</span>
                      <small className="validation">
                        回测 {a.backtest.start} 起　策略 {pct(a.backtest.return_pct)}　持有{' '}
                        {pct(a.backtest.benchmark_pct)}　最大回撤 {pct(a.backtest.drawdown_pct)}
                      </small>
                    </div>
                  </>
                ) : (
                  <ErrorNote>{e.issue}</ErrorNote>
                )}
                <div className="reportModel" title={e.verification || ''}>
                  {e.model ? 'AI 评分 ' + e.model.score : '暂无评分'}
                  <small>
                    {e.source} · {e.date || '—'}
                  </small>
                </div>
              </div>
            )
          })}
          {!report.entries.length && <div className="empty">请先在行情看板中添加本市场的自选标的。</div>}
          <p className="note">
            <FileClock size={14} />{' '}
            {archive?.length ? '可从上方菜单查看已保存的记录。' : '尚无该市场的归档记录。'}回测按单边 10
            个基点模拟，历史结果不代表未来表现。当前预览随行情变动。服务错过盘前时段会在当日交易时段内补跑，归档中单独标明。基金以已公布净值为准。
          </p>
        </section>
      )}
    </div>
  )
}

export function Research({ data, tryIt }: { data: Dashboard; tryIt: (s: Strategy) => void }) {
  const [feed, set] = useState<{ papers?: Paper[]; error?: string; fetched?: string }>()
  useEffect(() => {
    api<NonNullable<typeof feed>>('papers')
      .then(set)
      .catch(() => set({ error: '研究动态加载失败' }))
  }, [])
  return (
    <div className="page">
      <div className="pageHeading">
        <h1>研究动态</h1>
        <p>查看策略依据和近期量化交易研究。新论文仅供阅读，不会自动更改策略。</p>
      </div>
      <div className="compareGrid">
        {strategies.map((s) => {
          const info = data.strategies[s]
          return (
            <section key={s} className="panel box rule">
              <h2>
                <CheckCircle2 className="mint" size={17} />
                {info.name}
              </h2>
              <p>{info.description}</p>
              <a href={info.reference} target="_blank" rel="noreferrer">
                {info.reference_title} ↗
              </a>
              <button className="textbtn" onClick={() => tryIt(s)}>
                回测此策略 <ArrowUpRight size={15} />
              </button>
            </section>
          )
        })}
      </div>
      <section className="panel box papers">
        <div className="sectionTitle">
          <h2>
            <Radio className="mint" size={18} />
            arXiv 交易与市场微观结构
          </h2>
          {feed?.fetched && (
            <small>
              <Clock3 size={14} />
              {bj(feed.fetched)} 获取
            </small>
          )}
        </div>
        <p className="note">按提交日期排序，每小时最多更新一次。预印本可能尚未经过同行评审。</p>
        {!feed ? (
          <Loading text="正在读取 arXiv" />
        ) : (
          <>
            {feed.error && <ErrorNote>{feed.error}</ErrorNote>}
            {feed.papers?.map((p) => (
              <a key={p.url} href={p.url} target="_blank" rel="noreferrer">
                <time>{p.published}</time>
                <div>
                  <b>{p.title}</b>
                  <small>{p.authors.join(' · ')}</small>
                </div>
                <ArrowUpRight size={17} />
              </a>
            ))}
          </>
        )}
      </section>
    </div>
  )
}
