import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import useSseStream from '../hooks/useSseStream.js'
import usePersistentState from '../hooks/usePersistentState.js'
import { getHistory, getSnapshot, openStream, putWatchlist } from '../api/marketData.js'

const HISTORY_LENGTH = 500
const STALE_AFTER_MS = 90_000 // ~3x HEARTBEAT_INTERVAL of market-data-service-v2; real ticks can be hours apart
const NON_TICK_EVENTS = ['CURVE', 'HEARTBEAT']
const RECEIVED_STORAGE_KEY = 'marketData.received'

const loadCounted = () => JSON.parse(sessionStorage.getItem(RECEIVED_STORAGE_KEY) ?? '{}')

// Separate contexts: data changes per tick batch, stream status and watchlist rarely - consumers re-render only for what they read
const MarketDataContext = createContext(null)
const MarketStreamContext = createContext(null)
const WatchlistContext = createContext(null)

// What a chart plots: spot price, or yield for bonds (no spot); undefined = nothing to plot (options)
export const plotValue = (tick) => tick?.spot ?? tick?.yield

// Instrument id: the same symbol from two providers is two different quotes (same format as /market-data/history keys)
export const tickKey = (item) => `${item.source}:${item.asset_class}:${item.symbol}`

// seq = backend event_id: unique and increasing, also across service restarts
// time = when the quote was polled: provider timestamps stay at the last trade (e.g. 21:00 UTC close) while the market is shut
const toPoint = (tick) => ({
  seq: tick.event_id,
  time: (tick.received_at ?? tick.timestamp).slice(11, 19),
  price: plotValue(tick),
})

// DB history and live ticks overlap (stream replays last ticks), so merge by seq
const mergePoints = (series, points) => {
  const bySeq = new Map([...series, ...points].map((p) => [p.seq, p]))
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq).slice(-HISTORY_LENGTH)
}

// pointsByKey: { tickKey: [point, ...] }
const mergeHistory = (history, pointsByKey) => {
  const next = { ...history }
  for (const [key, points] of Object.entries(pointsByKey)) {
    next[key] = mergePoints(history[key] ?? [], points)
  }
  return next
}

// Lives above the pages (in App), so the stream, price history and watchlist survive page switches
export function MarketDataProvider({ children }) {
  const [latest, setLatest] = useState({})   // tickKey -> last tick
  const [history, setHistory] = useState({}) // tickKey -> [{ seq, time, price }, ...]
  // tickKey -> { count, seq }: ticks received over the stream in this tab (survives refresh); seq skips ticks the stream replays
  const [counted, setCounted] = useState(loadCounted)
  // Like the blotter watchlist the browser owns it (no users); localStorage so it is shared by tabs and survives restarts
  const [watchlist, setStoredWatchlist] = usePersistentState('marketData.watchlist', [], localStorage)
  const [watchlistError, setWatchlistError] = useState(null)
  const watchlistRef = useRef(watchlist)
  watchlistRef.current = watchlist

  useEffect(() => {
    getSnapshot()
      .then((quotes) => setLatest((prev) => ({ ...Object.fromEntries(quotes.map((tick) => [tickKey(tick), tick])), ...prev })))
      .catch((err) => console.error('snapshot failed', err))
  }, [])

  const loadHistory = () =>
    getHistory(HISTORY_LENGTH)
      .then((stored) => {
        const points = Object.fromEntries(Object.entries(stored).map(([key, ticks]) => [key, ticks.map(toPoint)]))
        setHistory((prev) => mergeHistory(prev, points))
      })
      .catch((err) => console.error('history failed', err))

  // The service keeps the watchlist only in memory and polls only what is on it; resolves to true when the change is kept
  const saveWatchlist = (next) =>
    putWatchlist(next)
      .then((saved) => {
        setStoredWatchlist(saved)
        setWatchlistError(null)
        return true
      })
      .catch((err) => {
        // Service down: keep the change locally, it is resent on reconnect; rejected input is not kept
        const kept = err.kind === 'unavailable'
        if (kept) setStoredWatchlist(next)
        setWatchlistError(err)
        return kept
      })

  const { status, lastEventAt } = useSseStream(openStream, {
    staleAfterMs: STALE_AFTER_MS,
    // Also fires after an automatic reconnect (e.g. service restart) - refill what we missed and resend the watchlist
    onOpen: () => {
      loadHistory()
      saveWatchlist(watchlistRef.current)
    },
    onEvents: (events) => {
      const ticks = events.filter((e) => !NON_TICK_EVENTS.includes(e.event_type))
      if (ticks.length === 0) return

      const points = {}
      for (const tick of ticks) {
        if (plotValue(tick) !== undefined) (points[tickKey(tick)] ??= []).push(toPoint(tick))
      }
      setLatest((prev) => ({ ...prev, ...Object.fromEntries(ticks.map((t) => [tickKey(t), t])) }))
      setHistory((prev) => mergeHistory(prev, points))
      setCounted((prev) => {
        const next = { ...prev }
        for (const tick of ticks) {
          const key = tickKey(tick)
          const last = next[key]
          if (last && tick.event_id != null && tick.event_id <= last.seq) continue
          next[key] = { count: (last?.count ?? 0) + 1, seq: tick.event_id ?? last?.seq }
        }
        return next
      })
    },
  })

  useEffect(() => {
    sessionStorage.setItem(RECEIVED_STORAGE_KEY, JSON.stringify(counted))
  }, [counted])

  const received = useMemo(
    () => Object.fromEntries(Object.entries(counted).map(([key, { count }]) => [key, count])),
    [counted],
  )

  const data = useMemo(() => ({ latest, history, received }), [latest, history, received])
  const stream = useMemo(() => ({ status, lastEventAt }), [status, lastEventAt])
  const watched = useMemo(
    () => ({
      watchlist,
      error: watchlistError,
      add: (item) =>
        watchlist.some((w) => tickKey(w) === tickKey(item)) ? Promise.resolve(true) : saveWatchlist([...watchlist, item]),
      remove: (item) => saveWatchlist(watchlist.filter((w) => tickKey(w) !== tickKey(item))),
    }),
    [watchlist, watchlistError],
  )

  return (
    <MarketStreamContext.Provider value={stream}>
      <WatchlistContext.Provider value={watched}>
        <MarketDataContext.Provider value={data}>{children}</MarketDataContext.Provider>
      </WatchlistContext.Provider>
    </MarketStreamContext.Provider>
  )
}

// { latest, history, received } - keyed by tickKey
export const useMarketData = () => useContext(MarketDataContext)

// { status, lastEventAt }
export const useMarketStream = () => useContext(MarketStreamContext)

// { watchlist: [{ asset_class, symbol, source }], error, add(item), remove(item) }
export const useWatchlist = () => useContext(WatchlistContext)
