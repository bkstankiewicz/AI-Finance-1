import { useState } from 'react'
import { checkWatchlistItem } from '../../api/marketData.js'
import { tickKey, useWatchlist } from '../../context/MarketDataContext.jsx'

// Symbols accepted by the free providers (see market-data-service-v2 providers/); futures/options = underlying
const SYMBOL_EXAMPLES = {
  EQUITY: 'AAPL',
  FOREX: 'EUR/USD (ECB), USD/PLN (NBP)',
  COMMODITY: 'XAU/USD, WTI',
  FUTURES: 'WTI (underlying)',
  EUROPEAN_OPTION: 'AAPL (underlying)',
}

// Adds an instrument of the selected asset class tab; the source is required (no default provider).
// sources: enabled providers supporting the class, null while /providers is loading
export default function WatchlistPanel({ assetClass, sources, providersError }) {
  const { watchlist, error, add } = useWatchlist()
  const [symbol, setSymbol] = useState('')
  const [source, setSource] = useState('')
  const [saving, setSaving] = useState(false)
  const [checkError, setCheckError] = useState(null)
  const options = sources ?? []

  const canSubmit = symbol.trim() && options.includes(source) && !saving
  const placeholder = SYMBOL_EXAMPLES[assetClass] ? `Symbol, e.g. ${SYMBOL_EXAMPLES[assetClass]}` : 'Symbol'

  // The provider is asked once before the symbol is watched, so unknown symbols never reach the table
  const submit = (e) => {
    e.preventDefault()
    const item = { asset_class: assetClass, symbol: symbol.trim().toUpperCase(), source }
    setSaving(true)
    setCheckError(null)
    const watched = watchlist.some((w) => tickKey(w) === tickKey(item))
    ;(watched ? Promise.resolve() : checkWatchlistItem(item))
      .then(() => add(item))
      .then((kept) => kept && setSymbol(''))
      .catch((err) =>
        setCheckError(err.kind === 'unavailable' ? `Market data service unavailable – ${item.symbol} cannot be verified.` : err.message),
      )
      .finally(() => setSaving(false))
  }

  return (
    <>
      <form className="watchlist-form" onSubmit={submit}>
        <input
          className="input"
          value={symbol}
          maxLength={32}
          placeholder={placeholder}
          // Default size (20 chars) cuts longer examples; small buffer for the proportional font
          size={Math.max(20, placeholder.length + 2)}
          onChange={(e) => setSymbol(e.target.value)}
          aria-label="Symbol"
        />
        <select className="input" value={source} onChange={(e) => setSource(e.target.value)} aria-label="Source">
          <option value="">Source…</option>
          {options.map((name) => (
            <option key={name} value={name}>{name}</option>
          ))}
        </select>
        <button className="btn btn--primary" type="submit" disabled={!canSubmit}>
          {saving ? 'Checking…' : 'Add to watchlist'}
        </button>
      </form>
      {checkError && <p className="error">{checkError}</p>}
      {providersError && <p className="error">Market data service unavailable – sources cannot be listed.</p>}
      {!providersError && sources?.length === 0 && <p className="error">No enabled source supports this asset class.</p>}
      {error && (
        <p className="error">
          {error.kind === 'unavailable' ? `Watchlist saved locally, it is sent when the service is back (${error.message}).` : error.message}
        </p>
      )}
    </>
  )
}
