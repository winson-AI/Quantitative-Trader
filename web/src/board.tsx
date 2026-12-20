import { useState } from 'react'
import {
  Activity,
  ArrowUpRight,
  BellRing,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  ExternalLink,
  PencilLine,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import {
  api,
  Asset,
  bj,
  cnDate,
  Dashboard,
  Detail,
  Kind,
  kindNames,
  marketNames,
  Model,
  num,
  pct,
  priceDigits,
  shortCode,
  signed,
  states,
  Strategy,
  strategies,
  tone,
} from './types'
import { Emblem, ErrorNote, Signal, Spark } from './shared'

export function Overview({
  data,
  select,
  openReports,
  refresh,
  busy,
}: {
  data: Dashboard
  select: (symbol: string) => void
  openReports: () => void
  refresh: () => void
  busy: boolean
}) {
  const { CN, US } = data.clocks
  return (
    <>
      <div className="overviewBar">
        <div className="overviewTitle">
          <h1>市场概览</h1>
          <span>{cnDate(new Date(data.now))}</span>
        </div>
        <div className="next">
          <button onClick={openReports} title="查看盘前任务和简报（北京时间）">
            <BellRing size={15} />
            <span className="nextTitle">下次盘前准备</span>
            <span>
              A 股 <b>{bj(CN.next_prepare)}</b>
            </span>
            <i />
            <span>
              美股 <b>{bj(US.next_prepare)}</b>
            </span>
            <ChevronRight size={14} />
          </button>
          <button className="btn refresh" disabled={busy} onClick={refresh} title="联网更新并校验行情">
            <RefreshCw size={15} className={busy ? 'spin' : ''} />
            <span>{busy ? '同步中' : '刷新行情'}</span>
          </button>
        </div>
      </div>
      <div className="indices">
        {data.indices.map((q) => (
          <button
            className="panel index"
            key={q.symbol}
            onClick={() => select(q.symbol)}
            title={q.issue || [q.date, q.source, q.verification].join(' · ')}
          >
            <div className="indexName">
              <span className={'flag ' + q.market}>{q.market === 'CN' ? '★' : ''}</span>
              {q.name}
              <span className="marketState">{q.issue ? '待核验' : states[data.clocks[q.market].state]}</span>
            </div>
            <strong>{num(q.close)}</strong>
            <div className={'indexBottom ' + tone(q.change)}>
              <span>{signed(q.change)}</span>
              <span>{pct(q.change_pct)}</span>
              <Spark q={q} />
            </div>
          </button>
        ))}
      </div>
    </>
  )
}

export function Watchlist({
  data,
  symbol,
  select,
  add,
  remove,
}: {
  data: Dashboard
  symbol: string
  select: (symbol: string) => void
  add: () => void
  remove: (a: Asset) => void
}) {
  const [filter, setFilter] = useState('全部'),
    [manage, setManage] = useState(false)
  const available = data.watch.filter(
    (a) =>
      filter === '全部' ||
      (filter === 'A股' && a.kind === 'stock' && a.market === 'CN') ||
      (filter === '美股' && a.market === 'US' && a.kind === 'stock') ||
      (filter === '基金' && ['etf', 'fund'].includes(a.kind)) ||
      (filter === '期货' && a.kind === 'future'),
  )
  return (
    <aside className="panel watchlist">
      <div className="sectionTitle">
        <h2>
          我的自选 <small>{data.watch.length}</small>
        </h2>
        <div className="buttons">
          <button
            className={'icon ' + (manage ? 'enabled' : '')}
            aria-label="管理自选"
            title="管理自选"
            onClick={() => setManage(!manage)}
          >
            {manage ? <Check /> : <PencilLine />}
          </button>
          <button
            className="icon plus"
            aria-label="添加自选"
            title="添加自选"
            onClick={() => {
              setFilter('全部')
              setManage(false)
              add()
            }}
          >
            <Plus />
          </button>
        </div>
      </div>
      <div className="filters">
        {['全部', 'A股', '美股', '基金', '期货'].map((f) => (
          <button key={f} className={filter === f ? 'active' : ''} onClick={() => setFilter(f)}>
            {f}
          </button>
        ))}
      </div>
      <div className="watchRows">
        {available.map((q) => (
          <button
            key={q.symbol}
            className={'watchItem ' + (!manage && q.symbol === symbol ? 'selected' : '')}
            onClick={() => (manage ? remove(q) : select(q.symbol))}
          >
            <Emblem asset={q} />
            <span className="stockName">
              <b>{q.name}</b>
              <small>
                {shortCode(q)}
                {q.issue && <CircleAlert size={12} className="warn" />}
              </small>
            </span>
            <span className="rowPrice">{num(q.close, priceDigits(q))}</span>
            {manage ? (
              <Trash2 size={16} className="danger" />
            ) : (
              <span className={'dayMove ' + tone(q.change)}>{pct(q.change_pct)}</span>
            )}
          </button>
        ))}
        {!available.length && (
          <button className="empty" onClick={add}>
            <Plus size={20} />
            添加自选标的
          </button>
        )}
      </div>
    </aside>
  )
}

export function AddWatch({ data, added }: { data: Dashboard; added: (a: Asset) => void }) {
  const [term, search] = useState(''),
    [kind, setKind] = useState<Kind>('stock'),
    [error, setError] = useState(''),
    [pending, setPending] = useState('')
  const query = term.trim().toUpperCase()
  const matches = data.catalog.filter(
    (a) => (a.name.toUpperCase().includes(query) || a.symbol.includes(query)) && (query || a.kind === kind),
  )
  const add = async (symbol: string, kind: Kind) => {
    setError('')
    setPending(symbol)
    try {
      added(await api<Asset>('watch', 'POST', { symbol, kind }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setPending('')
    }
  }
  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (!query || pending) return
          // A valid ticker can also be the prefix of another name (MS and MSFT).
          // Six-digit fund and A-share codes can overlap, so respect the chosen type.
          const named = matches.find((a) => a.name.toUpperCase() === query)
          if (named) void add(named.symbol, named.kind)
          else if (/^[A-Z0-9.-]+$/.test(query)) void add(query, kind)
          else setError('请选择匹配的标的，或输入完整代码')
        }}
      >
        <div className="searchBox">
          <Search size={17} />
          <input
            autoFocus
            value={term}
            onChange={(e) => {
              search(e.target.value)
              setError('')
            }}
            placeholder="搜索名称或输入代码，如 600036、SPY"
            maxLength={24}
          />
          {term && (
            <button type="button" className="icon" onClick={() => search('')}>
              <X />
            </button>
          )}
        </div>
        <div className="formline">
          <select value={kind} onChange={(e) => setKind(e.target.value as Kind)} aria-label="资产类型">
            {(['stock', 'etf', 'fund', 'future'] as Kind[]).map((k) => (
              <option key={k} value={k}>
                {kindNames[k]}
              </option>
            ))}
          </select>
          <button className="btn primary" type="submit" disabled={!query || !!pending}>
            {pending ? '正在联网核验' : '验证并添加'}
          </button>
        </div>
      </form>
      {error && <ErrorNote>{error}</ErrorNote>}
      <p className="note">
        预设列表外的标的可选择类型后输入完整代码。支持沪深股票、美国股票、ETF、非货币场外基金和四种中金所股指期货主连。
      </p>
      <div className="catalog">
        {matches.map((a) => {
          const exists = data.watch.some((x) => x.symbol === a.symbol)
          return (
            <button key={a.symbol} disabled={exists || !!pending} onClick={() => add(a.symbol, a.kind)}>
              <Emblem asset={a} />
              <span className="stockName">
                <b>{a.name}</b>
                <small>
                  {shortCode(a)} · {marketNames[a.market]} · {kindNames[a.kind]}
                </small>
              </span>
              {exists ? '已添加' : pending === a.symbol ? '校验中…' : <Plus size={16} />}
            </button>
          )
        })}
      </div>
    </>
  )
}

export function StrategyPick({
  data,
  value,
  change,
}: {
  data: Dashboard
  value: Strategy
  change: (s: Strategy) => void
}) {
  return (
    <label className="pick">
      <select aria-label="策略" value={value} onChange={(e) => change(e.target.value as Strategy)}>
        {strategies.map((s) => (
          <option key={s} value={s}>
            {data.strategies[s].name}
          </option>
        ))}
      </select>
      <ChevronDown size={14} />
    </label>
  )
}

const summary = (m: Model) => (m.score >= 55 ? '偏强' : m.score <= 45 ? '偏弱' : '中性')
const compare = (m: Model) =>
  m.accuracy > m.baseline ? '高于' : m.accuracy === m.baseline ? '持平于' : '低于'
export function Insights({
  data,
  q,
  strategy,
  change,
  backtest,
  tune,
  ai,
}: {
  data: Dashboard
  q: Detail
  strategy: Strategy
  change: (s: Strategy) => void
  backtest: () => void
  tune: () => void
  ai: () => void
}) {
  const a = q.analyses[strategy],
    m = q.model
  if (q.issue || !a)
    return (
      <section className="panel box">
        <ErrorNote>信号已暂停。{q.issue}</ErrorNote>
      </section>
    )
  return (
    <div className="insights">
      <section className="panel insight">
        <div className="sectionTitle">
          <h2>
            <Activity className="mint" size={19} />
            策略信号
          </h2>
          <StrategyPick data={data} value={strategy} change={change} />
        </div>
        <div className="headline">
          <Signal analysis={a} />
          <strong>
            {a.signal === 'bullish'
              ? '模型目标为多头'
              : a.signal === 'bearish'
                ? '模型空仓，等待企稳'
                : '模型空仓，等待确认'}
          </strong>
        </div>
        <p>{a.reason}</p>
        <div className="tuneLinks">
          <button className="textbtn" onClick={backtest}>
            策略回测 <ArrowUpRight size={15} />
          </button>
          <button className="textbtn" title={q.rules?.[strategy]?.summary} onClick={tune}>
            {q.rules?.[strategy] ? '个人规则已启用' : '微调策略'} <ArrowUpRight size={15} />
          </button>
        </div>
      </section>
      <section className="panel insight model">
        <div className="sectionTitle">
          <h2>
            <Sparkles className="purple" size={18} />
            AI 研判
          </h2>
          <span className="modelTag">本地模型</span>
        </div>
        {m ? (
          <>
            <div className="headline">
              <strong>{summary(m)}</strong>
              <span>次日上涨评分</span>
              <b className="purple">
                {num(m.score, 1)}
                <small> / 100</small>
              </b>
            </div>
            <p>
              近 {m.test_size} 日方向准确率 {m.accuracy}%，{compare(m)}基准的 {m.baseline}%。
              {m.accuracy <= m.baseline ? '暂未显示预测优势。' : '样本较少，仍需持续跟踪。'}
            </p>
            <button className="textbtn purple" onClick={ai}>
              查看分析 <ArrowUpRight size={15} />
            </button>
          </>
        ) : (
          <p>本地模型需要至少 181 条已收盘日线。</p>
        )}
      </section>
    </div>
  )
}

export function ModelPanel({ q }: { q: Detail }) {
  const m = q.model
  const [topic, setTopic] = useState(0)
  if (!m) return <ErrorNote>{q.issue || '本地模型需要至少 181 条已收盘日线。'}</ErrorNote>
  const factors = Object.entries(m.factors).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
  return (
    <>
      <div className="modelSummary">
        <div>
          <span>
            {q.name} · {q.date}
          </span>
          <h3>次日方向{summary(m)}</h3>
        </div>
        <b>
          {m.score}
          <small> / 100</small>
        </b>
      </div>
      <div className="filters dialogTabs">
        {['驱动因素', '样本外检验', '风险提示'].map((t, i) => (
          <button key={i} className={i === topic ? 'active' : ''} onClick={() => setTopic(i)}>
            {t}
          </button>
        ))}
      </div>
      {topic === 0 ? (
        <>
          <p>
            对本次评分影响最大的因素是{factors[0][0]}
            。柱长表示其对上涨对数几率的相对贡献，向右为正，向左为负。
          </p>
          {factors.map(([name, v]) => (
            <div key={name} className="factor">
              <span>{name}</span>
              <div>
                <i
                  className={tone(v)}
                  style={{
                    width: (Math.abs(v) / (Math.abs(factors[0][1]) || 1)) * 49 + '%',
                    left: v >= 0 ? '50%' : 'auto',
                    right: v >= 0 ? 'auto' : '50%',
                  }}
                />
              </div>
              <b>{signed(v, 3)}</b>
            </div>
          ))}
        </>
      ) : topic === 1 ? (
        <>
          <p>
            {m.test_start} 至 {m.test_end} 的 {m.test_size} 个留出样本，方向准确率{compare(m)}基准。
            {m.accuracy <= m.baseline ? '本次检验未显示预测优势。' : '这段时间的优势可能不稳定。'}
          </p>
          <div className="facts">
            <div>
              模型准确率<b>{m.accuracy}%</b>
            </div>
            <div>
              多数类基准<b>{m.baseline}%</b>
            </div>
          </div>
          <p>
            用较早的 {m.samples - m.test_size} 个样本训练，按时间顺序留出最后 {m.test_size}{' '}
            个样本做一次检验。基准始终预测训练集更常见的方向。
          </p>
        </>
      ) : (
        <>
          <p>
            模型只使用历史价格，无法预知公告、政策或隔夜跳空。方向正确也可能因亏损幅度或交易成本而损失本金。
          </p>
          <p>
            最近 20 日年化波动率为 {num(q.analyses.trend?.indicators.volatility ?? null, 1)}%。
            {q.kind === 'future'
              ? '主连换月跳空和杠杆风险需要单独评估。'
              : q.kind === 'fund'
                ? '场外基金净值的公布和申赎确认存在时滞。'
                : '留意成交量变化和下一交易日的开盘缺口。'}
          </p>
        </>
      )}
      <p className="note">
        本地逻辑回归使用 {m.samples} 个已知结果重新训练，判断下一收盘价是否高于本次收盘。分数未经概率校准，45
        至 55 之间标为中性，仅供研究。
      </p>
    </>
  )
}

export function SourcePanel({ q }: { q: Detail }) {
  return (
    <>
      {q.issue && <ErrorNote>{q.issue}</ErrorNote>}
      <dl>
        {[
          ['标的', q.name + ' · ' + q.symbol],
          ['数据来源', q.source],
          ['最新已收盘日', q.expected],
          ['行情日期', q.date],
          ['日线数量', q.count],
          ['最近成功获取（北京）', bj(q.fetched)],
          ['缓存校验', q.verification],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v || '—'}</dd>
          </div>
        ))}
      </dl>
      <p className="note">
        {q.kind === 'future'
          ? '股指期货使用主力连续序列，未经换月调整。行情和复核报价均来自新浪。'
          : q.kind === 'fund'
            ? '按公布的单位净值和分红信息调整历史序列。场外基金无盘中成交价。'
            : '股票和 ETF 使用复权历史序列，以最近纳入的实际收盘价为基准。'}{' '}
        日线按市场日历截断，进行日期、价格区间及成交量校验。第二报价可用时核对同日价格。
      </p>
      {q.url && (
        <a className="textbtn" href={q.url} target="_blank" rel="noreferrer">
          在 {q.source} 查看原始行情 <ExternalLink size={14} />
        </a>
      )}
    </>
  )
}
