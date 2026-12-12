import { useMemo, useRef, useState } from 'react'
import ColumnSettings from '../../components/ColumnSettings.jsx'
import DataTable from '../../components/DataTable.jsx'
import StatusBadge from '../../components/StatusBadge.jsx'
import StreamNotice from '../../components/StreamNotice.jsx'
import StreamStatusBadge from '../../components/StreamStatusBadge.jsx'
import TableFilters, { NoMatches } from '../../components/TableFilters.jsx'
import { plotValue, tickKey, useMarketData, useMarketStream, useWatchlist } from '../../context/MarketDataContext.jsx'
import { getProviders, refreshWatchlist } from '../../api/marketData.js'
import useColumnLayout from '../../hooks/useColumnLayout.js'
import usePersistentState from '../../hooks/usePersistentState.js'
import usePolling from '../../hooks/usePolling.js'
import useTableView from '../../hooks/useTableView.js'
import { parseTimestamp } from '../../utils/format.js'
import { useChartSessions } from './ChartSessions.jsx'
import WatchlistPanel from './WatchlistPanel.jsx'
import './MarketDataPage.scss'

const ALL = 'ALL'
const PROVIDERS_POLL_MS = 30_000 // enabled sources change only with API keys / service restart

// Tab order; asset classes not listed here (new generators) follow alphabetically
const CLASS_ORDER = ['MARKET_DATA_INDEX', 'EQUITY', 'FOREX', 'COMMODITY', 'FUTURES', 'FIXED_INCOME', 'EUROPEAN_OPTION']

// Local time; date only when not today (EOD quotes of real feeds can be a day old).
// Midnight UTC = date-only quote (Alpha Vantage 'latest trading day', daily commodities) - no time to show
const timeOfDay = (v) => {
  const date = parseTimestamp(v)
  if (date.getUTCHours() === 0 && date.getUTCMinutes() === 0 && date.getUTCSeconds() === 0 && date.getUTCMilliseconds() === 0) {
    return date.toLocaleDateString([], { timeZone: 'UTC' })
  }
  const time = date.toLocaleTimeString([], { hour12: false })
  return date.toDateString() === new Date().toDateString() ? time : `${date.toLocaleDateString()} ${time}`
}
const percent = (digits) => (v) => `${(v * 100).toFixed(digits)}%`
// `last` / `last_yield` in a tick are the previous values (see market-data-service generator.py)
const moveClass = (current, previous) => (row) =>
  row[current] > row[previous] ? 'is-up' : row[current] < row[previous] ? 'is-down' : undefined

// Labels/formats of known tick fields (tick = raw_payload in DB); unknown fields still show up under their raw key
const FIELDS = {
  symbol: { label: 'Symbol', filter: 'text' },
  source: { label: 'Source', filter: 'text' },
  asset_class: { label: 'Asset Class', filter: 'text' },
  timestamp: { label: 'Timestamp', format: timeOfDay },
  received_at: { label: 'Received At', format: timeOfDay },
  bid: { label: 'Bid', numeric: true },
  ask: { label: 'Ask', numeric: true },
  mid: { label: 'Mid', numeric: true },
  spot: { label: 'Spot', numeric: true, className: moveClass('spot', 'last') },
  last: { label: 'Last', numeric: true },
  yield: { label: 'Yield', format: percent(3), numeric: true, className: moveClass('yield', 'last_yield') },
  last_yield: { label: 'Last Yield', format: percent(3), numeric: true },
  face_value: { label: 'Face Value', numeric: true },
  domestic_rate: { label: 'Domestic Rate', format: percent(2), numeric: true },
  foreign_rate: { label: 'Foreign Rate', format: percent(2), numeric: true },
  underlying_symbol: { label: 'Underlying' },
  volatility: { label: 'Volatility', format: percent(2), numeric: true },
  dividend_yield: { label: 'Dividend Yield', format: percent(2), numeric: true },
  currency: { label: 'Currency' },
  event_id: { label: 'Event ID' },
  snapshot_type: { label: 'Snapshot Type' },
  snapshot_time: { label: 'Snapshot Time', format: timeOfDay },
}

// What matters per asset class: bonds are quoted by yield, options by vol - not by bid/ask.
// Real feeds quote a single last price (mid = spot = last), only Alpha Vantage FX has bid/ask
const PRICE_COLUMNS = ['symbol', 'source', 'market', 'timestamp', 'spot', 'currency', 'received', 'plot', 'remove']
const DEFAULT_COLUMNS = {
  MARKET_DATA_INDEX: PRICE_COLUMNS,
  EQUITY: PRICE_COLUMNS,
  COMMODITY: PRICE_COLUMNS,
  FUTURES: PRICE_COLUMNS,
  FOREX: ['symbol', 'source', 'market', 'timestamp', 'bid', 'ask', 'spot', 'currency', 'domestic_rate', 'foreign_rate', 'received', 'plot', 'remove'],
  FIXED_INCOME: ['symbol', 'source', 'market', 'timestamp', 'yield', 'last_yield', 'face_value', 'currency', 'received', 'plot', 'remove'],
  EUROPEAN_OPTION: ['symbol', 'source', 'market', 'timestamp', 'underlying_symbol', 'volatility', 'dividend_yield', 'received', 'remove'],
  [ALL]: ['symbol', 'source', 'market', 'asset_class', 'timestamp', 'spot', 'yield', 'volatility', 'received', 'plot', 'remove'],
}
const DEFAULT_PINNED = ['symbol']
const FALLBACK_COLUMNS = Object.keys(FIELDS).concat('market', 'received', 'remove')

const classLabel = (assetClass) =>
  assetClass === ALL ? 'All' : assetClass.toLowerCase().split('_').map((w) => w[0].toUpperCase() + w.slice(1)).join(' ')

const byClassOrder = (a, b) => {
  const rank = (c) => (CLASS_ORDER.includes(c) ? CLASS_ORDER.indexOf(c) : CLASS_ORDER.length)
  return rank(a) - rank(b) || a.localeCompare(b)
}

// Asks the providers now for every watched instrument of the tab; prices/timestamps arrive over the stream
function useWatchlistRefresh(assetClass, count) {
  const [refreshing, setRefreshing] = useState(false)
  const [outcome, setOutcome] = useState(null) // { updated, unchanged, errors: [message] } | { error }

  const refresh = () => {
    setRefreshing(true)
    setOutcome(null)
    refreshWatchlist(assetClass === ALL ? '' : assetClass, count)
      .then((results) => {
        const by = (status) => results.filter((r) => r.status === status)
        setOutcome({
          updated: by('UPDATED').length,
          unchanged: by('UNCHANGED').map((r) => `${r.symbol} (${r.source})`),
          errors: by('ERROR').map((r) => r.error),
        })
      })
      .catch((err) => setOutcome({ error: err.kind === 'unavailable' ? 'Market data service unavailable – nothing refreshed.' : err.message }))
      .finally(() => setRefreshing(false))
  }
  return { refreshing, outcome, refresh }
}

function RefreshOutcome({ outcome }) {
  if (!outcome) return null
  if (outcome.error) return <p className="error">{outcome.error}</p>
  return (
    <>
      <p className="muted">
        {outcome.updated} updated
        {outcome.unchanged.length > 0 && ` · no newer quote from the provider: ${outcome.unchanged.join(', ')}`}
      </p>
      {outcome.errors.map((message) => <p key={message} className="error">{message}</p>)}
    </>
  )
}

// Remounted per asset class (key), so persisted sort/filters/layout are read for that class.
// One row per watched instrument; quote fields stay empty until its first tick arrives
function TicksTable({ assetClass, items, latest, received, closed, loading, onRemove }) {
  const { active, blocked, openSession, plot } = useChartSessions()
  const ticks = items.map((item) => latest[tickKey(item)]).filter(Boolean)
  const defaults = DEFAULT_COLUMNS[assetClass] ?? FALLBACK_COLUMNS
  const present = new Set([...defaults, ...ticks.flatMap((tick) => Object.keys(tick))])
  const keys = [...Object.keys(FIELDS).filter((k) => present.has(k)), ...[...present].filter((k) => !FIELDS[k])]
  const keysId = keys.join('|')

  // Row objects are reused until their tick or received count changes, so unchanged rows skip re-rendering
  const rowCache = useRef(new Map())
  const rows = items.map((item) => {
    const id = tickKey(item)
    const tick = latest[id]
    const count = received[id] ?? 0
    const market = !tick ? undefined : closed.has(id) ? 'Stale' : 'Live'
    const cached = rowCache.current.get(id)
    if (cached?.item === item && cached.tick === tick && cached.row.received === count && cached.row.market === market) {
      return cached.row
    }
    const row = { ...item, ...tick, id, received: count, market }
    rowCache.current.set(id, { item, tick, row })
    return row
  })

  // Rebuilt only when the column set or the active chart window changes - not per tick
  const columns = useMemo(() => {
    const plotColumn = {
      key: 'plot',
      label: 'Plot',
      className: 'action-cell',
      // Charts plot spot (bonds: yield) - options have nothing to plot
      render: (row) => {
        if (plotValue(row) === undefined) return '—'
        const isPlotted = active?.symbols.includes(row.id) ?? false
        return (
          <button
            className={isPlotted ? 'btn btn--accent' : 'btn'}
            aria-pressed={isPlotted}
            title={`${active ? 'Toggle in the active chart window' : 'Open in a new chart window'} (Shift+click: new window)`}
            onClick={(e) => (e.shiftKey ? openSession([row.id]) : plot(row.id))}
          >
            {isPlotted ? 'Hide' : 'Plot'}
          </button>
        )
      },
    }
    const removeColumn = {
      key: 'remove',
      label: '',
      className: 'action-cell',
      render: (row) => (
        <button className="btn btn--danger" title={`Stop watching ${row.symbol} from ${row.source}`} onClick={() => onRemove(row)}>
          Remove
        </button>
      ),
    }
    return keysId.split('|').map((key) =>
      key === 'plot'
        ? plotColumn
        : key === 'remove'
        ? removeColumn
        : key === 'received'
        ? { key, label: 'Received', sortable: true, numeric: true }
        : key === 'market'
        ? {
            key,
            label: 'Feed',
            sortable: true,
            filter: 'prefix',
            // Scheduler: provider quote time unchanged for MARKET_CLOSED_AFTER (closed market or end-of-day feed)
            render: (row) =>
              !row.market ? '—'
                : row.market === 'Stale'
                  ? <span title="No new quote from the provider - polled rarely until it changes"><StatusBadge status="WARN">STALE</StatusBadge></span>
                  : <StatusBadge status="UP">LIVE</StatusBadge>,
          }
        : { key, label: key, sortable: true, ...FIELDS[key] },
    )
  }, [keysId, active, openSession, plot, onRemove])

  const storageKey = `marketData.ticks.${assetClass}`
  const layout = useColumnLayout(storageKey, columns, defaults, DEFAULT_PINNED)
  const table = useTableView(storageKey, layout.columns, rows, { key: 'symbol', dir: 'asc' })
  const hasFilters = Object.values(table.filters).some(Boolean)
  const { refreshing, outcome, refresh } = useWatchlistRefresh(assetClass, items.length)

  return (
    <>
      <div className="ticks-toolbar">
        <TableFilters columns={layout.columns} filters={table.filters} onChange={table.setFilters} />
        <div className="ticks-toolbar__actions">
          <button
            className="btn"
            disabled={refreshing || items.length === 0}
            title={`Request the latest quote of every watched ${classLabel(assetClass)} instrument now (uses API limits)`}
            onClick={refresh}
          >
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
          <ColumnSettings layout={layout} />
        </div>
      </div>
      <RefreshOutcome outcome={outcome} />
      {blocked && <p className="error">Popup blocked – allow popups for this site to open chart windows.</p>}
      <div className="ticks-table">
        <DataTable
          columns={layout.columns}
          rows={table.rows}
          rowKey="id"
          sort={table.sort}
          onSort={table.toggleSort}
          onMoveColumn={layout.move}
          loading={loading}
          emptyMessage={
            items.length && hasFilters ? <NoMatches onClear={() => table.setFilters({})} />
              : assetClass === ALL ? 'Watchlist is empty – pick an asset class tab and add instruments with their source.'
                : `No ${classLabel(assetClass)} instruments watched – add a symbol and its source above.`
          }
        />
      </div>
    </>
  )
}

export default function MarketDataPage() {
  const { latest, received } = useMarketData()
  const { status, lastEventAt } = useMarketStream()
  const { watchlist, remove } = useWatchlist()
  const providers = usePolling(getProviders, PROVIDERS_POLL_MS)
  const [savedClass, setSavedClass] = usePersistentState('marketData.assetClass', null)
  const totalReceived = Object.values(received).reduce((sum, n) => sum + n, 0)

  // Tabs: every class an enabled source can quote, plus classes already watched (e.g. source disabled later)
  const enabled = (providers.data ?? []).filter((provider) => provider.enabled)
  const classes = [...new Set([...enabled.flatMap((p) => p.asset_classes), ...watchlist.map((w) => w.asset_class)])]
    .sort(byClassOrder)
  const tabs = [...classes, ALL]
  const assetClass = tabs.includes(savedClass) ? savedClass : (classes[0] ?? ALL)
  // Only what the user watches; the stream also carries symbols polled for active trades
  const items = assetClass === ALL ? watchlist : watchlist.filter((item) => item.asset_class === assetClass)
  const sources = providers.data
    ? enabled.filter((p) => p.asset_classes.includes(assetClass)).map((p) => p.source)
    : null
  const closed = new Set(enabled.flatMap((p) => (p.market_closed ?? []).map((key) => `${p.source}:${key}`)))

  return (
    <>
      <StreamNotice
        name="Market data stream"
        status={status}
        lastEventAt={lastEventAt}
        impact="Prices and charts are not updating"
      />

      <section className="section">
        <h2>
          Watched Quotes
          <StreamStatusBadge status={status} />
          <span className="muted" title="Ticks received over the live stream in this browser tab (kept across refresh)">
            {totalReceived.toLocaleString()} ticks received
          </span>
        </h2>
        <div className="asset-tabs" role="tablist" aria-label="Asset class">
          {tabs.map((name) => (
            <button
              key={name}
              role="tab"
              className={name === assetClass ? 'btn btn--primary' : 'btn'}
              aria-selected={name === assetClass}
              onClick={() => setSavedClass(name)}
            >
              {classLabel(name)}
            </button>
          ))}
        </div>
        {assetClass !== ALL && (
          <WatchlistPanel key={`form.${assetClass}`} assetClass={assetClass} sources={sources} providersError={providers.error} />
        )}
        <TicksTable
          key={`table.${assetClass}`}
          assetClass={assetClass}
          items={items}
          latest={latest}
          received={received}
          closed={closed}
          loading={status === 'CONNECTING'}
          onRemove={remove}
        />
      </section>
    </>
  )
}
