export type Market = 'CN' | 'US' | 'CFFEX'
export type Kind = 'stock' | 'etf' | 'fund' | 'future' | 'index'
export type Strategy = 'trend' | 'breakout' | 'reversion'
export type Asset = { name: string; symbol: string; market: Market; kind: Kind }
export type Quote = Asset & {
  date: string | null
  close: number | null
  change: number | null
  change_pct: number | null
  issue: string
  fetched: string | null
  source: string | null
  verification: string | null
  url: string | null
  expected: string
  count: number
  spark: number[]
  rules?: Partial<
    Record<Strategy, { id: string; params: Record<string, number>; summary: string; date: string }>
  >
}
export type Clock = {
  state: 'closed' | 'open' | 'preopen' | 'break'
  market: Market
  timezone: string
  next_open: string
  next_prepare: string
  last_close_date: string
  calendar_note: string
}
export type StrategyInfo = { name: string; description: string; reference: string; reference_title: string }
export type Dashboard = {
  now: string
  syncing: boolean
  clocks: Record<Market, Clock>
  indices: Quote[]
  watch: Quote[]
  strategies: Record<Strategy, StrategyInfo>
  catalog: Asset[]
}
export type Bar = { date: string; open: number; high: number; low: number; close: number; volume: number }
export type Model = {
  score: number
  accuracy: number
  baseline: number
  samples: number
  test_size: number
  test_start: string
  test_end: string
  factors: Record<string, number>
}
export type Equity = { date: string; value: number; benchmark: number }
export type Analysis = {
  reason: string
  condition: string
  signal: 'bullish' | 'neutral' | 'bearish'
  indicators: Record<string, number>
  backtest: {
    return_pct: number
    benchmark_pct: number
    drawdown_pct: number
    sharpe: number | null
    trades: number
    start: string
    end: string
    equity: Equity[]
  }
}
export type Summary = Omit<Quote, 'spark'> & {
  model: Model | null
  analyses: Partial<Record<Strategy, Analysis>>
}
export type Detail = Summary & { bars: Bar[]; spark: number[] }
export type Report = {
  created: string
  mode: 'preview' | 'preopen' | 'catchup'
  market: Market
  session: string
  through: string
  entries: Summary[]
  calendar_note: string
}
export type Reports = { preview: Report[]; history: Report[] }
export type Paper = { title: string; authors: string[]; url: string; published: string }
export const marketNames = { CN: 'A 股', US: '美股', CFFEX: '股指期货' }
export const kindNames = { stock: '股票', etf: 'ETF', fund: '场外基金', future: '股指期货', index: '指数' }
export const states = { closed: '休市', open: '交易中', break: '午间休市', preopen: '盘前准备' }
export const strategies: Strategy[] = ['trend', 'breakout', 'reversion']
export const priceDigits = (a: Asset) =>
  a.kind === 'fund' ? 4 : a.kind === 'etf' && a.market === 'CN' ? 3 : 2
export const num = (n: number | null, digits = 2) =>
  n == null
    ? '—'
    : n.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
export const signed = (n: number | null, digits = 2) =>
  n == null ? '—' : (n > 0 ? '+' : '') + num(n, digits)
export const pct = (n: number | null, digits = 2) => (n == null ? '—' : signed(n, digits) + '%')
export const tone = (n: number | null) => (n == null || n === 0 ? 'muted' : n > 0 ? 'up' : 'down')
export const shortCode = (a: Asset) => a.symbol.replace(/\.(SS|SZ)$/, '')
export const bj = (iso: string | null, timeOnly = false) => {
  if (!iso) return '—'
  const d = new Date(new Date(iso).getTime() + 8 * 3600000).toISOString()
  return timeOnly ? d.slice(11, 19) : d.slice(5, 16).replace('-', '/').replace('T', ' ')
}
export const cnDate = (date: Date) =>
  new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'long',
    day: 'numeric',
    weekday: 'short',
  }).format(date)
export const api = async <T>(url: string, method = 'GET', body?: unknown): Promise<T> => {
  const res = await fetch('/api/' + url, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    const data = await res.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请稍后重试')
  }
  return res.json()
}
