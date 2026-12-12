import { getJson, postJson, putJson } from './http.js'

const BASE = '/api/market-data'
// One live provider request queued behind the service-wide API throttle (7.5 s per call across all sources)
const CHECK_TIMEOUT_MS = 45_000

// [tick] - last tick per (source, asset_class, symbol)
export const getSnapshot = () => getJson(`${BASE}/market-data/snapshot`).then((res) => res.quotes)

// { 'SOURCE:ASSET_CLASS:SYMBOL': [{ event_id, timestamp, spot }, ...] } - in-memory ticks, oldest first
export const getHistory = (limit) => getJson(`${BASE}/market-data/history?limit=${limit}`)

// [{ source, enabled, asset_classes, subscribers, requests_today, ... }]
export const getProviders = () => getJson(`${BASE}/providers`).then((res) => res.providers)

// [{ asset_class, symbol, source }] - the browser owns the list, the service only polls what it gets
export const putWatchlist = (watchlist) =>
  putJson(`${BASE}/market-data/watchlist`, { watchlist }).then((res) => res.watchlist)

// { asset_class, symbol, source, spot, timestamp } - asks the provider once; 404 = unknown symbol, 403 = premium only
export const checkWatchlistItem = (item) =>
  postJson(`${BASE}/market-data/watchlist/check`, item, { timeoutMs: CHECK_TIMEOUT_MS })

// [{ asset_class, symbol, source, status: UPDATED | UNCHANGED | ERROR, timestamp?, spot?, error? }] - one request per
// watched instrument (all classes when assetClass is empty); new prices arrive over the stream
export const refreshWatchlist = (assetClass, count) =>
  postJson(`${BASE}/market-data/watchlist/refresh${assetClass ? `?asset_class=${encodeURIComponent(assetClass)}` : ''}`, null, {
    timeoutMs: CHECK_TIMEOUT_MS * Math.max(count, 1),
  }).then((res) => res.results)

export const openStream = () => new EventSource(`${BASE}/market-data/stream`)
