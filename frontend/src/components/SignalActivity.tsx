import React, { useEffect, useState, type ReactNode } from 'react'
import { TrendingUp, TrendingDown, CheckCircle, XCircle, Clock, Zap } from 'lucide-react'
import signalService, { IntradaySignal } from '@/services/signalService'

export default function SignalActivity() {
  const [pending, setPending] = useState<IntradaySignal[]>([])
  const [resolved, setResolved] = useState<IntradaySignal[]>([])
  const [loading, setLoading] = useState(true)

  const load = async () => {
    try {
      const data = await signalService.getActivity(20)
      setPending(data.pending)
      setResolved(data.resolved)
    } catch {}
    setLoading(false)
  }

  useEffect(() => {
    load()
    const id = setInterval(load, 20000)
    return () => clearInterval(id)
  }, [])

  const all = [...pending, ...resolved]

  if (loading && all.length === 0) {
    return (
      <div className="bg-[var(--panel)] rounded-xl border border-[var(--border)] p-3 sm:p-5">
        <div className="h-32 flex items-center justify-center text-[var(--faint)] text-sm">Loading activity...</div>
      </div>
    )
  }

  // The API also puts still-open signals that are not in the live list here.
  const tpCount = resolved.filter((s) => s.outcome === 'TP_HIT').length
  const slCount = resolved.filter((s) => s.outcome === 'SL_HIT').length
  const activeCount = all.filter((s) => s.outcome === 'PENDING').length

  return (
    <div className="bg-[var(--panel)] rounded-xl border border-[var(--border)] p-3 sm:p-5">
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Zap size={18} className="text-gold" />
          <h2 className="text-lg font-semibold text-[var(--text)]">Signal Activity</h2>
        </div>
        <div className="flex items-center gap-3 text-xs text-[var(--dim)]">
          <span className="flex items-center gap-1"><Clock size={11} /> Live</span>
        </div>
      </div>

      {/* Mini stats bar */}
      <div className="grid grid-cols-3 gap-1.5 sm:gap-2 mb-3 sm:mb-4">
        <div className="bg-[var(--raised)] rounded-lg px-3 py-2 text-center border border-[var(--border)]">
          <div className="text-lg font-bold text-gold">{activeCount}</div>
          <div className="text-[10px] text-[var(--dim)]">Active</div>
        </div>
        <div className="bg-[var(--raised)] rounded-lg px-3 py-2 text-center border border-[var(--border)]">
          <div className="text-lg font-bold text-emerald-400">{tpCount}</div>
          <div className="text-[10px] text-[var(--dim)]">TP Hit</div>
        </div>
        <div className="bg-[var(--raised)] rounded-lg px-3 py-2 text-center border border-[var(--border)]">
          <div className="text-lg font-bold text-rose-400">{slCount}</div>
          <div className="text-[10px] text-[var(--dim)]">SL Hit</div>
        </div>
      </div>

      {/* Activity feed */}
      <div className="space-y-1.5 max-h-[400px] overflow-y-auto pr-1 scrollbar-thin">
        {all.length === 0 && (
          <div className="text-center py-6 text-[var(--faint)] text-sm">
            No signal activity yet — signals generate every 6s in the background.
          </div>
        )}
        {all.slice(0, 30).map((sig) => (
          <SignalRow key={`${sig.id ?? sig.symbol}-${sig.outcome}`} signal={sig} />
        ))}
      </div>
    </div>
  )
}

function formatTime(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  return d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: true })
}

function SignalRow({ signal }: { signal: IntradaySignal }) {
  const isBuy = signal.signal === 'BUY'
  const Icon = isBuy ? TrendingUp : TrendingDown
  const iconColor = isBuy ? 'text-emerald-400' : 'text-rose-400'

  let outcomeBadge: ReactNode = null
  if (signal.outcome === 'PENDING') {
    outcomeBadge = (
      <span className="flex items-center gap-1 text-[10px] text-yellow-400/70">
        <Clock size={10} /> Pending
      </span>
    )
  } else if (signal.outcome === 'TP_HIT') {
    outcomeBadge = (
      <span className="flex items-center gap-1 text-[10px] text-emerald-400">
        <CheckCircle size={10} /> TP +{signal.pnl_r?.toFixed(1)}R
      </span>
    )
  } else if (signal.outcome === 'SL_HIT') {
    outcomeBadge = (
      <span className="flex items-center gap-1 text-[10px] text-rose-400">
        <XCircle size={10} /> {signal.pnl_r === 0 ? 'Breakeven 0R' : `SL ${(signal.pnl_r ?? -1).toFixed(1)}R`}
      </span>
    )
  } else {
    outcomeBadge = (          <span className="text-[10px] text-[var(--faint)]">Expired</span>
    )
  }

  return (
    <div
      className={`flex items-center gap-2.5 px-3 py-2 rounded-lg text-xs ${
        signal.outcome === 'TP_HIT'
          ? 'bg-emerald-950/20 border border-emerald-800/15'
          : signal.outcome === 'SL_HIT'
          ? 'bg-rose-950/20 border border-rose-800/15'
          : 'bg-[var(--raised)] border border-[var(--border)]'
      }`}
    >
      <Icon size={14} className={`${iconColor} shrink-0`} />
      <div className="flex flex-col min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-[var(--text)]">{signal.symbol}</span>
          <span className={`text-[10px] font-medium ${iconColor}`}>
            {isBuy ? 'BUY' : 'SELL'}
          </span>
          <span className="text-[9px] text-[var(--faint)]">
            {formatTime(signal.generated_at)}
          </span>
        </div>
        {signal.outcome !== 'PENDING' && signal.outcome_at && (
          <div className="text-[9px] text-[var(--faint)]">
            Closed: {formatTime(signal.outcome_at)}
          </div>
        )}
      </div>
      <div className="ml-auto flex items-center gap-2">{outcomeBadge}</div>
    </div>
  )
}
