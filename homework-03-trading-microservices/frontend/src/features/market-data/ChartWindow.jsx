import { memo, useMemo } from 'react'
import PopupWindow from '../../components/PopupWindow.jsx'
import StreamStatusBadge from '../../components/StreamStatusBadge.jsx'
import { plotValue, tickKey, useMarketData, useMarketStream, useWatchlist } from '../../context/MarketDataContext.jsx'
import PriceChart, { EmptyChartGrid } from './PriceChart.jsx'
import './ChartWindow.scss'

const isYield = (tick) => tick?.spot == null && tick?.yield != null

export default function ChartWindow({ session, onClosed, onFocus, onToggle }) {
  const { id, title, win, symbols } = session
  return (
    <PopupWindow win={win} title={title} onClosed={() => onClosed(id)} onFocus={() => onFocus(id)}>
      <ChartSessionView symbols={symbols} onToggle={onToggle} />
    </PopupWindow>
  )
}

function ChartSessionView({ symbols, onToggle }) {
  const { latest, history } = useMarketData()
  const { status } = useMarketStream()
  const { watchlist } = useWatchlist()

  // symbols = tickKeys. Only watched instruments can be added (the stream also carries symbols of active trades)
  const instrumentsId = Object.keys(latest).join('|')
  const available = useMemo(
    () =>
      watchlist
        .map(tickKey)
        .filter((id) => latest[id] && !symbols.includes(id) && plotValue(latest[id]) !== undefined)
        .sort()
        .map((id) => ({ id, label: `${latest[id].symbol} · ${latest[id].asset_class} · ${latest[id].source}` })),
    [instrumentsId, symbols, watchlist],
  )

  return (
    <div className="chart-window">
      <header className="chart-window__header">
        <StreamStatusBadge status={status} />
        <InstrumentPicker options={available} onPick={onToggle} />
      </header>

      {symbols.length === 0 ? (
        <EmptyChartGrid message="Click „Plot” in the main window or add an instrument above." />
      ) : (
        <div className="chart-window__grid">
          {symbols.map((id) => (
            <ChartTile key={id} id={id} tick={latest[id]} points={history[id]} onRemove={onToggle} />
          ))}
        </div>
      )}
    </div>
  )
}

const InstrumentPicker = memo(function InstrumentPicker({ options, onPick }) {
  return (
    <select
      className="input chart-window__add"
      value=""
      disabled={options.length === 0}
      onChange={(e) => e.target.value && onPick(e.target.value)}
    >
      <option value="">+ Add instrument…</option>
      {options.map(({ id, label }) => (
        <option key={id} value={id}>
          {label}
        </option>
      ))}
    </select>
  )
})

const EMPTY_POINTS = []

// Re-renders only when its own tick/history changes - other instruments ticking don't touch it
const ChartTile = memo(function ChartTile({ id, tick, points = EMPTY_POINTS, onRemove }) {
  const asPercent = isYield(tick)
  const symbol = tick?.symbol ?? id
  return (
    <article className="chart-window__item">
      <header className="chart-window__item-header">
        <strong>{symbol}</strong>
        <span className="muted">{tick?.asset_class} · {tick?.source}{asPercent && ' · yield'}</span>
        <span className="chart-window__price">
          {asPercent ? `${(tick.yield * 100).toFixed(3)}%` : tick?.spot}
        </span>
        <button className="btn chart-window__remove" title={`Remove ${symbol}`} onClick={() => onRemove(id)}>
          ×
        </button>
      </header>
      <PriceChart points={points} storageKey={`marketData.chart.${id}`} asPercent={asPercent} />
    </article>
  )
})
