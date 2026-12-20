import { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  BookOpen,
  CalendarClock,
  CheckCircle2,
  Clock3,
  FlaskConical,
  LayoutDashboard,
  Radio,
  Settings2,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react'
import { api, Asset, bj, Dashboard, Detail, Strategy } from './types'
import { AddWatch, Insights, ModelPanel, Overview, SourcePanel, Watchlist } from './board'
import { PricePanel } from './charts'
import { Dialog, ErrorNote, Loading } from './shared'
import { Backtest, Briefing, Research } from './pages'
import { Tuning } from './tuning'
import { Sentinel } from './sentinel'
import './style.css'
import './tuning.css'
import './sentinel.css'

const nav = [
  ['board', '行情看板', LayoutDashboard],
  ['sentinel', '期货哨兵', Radio],
  ['backtest', '策略回测', FlaskConical],
  ['tuning', '策略微调', SlidersHorizontal],
  ['reports', '盘前简报', CalendarClock],
  ['research', '研究动态', BookOpen],
] as const
type Page = (typeof nav)[number][0]
type Modal = 'settings' | 'add' | 'ai' | 'source' | 'remove' | ''
const readPage = () => nav.find((n) => n[0] === location.hash.slice(1))?.[0] || 'board'

function Clock() {
  const [now, tick] = useState(new Date())
  useEffect(() => {
    const timer = window.setInterval(() => tick(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])
  return (
    <span className="clock">
      <Clock3 size={15} />
      北京时间 <b>{bj(now.toISOString(), true)}</b>
    </span>
  )
}

function App() {
  const [page, setPage] = useState<Page>(readPage),
    [modal, show] = useState<Modal>(''),
    [remove, setRemove] = useState<Asset>()
  const [data, setData] = useState<Dashboard>(),
    [q, setDetail] = useState<Detail>(),
    [offline, setOffline] = useState(false)
  const [selected, select] = useState(localStorage.getItem('symbol') || '')
  const [strategy, change] = useState<Strategy>('trend'),
    [reverse, swap] = useState(localStorage.getItem('reverse') === 'true')
  const [refreshing, pending] = useState(false),
    [toast, say] = useState(''),
    [error, fail] = useState('')
  const request = useRef(0)
  const navigate = (p: Page) => {
    location.hash = p
    setPage(p)
    window.scrollTo(0, 0)
  }
  const load = useCallback(async (manual = false) => {
    const ticket = ++request.current
    if (manual) pending(true)
    try {
      const next = await api<Dashboard>(manual ? 'refresh' : 'dashboard', manual ? 'POST' : 'GET')
      if (ticket !== request.current) return
      setData(next)
      setOffline(false)
      if (manual) {
        const problems = [...next.watch, ...next.indices].filter((a) => a.issue).length
        say(problems ? problems + ' 个标的需核验，请检查数据来源' : '行情已联网更新，校验通过')
      }
    } catch (e) {
      if (manual) say((e as Error).message)
      else setOffline(true)
    } finally {
      if (manual) pending(false)
    }
  }, [])
  useEffect(() => {
    if (refreshing) return
    if (!data && !offline) {
      void load()
      return
    }
    const timer = setInterval(() => void load(), offline ? 5000 : data?.syncing ? 1500 : 20000)
    return () => clearInterval(timer)
  }, [load, data, refreshing, offline])
  useEffect(() => {
    const onHash = () => {
      setPage(readPage())
      show('')
    }
    const onOnline = () => void load()
    window.addEventListener('hashchange', onHash)
    window.addEventListener('online', onOnline)
    return () => {
      window.removeEventListener('hashchange', onHash)
      window.removeEventListener('online', onOnline)
    }
  }, [load])
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => say(''), 3200)
      return () => clearTimeout(t)
    }
  }, [toast])
  const current =
    data &&
    ([...data.watch, ...data.indices].find((a) => a.symbol === selected) || data.watch[0] || data.indices[0])
  const symbol = current?.symbol || ''
  const rulesKey = JSON.stringify(current?.rules)
  useEffect(() => {
    if (!symbol || offline) return
    let active = true
    localStorage.setItem('symbol', symbol)
    fail('')
    api<Detail>('detail/' + encodeURIComponent(symbol))
      .then((d) => {
        if (active) setDetail(d)
      })
      .catch(() => {
        if (active) fail('行情详情暂时不可用，请刷新重试')
      })
    return () => {
      active = false
    }
  }, [symbol, current?.fetched, current?.issue, data?.syncing, offline, rulesKey])
  const close = () => show('')
  const added = async (a: Asset) => {
    close()
    await load()
    select(a.symbol)
    say('已添加 ' + a.name)
  }
  const removeAsset = async () => {
    if (!remove) return
    close()
    try {
      await api('watch/' + encodeURIComponent(remove.symbol), 'DELETE')
      await load()
      say('已移除 ' + remove.name)
    } catch {
      say('操作失败，请重试')
    }
  }
  if (!data || !current)
    return (
      <div className="startup">
        <img src="/mark.svg" width="46" />
        {offline ? (
          <button className="btn" onClick={() => void load()}>
            本机服务未连接，点击重试
          </button>
        ) : (
          <Loading text="正在连接本地研究台" />
        )}
      </div>
    )
  const detail =
    !offline &&
    q?.symbol === symbol &&
    q.issue === current.issue &&
    q.fetched === current.fetched &&
    JSON.stringify(q.rules) === rulesKey
      ? q
      : undefined
  const base = { data, strategy, change }
  return (
    <div className={reverse ? 'reverse' : ''}>
      <header>
        <div className="shell head">
          <a href="#board" className="brand">
            <img src="/mark.svg" width="35" />
            QuantFlow
          </a>
          <nav>
            {nav.map(([key, label, Icon]) => (
              <a key={key} href={'#' + key} className={page === key ? 'active' : ''}>
                <Icon size={17} />
                {label}
              </a>
            ))}
          </nav>
          <div className="headActions">
            <Clock />
            <button className="icon" aria-label="设置" onClick={() => show('settings')}>
              <Settings2 size={19} />
            </button>
            {page !== 'sentinel' && (
              <button
                className="aiButton"
                title={'解读 ' + current.name}
                disabled={offline}
                onClick={() => show('ai')}
              >
                <Sparkles size={16} />
                AI 分析
              </button>
            )}
          </div>
        </div>
      </header>
      <main className="shell">
        {offline ? (
          <ErrorNote>
            与本地服务的连接已中断，盘前任务状态未知。
            <button className="textbtn" onClick={() => void load()}>
              重新连接
            </button>
          </ErrorNote>
        ) : (
          <>
            {page === 'board' && (
              <>
                <Overview
                  data={data}
                  select={select}
                  openReports={() => navigate('reports')}
                  refresh={() => void load(true)}
                  busy={refreshing || data.syncing}
                />
                <div className="workspace">
                  <Watchlist
                    data={data}
                    symbol={symbol}
                    select={select}
                    add={() => show('add')}
                    remove={(a) => {
                      setRemove(a)
                      show('remove')
                    }}
                  />
                  <div className="focus">
                    {error ? (
                      <ErrorNote>{error}</ErrorNote>
                    ) : detail ? (
                      <>
                        <PricePanel
                          q={detail}
                          clock={data.clocks[current.market]}
                          reverse={reverse}
                          source={() => show('source')}
                        />
                        <Insights
                          {...base}
                          q={detail}
                          backtest={() => navigate('backtest')}
                          tune={() => navigate('tuning')}
                          ai={() => show('ai')}
                        />
                      </>
                    ) : (
                      <div className="panel waiting">
                        <Loading />
                      </div>
                    )}
                  </div>
                </div>
              </>
            )}
            {page === 'sentinel' && <Sentinel />}
            {page === 'backtest' && <Backtest {...base} symbol={symbol} select={select} />}
            {page === 'tuning' && (
              <Tuning
                {...base}
                key={symbol + strategy}
                symbol={symbol}
                select={select}
                refresh={() => load()}
              />
            )}
            {page === 'reports' && <Briefing {...base} />}
            {page === 'research' && (
              <Research
                data={data}
                tryIt={(s) => {
                  change(s)
                  navigate('backtest')
                }}
              />
            )}
          </>
        )}
        <footer>
          <span>
            <i className={offline ? 'off' : ''} />
            {offline ? '已断开' : data.syncing ? '同步中' : '本地服务运行中'}
          </span>
          <span>仅供量化研究 · 日线行情可能延迟 · 历史表现不代表未来收益</span>
        </footer>
      </main>
      {modal === 'settings' && (
        <Dialog title="研究台设置" close={close}>
          <h3>涨跌配色</h3>
          <div className="colorPick">
            {[false, true].map((v) => (
              <button
                className={'btn ' + (v === reverse ? 'chosen' : '')}
                key={String(v)}
                onClick={() => {
                  swap(v)
                  localStorage.setItem('reverse', String(v))
                }}
              >
                {v === reverse && <CheckCircle2 size={16} />} {v ? '红涨绿跌' : '绿涨红跌'}
              </button>
            ))}
          </div>
          <h3>盘前自动准备</h3>
          <p>
            后端运行时，开盘前 5
            分钟联网检查自选标的并归档简报。关闭网页不影响任务。电脑关机、休眠或服务停止期间无法运行。
          </p>
          <dl>
            <div>
              <dt>A 股与股指期货</dt>
              <dd>北京时间 09:25</dd>
            </div>
            <div>
              <dt>美股常规盘</dt>
              <dd>纽约时间 09:25</dd>
            </div>
          </dl>
          <p className="note">
            美股时钟自动处理夏令时。行情与简报保存在本机，AI
            模型在本地运行。此工具不连接券商账户，不会自动下单。
          </p>
        </Dialog>
      )}
      {modal === 'add' && (
        <Dialog title="添加自选" close={close}>
          <AddWatch data={data} added={added} />
        </Dialog>
      )}
      {modal === 'ai' && (
        <Dialog title="AI 分析 · 本地模型" close={close}>
          {detail ? <ModelPanel q={detail} /> : <Loading />}
        </Dialog>
      )}
      {modal === 'source' && (
        <Dialog title="行情数据校验" close={close}>
          {detail ? <SourcePanel q={detail} /> : <Loading />}
        </Dialog>
      )}
      {modal === 'remove' && (
        <Dialog title="移除自选" close={close}>
          <p>将 {remove?.name} 从自选列表中移除？已归档的简报会保留。</p>
          <div className="buttons">
            <button className="btn" onClick={close}>
              取消
            </button>
            <button className="btn danger" onClick={removeAsset}>
              确认移除
            </button>
          </div>
        </Dialog>
      )}
      {toast && (
        <div role="status" className="toast">
          {toast}
        </div>
      )}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
