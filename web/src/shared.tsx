import { useEffect, useId, useRef, type ReactNode } from 'react'
import { siApple, siNvidia, siTesla, siGoogle, siMeta, siAmd } from 'simple-icons'
import {
  ArrowDownRight,
  ArrowUpRight,
  ChartNoAxesCombined,
  CircleAlert,
  Landmark,
  Layers3,
  LoaderCircle,
  Minus,
  X,
} from 'lucide-react'
import { Analysis, Asset, Quote, shortCode } from './types'

const icons: Record<string, { path: string }> = {
  AAPL: siApple,
  NVDA: siNvidia,
  TSLA: siTesla,
  GOOGL: siGoogle,
  META: siMeta,
  AMD: siAmd,
}
const brands: Record<string, string> = {
  AAPL: '#edeff3',
  NVDA: '#83bd16',
  TSLA: '#ed3a4a',
  GOOGL: '#4285f4',
  META: '#217bff',
  AMD: '#d04d40',
  '600519.SS': '#db4348',
  '300750.SZ': '#1a61bd',
  '110022': '#c87b2c',
  QQQ: '#6042c9',
  '510300.SS': '#306bd4',
  IF0: '#1d8a86',
  IC0: '#8861cb',
  IH0: '#296c97',
  IM0: '#925c11',
}
export function Emblem({ asset: a }: { asset: Asset }) {
  const s = a.symbol,
    logo = icons[s]
  return (
    <span
      className="emblem"
      style={{ background: brands[s] || '#394862', color: s === 'AAPL' ? '#10151e' : 'white' }}
    >
      {logo ? (
        <svg width={s === 'NVDA' ? 23 : 18} viewBox="0 0 24 24" fill="currentColor">
          <path d={logo.path} />
        </svg>
      ) : s === '600519.SS' ? (
        <b className="maotai">茅</b>
      ) : s === '300750.SZ' ? (
        <b className="catl">CATL</b>
      ) : a.kind === 'future' ? (
        <ChartNoAxesCombined size={18} />
      ) : a.kind === 'etf' ? (
        <Layers3 size={17} />
      ) : a.kind === 'fund' ? (
        <Landmark size={17} />
      ) : (
        shortCode(a).slice(0, 2)
      )}
    </span>
  )
}

export function Spark({ q }: { q: Quote }) {
  const id = 'spark' + useId().replaceAll(':', '')
  const series = q.spark
  if (!series.length) return null
  const lo = Math.min(...series),
    hi = Math.max(...series)
  const path = series
    .map(
      (v, i) =>
        (i ? 'L' : 'M') +
        ((i * 128) / (series.length - 1)).toFixed(2) +
        ' ' +
        (48 - ((v - lo) / (hi - lo || 1)) * 42).toFixed(2),
    )
    .join('')
  return (
    <svg className="spark" viewBox="0 0 128 58" preserveAspectRatio="none" aria-label="近 45 个交易日走势">
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="currentColor" stopOpacity=".27" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={path + 'L128 58H0Z'} fill={'url(#' + id + ')'} />
      <path
        d={path}
        stroke="currentColor"
        strokeWidth="1.65"
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
        fill="none"
      />
    </svg>
  )
}

export function Dialog({
  title,
  children,
  close,
  wide = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = ref.current!
    node.showModal()
    return () => node.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className={wide ? 'wide' : ''}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
      aria-label={title}
    >
      <div className="dialog-inner">
        <div className="sectionTitle">
          <h2>{title}</h2>
          <button aria-label="关闭" className="icon" onClick={close}>
            <X size={19} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function Loading({ text = '正在加载行情' }: { text?: string }) {
  return (
    <div className="empty">
      <LoaderCircle className="spin" size={21} />
      {text}
    </div>
  )
}
export function ErrorNote({ children }: { children: ReactNode }) {
  return (
    <div className="errorNote">
      <CircleAlert size={16} />
      <span>{children}</span>
    </div>
  )
}
export function Signal({ analysis: a }: { analysis: Analysis }) {
  const up = a.signal === 'bullish',
    dn = a.signal === 'bearish'
  const Icon = up ? ArrowUpRight : dn ? ArrowDownRight : Minus
  return (
    <span className={'signal ' + (up ? 'up' : dn ? 'down' : 'flat')}>
      <Icon size={15} />
      {up ? '偏多' : dn ? '偏弱' : '观望'}
    </span>
  )
}
